"""Readiness of provisioned native services, separate from algorithm qualification."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

DEFAULT_IMAGE = "ugde-analysis:gmsh4.15.2-ccx2.21-su2.8.5.0"
REDIS_IMAGE = "redis:7.2@sha256:46f15cf64fdef63e483dcda99e74e3d51c017b1175547b6bb874152ee2391aad"
DEFAULT_BROKER = "redis://127.0.0.1:6379/0"


def docker_executable() -> str | None:
    configured = os.environ.get("UGDE_DOCKER")
    if configured:
        return shutil.which(configured)
    return shutil.which("docker") or next(
        (
            str(path)
            for path in (
                Path("/usr/local/bin/docker"),
                Path("/opt/homebrew/bin/docker"),
                Path("/Applications/Docker.app/Contents/Resources/bin/docker"),
            )
            if path.is_file() and os.access(path, os.X_OK)
        ),
        None,
    )


def analysis_runtime(image: str | None = None) -> dict[str, Any]:
    image = image or os.environ.get("UGDE_ANALYSIS_IMAGE", DEFAULT_IMAGE)
    executable = docker_executable()
    result: dict[str, Any] = {"ready": False, "image": image, "docker_executable": executable}
    if executable is None:
        return {**result, "reason": "Docker CLI unavailable; install Docker or set UGDE_DOCKER"}
    try:
        daemon = subprocess.run(
            [executable, "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if daemon.returncode:
            return {**result, "reason": "Docker daemon unavailable; start Docker Desktop/service"}
        installed = subprocess.run(
            [
                executable,
                "image",
                "ls",
                "--filter",
                f"reference={image}",
                "--no-trunc",
                "--format",
                "{{.ID}}",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if installed.returncode or not installed.stdout.strip():
            return {
                **result,
                "reason": "Qualified solver image missing; follow worker-envs/analysis/README.md",
            }
    except OSError, subprocess.TimeoutExpired:
        return {**result, "reason": "Docker readiness probe failed or timed out"}
    return {
        **result,
        "ready": True,
        "image_id": installed.stdout.strip(),
        "docker_version": daemon.stdout.strip(),
    }


def broker_ready() -> bool:
    try:
        from redis import Redis
        from redis.exceptions import RedisError
    except ImportError:
        return False
    try:
        with Redis.from_url(
            os.environ.get("UGDE_BROKER_URL", DEFAULT_BROKER),
            socket_connect_timeout=1,
            socket_timeout=1,
        ) as client:
            return bool(client.ping())
    except RedisError, OSError, ValueError:
        return False


def status(*, include_workers: bool = True) -> dict[str, Any]:
    from design_engine.adapters.queue import QueueFailure, build_queue

    solver = analysis_runtime()
    broker = broker_ready()
    workers: list[str] = []
    if broker and include_workers:
        try:
            from kombu.exceptions import OperationalError  # type: ignore[import-untyped]  # Native broker exception.

        except ImportError:
            return {
                "analysis": solver,
                "broker_ready": broker,
                "analysis_workers": [],
                "queued_analysis_ready": False,
                "remedy": "Install requirements-engineering.lock to enable queued analysis",
            }
        try:
            app = build_queue(os.environ.get("UGDE_BROKER_URL", DEFAULT_BROKER))
            try:
                replies = app.control.inspect(timeout=1).active_queues() or {}
                workers = [
                    name
                    for name, queues in replies.items()
                    if any(queue.get("name") == "analysis" for queue in queues)
                ]
            finally:
                app.close()
        except QueueFailure, OSError, ConnectionError, OperationalError:
            workers = []
    return {
        "analysis": solver,
        "broker_ready": broker,
        "analysis_workers": workers,
        "queued_analysis_ready": solver["ready"] and broker and bool(workers),
        "remedy": "Run ./start.sh --analysis after provisioning the native solver image",
    }


def prepare() -> None:
    solver = analysis_runtime()
    if not solver["ready"]:
        raise SystemExit(solver["reason"])
    if broker_ready():
        return
    if os.environ.get("UGDE_BROKER_URL", DEFAULT_BROKER) != DEFAULT_BROKER:
        raise SystemExit("Configured broker unavailable; start the configured Redis service")
    executable = solver["docker_executable"]
    existing = subprocess.run(
        [executable, "container", "inspect", "ugde-redis"],
        capture_output=True,
        check=False,
        timeout=5,
    )
    command = (
        [executable, "start", "ugde-redis"]
        if existing.returncode == 0
        else [
            executable,
            "run",
            "--pull",
            "never",
            "-d",
            "--name",
            "ugde-redis",
            "-p",
            "127.0.0.1:6379:6379",
            "-v",
            "ugde-redis:/data",
            REDIS_IMAGE,
            "redis-server",
            "--appendonly",
            "yes",
        ]
    )
    subprocess.run(command, check=True, timeout=30)
    import time

    for _ in range(30):
        if broker_ready():
            return
        time.sleep(0.2)
    raise SystemExit("Redis did not become ready; inspect the ugde-redis container")


if __name__ == "__main__":
    if sys.argv[1:] == ["--prepare"]:
        prepare()
    else:
        print(json.dumps(status(), indent=2))
