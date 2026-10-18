"""Subprocess boundaries for OpenCASCADE placements and PyChrono motion."""

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from design_engine.adapters.opencascade import BackendFailure


def _worker_result(
    command: list[str], payload: dict[str, Any], timeout: float, operation: str
) -> dict[str, Any]:
    try:
        completed = subprocess.run(
            command,
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BackendFailure(f"Assembly {operation} worker could not complete: {exc}") from exc
    if completed.returncode:
        diagnostic = completed.stderr[-2000:]
        try:
            response = json.loads(completed.stdout)
        except ValueError, TypeError:
            response = {}
        if isinstance(response, dict) and isinstance(response.get("message"), str):
            diagnostic = response["message"]
        raise BackendFailure(f"Assembly {operation} failed: {diagnostic}")
    try:
        result: dict[str, Any] = json.loads(completed.stdout)
    except (ValueError, TypeError) as exc:
        raise BackendFailure(f"Assembly {operation} worker returned invalid metadata") from exc
    if not isinstance(result, dict):
        raise BackendFailure(f"Assembly {operation} worker returned invalid metadata")
    if "error" in result:
        raise BackendFailure(
            f"Assembly {operation} failed: {result.get('message', 'unknown error')}"
        )
    return result


def _repository() -> Path:
    repository = Path(__file__).resolve().parents[3]
    return repository


def _opencascade_command(repository: Path) -> list[str]:
    python = os.environ.get(
        "UGDE_OCC_PYTHON", str(repository / ".data/native-workers/opencascade/bin/python")
    )
    return [python, str(repository / "worker-envs/opencascade/assembly_worker.py")]


def poses(definition: dict[str, Any]) -> dict[str, Any]:
    repository = _repository()
    result = _worker_result(_opencascade_command(repository), definition, 30, "frame evaluation")
    if not isinstance(result.get("poses"), dict) or not isinstance(
        result.get("joint_frames"), dict
    ):
        raise BackendFailure("Assembly frame worker returned incomplete placements")
    return result


def mass_properties(parts: list[dict[str, Any]]) -> dict[str, Any]:
    repository = _repository()
    command = _opencascade_command(repository)
    command[1] = str(repository / "worker-envs/opencascade/motion_worker.py")
    return _worker_result(
        command, {"action": "mass_properties", "parts": parts}, 120, "mass-property"
    )


def simulate(arguments: dict[str, Any]) -> dict[str, Any]:
    repository = _repository()
    python = os.environ.get(
        "UGDE_CHRONO_PYTHON", str(repository / ".data/native-workers/chrono/bin/python")
    )
    return _worker_result(
        [python, str(repository / "worker-envs/chrono/motion_worker.py")],
        arguments,
        600,
        "dynamics",
    )


def motion_interference(arguments: dict[str, Any]) -> dict[str, Any]:
    repository = _repository()
    command = _opencascade_command(repository)
    command[1] = str(repository / "worker-envs/opencascade/motion_worker.py")
    return _worker_result(command, {"action": "motion_interference", **arguments}, 600, "collision")
