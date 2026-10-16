"""Subprocess boundary for the isolated OpenCASCADE worker."""

import json
import logging
import os
import subprocess
from pathlib import Path
from typing import Any

import trimesh

logger = logging.getLogger(__name__)


class BackendFailure(Exception):
    """The OpenCASCADE worker failed or returned invalid output."""


class InvalidGeometry(BackendFailure):
    """The native worker rejected the supplied geometry."""


class EmptyResult(InvalidGeometry):
    """A requested operation produced no volumetric solid."""


def create_solid(
    primitive: str, parameters: dict[str, Any], step: Path, stl: Path
) -> dict[str, Any]:
    repository = Path(__file__).resolve().parents[3]
    worker = repository / "worker-envs" / "opencascade" / "worker.py"
    default_python = repository / ".data" / "native-workers" / "opencascade" / "bin" / "python"
    python = os.environ.get("UGDE_OCC_PYTHON", str(default_python))
    request = {
        "primitive": primitive,
        "parameters": parameters,
        "step_path": str(step),
        "stl_path": str(stl),
    }
    try:
        completed = subprocess.run(
            [python, str(worker)],
            input=json.dumps(request),
            text=True,
            capture_output=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BackendFailure(f"OpenCASCADE worker could not complete: {exc}") from exc
    measurements: dict[str, Any] | None = None
    for line in completed.stdout.splitlines():
        try:
            candidate = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(candidate, dict):
            error = candidate.get("error")
            if (
                completed.returncode == 1
                and isinstance(error, dict)
                and error.get("code") == "backend_failure"
            ):
                message = str(error.get("message", "OpenCASCADE operation failed"))
                diagnostic = completed.stderr[-2000:] or completed.stdout[-2000:]
                logger.error(
                    "OpenCASCADE operation failed: %s",
                    diagnostic,
                    extra={
                        "operation": primitive,
                        "backend": "opencascade",
                        "diagnostic": diagnostic,
                    },
                )
                raise BackendFailure(message)
            if completed.returncode == 2 and isinstance(error, dict):
                if error.get("code") == "empty_result":
                    raise EmptyResult(str(error.get("message", "No volumetric result")))
                if error.get("code") == "invalid_input":
                    raise InvalidGeometry(str(error.get("message", "Invalid geometry")))
            if "volume_mm3" in candidate:
                measurements = candidate
    if completed.returncode != 0:
        logger.error(
            "OpenCASCADE worker failed: %s",
            completed.stderr[-2000:],
            extra={
                "operation": primitive,
                "backend": "opencascade",
                "returncode": completed.returncode,
                "diagnostic": completed.stderr[-2000:],
            },
        )
        raise BackendFailure(f"OpenCASCADE worker exited with code {completed.returncode}")
    if measurements is None or not step.is_file() or not stl.is_file():
        raise BackendFailure("OpenCASCADE worker returned incomplete artifacts or measurements")
    return measurements


def stl_to_glb(stl: Path, output: Path) -> None:
    mesh = trimesh.load(stl, force="mesh")
    if not isinstance(mesh, trimesh.Trimesh):
        raise BackendFailure("STL preview source did not contain a triangle mesh")
    # Native pole tessellation can contain zero-area STL faces; use library validation.
    mesh.update_faces(mesh.nondegenerate_faces())
    mesh.update_faces(mesh.unique_faces())
    mesh.remove_unreferenced_vertices()
    if mesh.is_empty:
        raise BackendFailure("STL preview source contains no nondegenerate triangles")
    mesh.apply_scale(0.001)  # type: ignore[no-untyped-call]  # trimesh exposes no method stubs.
    exported = mesh.export(file_type="glb")
    if not isinstance(exported, bytes):
        raise BackendFailure("trimesh GLB writer returned non-binary output")
    output.write_bytes(exported)
