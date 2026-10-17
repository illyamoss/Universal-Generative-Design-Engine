"""Bounded, offline Gmsh/CalculiX execution with owned-container cleanup."""

import json
import logging
import os
import shutil
import subprocess
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from design_engine.analysis_verification import assess_refinement, assess_solution

logger = logging.getLogger(__name__)

DEFAULT_IMAGE = "ugde-analysis:gmsh4.15.2-ccx2.21-su2.8.5.0"


class AnalysisFailure(Exception):
    def __init__(self, message: str, stage: str = "worker") -> None:
        self.stage = stage
        super().__init__(message)


class AnalysisCancelled(AnalysisFailure):
    """The owning job was cancelled or lost its attempt lease."""


def run(
    directory: Path, *, cancelled: Callable[[], bool] | None = None, job_id: str | None = None
) -> dict[str, Any]:
    request = json.loads((directory / "request.json").read_text())
    verification = request["arguments"].get("verification")
    sizes = verification.get("mesh_sizes_mm") if verification else None
    if not sizes:
        report = _run_single(directory, cancelled=cancelled, job_id=job_id)
        if request["name"] != "mesh.generate":
            assess_solution(report)
            (directory / "report.json").write_text(json.dumps(report, indent=2))
        return report
    reports = []
    for index, size in enumerate(sizes):
        if cancelled is not None and cancelled():
            raise AnalysisCancelled("Refinement study cancelled or attempt superseded")
        level = directory / "refinement" / f"level_{index:03}"
        level.mkdir(parents=True)
        shutil.copyfile(directory / "source.step", level / "source.step")
        arguments = {
            **request["arguments"],
            "size_mm": size,
            "verification": {**verification, "mesh_sizes_mm": None},
        }
        (level / "request.json").write_text(json.dumps({**request, "arguments": arguments}))
        try:
            report = _run_single(level, cancelled=cancelled, job_id=job_id)
        except AnalysisCancelled:
            raise
        except AnalysisFailure as exc:
            raise AnalysisFailure(f"Refinement level {index}: {exc}", exc.stage) from exc
        reports.append(
            {**report, "size_mm": size, "evidence_directory": str(level.relative_to(directory))}
        )
        if (
            sum(path.stat().st_size for path in directory.rglob("*") if path.is_file())
            > 256 * 1024 * 1024
        ):
            raise AnalysisFailure(
                "Refinement evidence exceeds the 256 MiB delivery budget", "refinement"
            )
    # The selected result/mesh/solver deck always belong to the finest requested mesh.
    for path in level.iterdir():
        if path.is_file() and path.name not in {"source.step", "request.json"}:
            shutil.copyfile(path, directory / path.name)
    report = dict(reports[-1])
    report["refinement"] = assess_refinement(reports, verification)
    report["mesh_adequacy"] = report["refinement"]["status"]
    assess_solution(report)
    (directory / "report.json").write_text(json.dumps(report, indent=2))
    return report


def _run_single(
    directory: Path, *, cancelled: Callable[[], bool] | None = None, job_id: str | None = None
) -> dict[str, Any]:
    repository = Path(__file__).resolve().parents[3]
    # Execute the exact script retained as evidence, even if a deployment updates
    # the repository while a solver is running. It is immutable for this run.
    worker = directory / "worker_source"
    worker.mkdir()
    shutil.copyfile(repository / "worker-envs/analysis/worker.py", worker / "worker.py")
    name = "ugde-analysis-" + uuid.uuid4().hex
    image = os.environ.get("UGDE_ANALYSIS_IMAGE", DEFAULT_IMAGE)
    command = [
        "docker",
        "run",
        "--rm",
        "--name",
        name,
        "--platform",
        "linux/amd64",
        "--pull",
        "never",
        "--network",
        "none",
        "--cpus",
        "2",
        "--memory",
        "2g",
        "--pids-limit",
        "128",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--tmpfs",
        "/tmp:rw,size=128m",
        "--mount",
        f"type=bind,src={worker},dst=/worker,readonly",
        "--mount",
        f"type=bind,src={directory.resolve()},dst=/work",
        image,
    ]
    if job_id:
        command[2:2] = ["--label", "ugde.job_id=" + job_id]
    process = None
    try:
        process = subprocess.Popen(
            command, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        deadline = time.monotonic() + 190
        while True:
            if cancelled is not None and cancelled():
                raise AnalysisCancelled("Analysis job cancelled or attempt superseded")
            try:
                stdout, stderr = process.communicate(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() >= deadline:
                    raise AnalysisFailure("Analysis exceeded its bounded native runtime") from None
    except (OSError, subprocess.TimeoutExpired) as exc:
        (directory / "worker.log").write_text(str(exc), encoding="utf-8")
        raise AnalysisFailure(
            "Analysis worker could not complete; inspect diagnostic artifact"
        ) from exc
    finally:
        try:
            cleanup = subprocess.run(
                ["docker", "rm", "--force", name], capture_output=True, timeout=15, check=False
            )
            if cleanup.returncode and b"No such container" not in cleanup.stderr:
                logger.error(
                    "Could not confirm cleanup of owned analysis container",
                    extra={
                        "container": name,
                        "diagnostic": cleanup.stderr.decode(errors="replace")[-1000:],
                    },
                )
        except OSError, subprocess.TimeoutExpired:
            logger.exception(
                "Could not confirm cleanup of owned analysis container", extra={"container": name}
            )
        if process is not None and process.poll() is None:
            process.kill()
            process.communicate(timeout=5)
    (directory / "worker.log").write_text(stdout + "\n" + stderr, encoding="utf-8")
    if process.returncode:
        failure = directory / "failure.json"
        details = json.loads(failure.read_text()) if failure.is_file() else {}
        raise AnalysisFailure(
            str(
                details.get(
                    "message",
                    f"Analysis worker exited {process.returncode}; inspect diagnostic artifact",
                )
            ),
            str(details.get("stage", "worker")),
        )
    report = directory / "report.json"
    if not report.is_file():
        raise AnalysisFailure("Analysis worker returned no report")
    result: dict[str, Any] = json.loads(report.read_text())
    if result.get("execution") != "succeeded":
        raise AnalysisFailure("Analysis worker returned an incomplete result")
    return result
