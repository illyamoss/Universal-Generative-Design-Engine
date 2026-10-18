"""Process boundary for Manifold geometry and GLB preview creation."""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any


class BackendFailure(Exception):
    pass


def _request(request: dict[str, Any], output: Path) -> dict[str, Any]:
    environment = dict(os.environ)
    process = subprocess.run(
        [sys.executable, "-m", "design_engine.workers.geometry"],
        input=json.dumps({**request, "output_path": str(output)}),
        text=True,
        capture_output=True,
        timeout=30,
        env=environment,
        check=False,
    )
    if process.returncode != 0:
        diagnostic = process.stderr[-1000:].strip()
        if not diagnostic:
            diagnostic = f"Manifold worker exited with code {process.returncode}"
        raise BackendFailure(diagnostic)
    try:
        result: dict[str, Any] = json.loads(process.stdout)
    except (ValueError, TypeError) as exc:
        raise BackendFailure("Manifold worker returned invalid metadata") from exc
    if not output.exists() or output.stat().st_size == 0:
        raise BackendFailure("Manifold worker produced no preview")
    mesh_path = Path(request["mesh_path"])
    if not mesh_path.exists() or mesh_path.stat().st_size == 0:
        raise BackendFailure("Manifold worker produced no authoritative mesh")
    return result


def create_primitive(
    primitive: str, parameters: dict[str, Any], output: Path, mesh_output: Path | None = None
) -> dict[str, Any]:
    mesh_path = mesh_output or output.with_suffix(".obj")
    return _request(
        {"primitive": primitive, "parameters": parameters, "mesh_path": str(mesh_path)}, output
    )


def boolean_mesh(
    target: Path, tool: Path, mode: str, output: Path, mesh_output: Path
) -> dict[str, Any]:
    return _request(
        {
            "operation": "boolean",
            "target_path": str(target),
            "tool_path": str(tool),
            "mode": mode,
            "mesh_path": str(mesh_output),
        },
        output,
    )


def validate_mesh(source: Path, output: Path, mesh_output: Path) -> dict[str, Any]:
    return _request(
        {
            "operation": "validate_mesh",
            "source_path": str(source),
            "mesh_path": str(mesh_output),
        },
        output,
    )


def mesh_to_stl(source: Path, output: Path) -> dict[str, Any]:
    """Export a managed millimeter mesh to STL after independent solid checks."""
    import math

    import numpy as np
    import trimesh

    loaded = trimesh.load(source, force="mesh", process=False)
    if (
        not isinstance(loaded, trimesh.Trimesh)
        or loaded.is_empty
        or len(loaded.faces) == 0
        or not loaded.is_watertight
        or not loaded.is_winding_consistent
        or len(loaded.faces) > 200_000
        or not np.isfinite(loaded.vertices).all()
        or not math.isfinite(float(loaded.volume))
        or loaded.volume <= 0
    ):
        raise BackendFailure(
            "Mesh-to-CAD requires a finite, consistently oriented closed solid with at most 200,000 triangles"
        )
    exported = loaded.export(file_type="stl")
    if not isinstance(exported, bytes) or not exported:
        raise BackendFailure("Trimesh STL writer returned no binary geometry")
    output.write_bytes(exported)
    return {
        "volume_mm3": float(loaded.volume),
        "bounds_mm": loaded.bounds.tolist(),
        "vertex_count": len(loaded.vertices),
        "triangle_count": len(loaded.faces),
        "watertight": True,
        "winding_consistent": True,
        "unit": "mm",
    }


def import_mesh(
    source: Path, source_unit: str, output: Path, mesh_output: Path, source_up_axis: str = "Z"
) -> dict[str, Any]:
    return _request(
        {
            "operation": "import_mesh",
            "source_path": str(source),
            "source_unit": source_unit,
            "source_up_axis": source_up_axis,
            "mesh_path": str(mesh_output),
        },
        output,
    )
