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

from design_engine.adapters.runtime import DEFAULT_IMAGE, docker_executable
from design_engine.analysis_verification import (
    assess_refinement,
    assess_solution,
    assess_temporal_refinement,
)

logger = logging.getLogger(__name__)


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
    reports = []
    if sizes:
        for index, size in enumerate(sizes):
            if cancelled is not None and cancelled():
                raise AnalysisCancelled("Refinement study cancelled or attempt superseded")
            level = directory / "refinement" / f"level_{index:03}"
            level.mkdir(parents=True)
            for source in directory.glob("source*.step"):
                shutil.copyfile(source, level / source.name)
            arguments = {
                **request["arguments"],
                "size_mm": size,
                "verification": {**verification, "mesh_sizes_mm": None},
            }
            (level / "request.json").write_text(json.dumps({**request, "arguments": arguments}))
            try:
                level_report = _run_single(level, cancelled=cancelled, job_id=job_id)
            except AnalysisCancelled:
                raise
            except AnalysisFailure as exc:
                raise AnalysisFailure(f"Mesh refinement level {index}: {exc}", exc.stage) from exc
            reports.append(
                {
                    **level_report,
                    "size_mm": size,
                    "evidence_directory": str(level.relative_to(directory)),
                }
            )
            _enforce_evidence_budget(directory, "Mesh refinement")
        report = dict(reports[-1])
        report["refinement"] = assess_refinement(reports, verification)
        report["mesh_adequacy"] = report["refinement"]["status"]
        selected_directory = directory / reports[-1]["evidence_directory"]
        _publish_selected_run(selected_directory, directory)
    else:
        report = _run_single(directory, cancelled=cancelled, job_id=job_id)

    factors = verification.get("time_step_refinement_factors") if verification else None
    if factors:
        arguments = request["arguments"]
        if request["name"] == "analysis.fluid_internal":
            schedule_key = "transient"
            transient = arguments[schedule_key]
        elif arguments.get("dynamics"):
            schedule_key = "dynamics"
            transient = arguments[schedule_key]
        else:
            schedule_key = "thermal"
            transient = arguments[schedule_key]["transient"]
        mesh_size = sizes[-1] if sizes else request["arguments"]["size_mm"]
        mesh_refinement = report.get("refinement")
        base_report = dict(report)
        base_report.pop("refinement", None)
        base_report.update(
            time_step_refinement_factor=1,
            time_step_s=transient["time_step_s"],
            time_steps=transient["time_steps"],
        )
        base_source = directory / base_report.get("evidence_directory", ".")
        base_report["evidence_directory"] = _archive_temporal_baseline(directory, base_source)
        temporal_reports = [base_report]
        _enforce_evidence_budget(directory, "Time-step refinement")
        for index, factor in enumerate(factors[1:], start=1):
            if cancelled is not None and cancelled():
                raise AnalysisCancelled("Time-step refinement cancelled or attempt superseded")
            level = directory / "temporal" / f"level_{index:03}"
            level.mkdir(parents=True)
            for source in directory.glob("source*.step"):
                shutil.copyfile(source, level / source.name)
            arguments = {
                **request["arguments"],
                "size_mm": mesh_size,
                "verification": {
                    **verification,
                    "mesh_sizes_mm": None,
                    "time_step_refinement_factors": None,
                },
            }
            refined_schedule = {
                **transient,
                "time_step_s": transient["time_step_s"] / factor,
                "time_steps": transient["time_steps"] * factor,
            }
            if schedule_key == "thermal":
                arguments["thermal"] = {**arguments["thermal"], "transient": refined_schedule}
            else:
                arguments[schedule_key] = refined_schedule
            if request["name"] != "analysis.fluid_internal":
                arguments["output_every_n_increments"] = (
                    request["arguments"].get("output_every_n_increments", 1) * factor
                )
            (level / "request.json").write_text(json.dumps({**request, "arguments": arguments}))
            try:
                level_report = _run_single(level, cancelled=cancelled, job_id=job_id)
            except AnalysisCancelled:
                raise
            except AnalysisFailure as exc:
                raise AnalysisFailure(
                    f"Time-step refinement level {index}: {exc}", exc.stage
                ) from exc
            temporal_reports.append(
                {
                    **level_report,
                    "size_mm": mesh_size,
                    "time_step_refinement_factor": factor,
                    "time_step_s": refined_schedule["time_step_s"],
                    "time_steps": refined_schedule["time_steps"],
                    "evidence_directory": str(level.relative_to(directory)),
                }
            )
            _enforce_evidence_budget(directory, "Time-step refinement")
        report = dict(temporal_reports[-1])
        report["temporal_refinement"] = assess_temporal_refinement(temporal_reports, verification)
        report["temporal_adequacy"] = report["temporal_refinement"]["status"]
        report["mesh_adequacy"] = base_report.get("mesh_adequacy", "not_evaluated")
        if sizes:
            report["refinement"] = mesh_refinement
        _publish_selected_run(directory / report["evidence_directory"], directory)

    if request["name"] != "mesh.generate":
        assess_solution(report)
    (directory / "report.json").write_text(json.dumps(report, indent=2))
    if sizes or factors:
        _enforce_evidence_budget(directory, "Analysis refinement")
    return report


def run_adjoint(
    directory: Path, *, cancelled: Callable[[], bool] | None = None, job_id: str | None = None
) -> dict[str, Any]:
    """Run one real SU2 direct/adjoint/projection evaluation in the pinned native worker."""
    request = json.loads((directory / "request.json").read_text())
    if request.get("name") != "optimization.adjoint":
        raise AnalysisFailure("Adjoint worker request has the wrong operation", "validation")
    return _run_single(directory, cancelled=cancelled, job_id=job_id, timeout_seconds=600)


def _publish_selected_run(source: Path, destination: Path) -> None:
    """Copy the chosen native run's top-level outputs into the ordinary result package."""
    if source.resolve() == destination.resolve():
        return
    for path in source.iterdir():
        if path.is_file() and path.name not in {"source.step", "request.json"}:
            shutil.copyfile(path, destination / path.name)


def _archive_temporal_baseline(directory: Path, source: Path) -> str:
    """Retain the base-step solution as the first complete temporal evidence level."""
    destination = directory / "temporal" / "level_000"
    if source.resolve() == directory.resolve():
        entries = [
            path for path in directory.iterdir() if path.name not in {"refinement", "temporal"}
        ]
        destination.mkdir(parents=True)
        for path in entries:
            target = destination / path.name
            if path.is_dir():
                shutil.copytree(path, target)
            else:
                shutil.copyfile(path, target)
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, destination)
    return str(destination.relative_to(directory))


def _enforce_evidence_budget(directory: Path, study: str) -> None:
    if (
        sum(path.stat().st_size for path in directory.rglob("*") if path.is_file())
        > 256 * 1024 * 1024
    ):
        raise AnalysisFailure(f"{study} evidence exceeds the 256 MiB delivery budget", "refinement")


def _run_single(
    directory: Path,
    *,
    cancelled: Callable[[], bool] | None = None,
    job_id: str | None = None,
    timeout_seconds: int = 180,
) -> dict[str, Any]:
    repository = Path(__file__).resolve().parents[3]
    # Execute the exact script retained as evidence, even if a deployment updates
    # the repository while a solver is running. It is immutable for this run.
    request = json.loads((directory / "request.json").read_text())
    if request["name"] == "analysis.fluid_internal":
        timeout_seconds = max(
            timeout_seconds, request["arguments"].get("solver_timeout_seconds", 150) + 30
        )
    elif request["name"] == "optimization.adjoint":
        timeout_seconds = max(
            timeout_seconds,
            request["arguments"]["analysis"].get("solver_timeout_seconds", 150) + 450,
        )
    worker = directory / "worker_source"
    worker.mkdir()
    shutil.copyfile(repository / "worker-envs/analysis/worker.py", worker / "worker.py")
    name = "ugde-analysis-" + uuid.uuid4().hex
    image = os.environ.get("UGDE_ANALYSIS_IMAGE", DEFAULT_IMAGE)
    arguments = request["arguments"]
    materials = [arguments.get("material"), *arguments.get("contact_materials", [])]
    materials += [ply["material"] for ply in (arguments.get("laminate") or {}).get("plies", [])]
    if any(material and material.get("kind") == "hashin_3d" for material in materials):
        image = os.environ.get("UGDE_COMPOSITE_IMAGE", DEFAULT_IMAGE + "-hashin1")
    docker = docker_executable()
    if docker is None:
        raise AnalysisFailure(
            "Docker CLI unavailable; set UGDE_DOCKER or install Docker", "runtime"
        )
    command = [
        docker,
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
        "--entrypoint",
        "/usr/bin/timeout",
        image,
        "--signal=KILL",
        str(timeout_seconds),
        "/opt/analysis/bin/python",
        "/worker/worker.py",
    ]
    if job_id:
        command[2:2] = ["--label", "ugde.job_id=" + job_id]
    process = None
    try:
        process = subprocess.Popen(
            command, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        deadline = time.monotonic() + timeout_seconds + 10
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
                [docker, "rm", "--force", name], capture_output=True, timeout=15, check=False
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
