"""Library-backed surface reconstruction and sampled distance qualification."""

import math
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import openvdb


def rebuild(grid: Any, voxel_size: float, half_width: float) -> Any:
    points, triangles, quads = grid.convertToPolygons(adaptivity=0)
    if len(points) < 4 or len(triangles) + 2 * len(quads) > 2_000_000:
        raise ValueError("Reinitialization surface is empty or exceeds the triangle budget")
    dimensions = np.ceil(np.ptp(points, axis=0) / voxel_size) + 2 * half_width + 3
    if np.prod(dimensions) > 1_000_000:
        raise ValueError(
            "Reinitialization exceeds the one million voxel allocation budget; "
            f"required sample dimensions are {dimensions.astype(int).tolist()} "
            f"for surface bounds {points.min(axis=0).tolist()} to {points.max(axis=0).tolist()}"
        )
    if not math.isclose(grid.transform.voxelSize()[0], voxel_size, rel_tol=1e-6):
        raise ValueError("Sign-preserving reinitialization requires unchanged voxel_size")
    binding = Path(sys.prefix) / "bin" / "ugde-vdb-rebuild"
    if not binding.is_file():
        raise ValueError(
            "Build the native OpenVDB oracle binding with worker-envs/openvdb/build.py"
        )
    with tempfile.TemporaryDirectory(prefix="ugde-vdb-oracle-") as directory:
        source, output = Path(directory) / "source.vdb", Path(directory) / "result.vdb"
        grid.name = "distance"
        openvdb.write(str(source), grid)
        completed = subprocess.run(
            [str(binding), str(source), str(output), str(voxel_size), str(half_width)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if completed.returncode != 0 or not output.is_file():
            raise ValueError(completed.stderr[-1000:] or "OpenVDB oracle binding failed")
        result = openvdb.read(str(output), "distance")
    result["distance_state"] = "reinitialized"
    result["reinitialization_method"] = "openvdb_mesh_to_volume_with_source_sign_oracle"
    return result


def distance_evidence(grid: Any) -> dict[str, Any]:
    lower, upper = grid.evalActiveVoxelBoundingBox()
    shape = tuple(b - a + 1 for a, b in zip(lower, upper, strict=True))
    if math.prod(shape) > 1_000_000:
        raise ValueError("Distance qualification exceeds the one million sample budget")
    values = np.empty(shape, dtype=np.float32)
    grid.copyToArray(values, ijk=lower)
    voxel = grid.transform.voxelSize()[0]
    gradient = np.gradient(values, voxel)
    norm = np.sqrt(sum(component * component for component in gradient))
    # Exclude clipped band edges and the medial axis; report coverage rather than a global proof.
    mask = (np.abs(values) >= voxel) & (np.abs(values) <= min(2 * voxel, grid.background - voxel))
    mask[[0, -1], :, :] = False
    mask[:, [0, -1], :] = False
    mask[:, :, [0, -1]] = False
    residuals = np.abs(norm[mask] - 1)
    if residuals.size < 8:
        raise ValueError("Field has insufficient resolved samples for distance qualification")
    rms = float(np.sqrt(np.mean(residuals**2)))
    if not math.isfinite(rms) or rms > 0.35:
        raise ValueError("Reinitialized field failed the sampled signed-distance gradient check")
    return {
        "sample_count": int(residuals.size),
        "gradient_rms_residual": rms,
        "gradient_rms_limit": 0.35,
        "coverage": "resolved narrow-band samples; excludes medial axes",
    }


def csg(target: Any, tool: Any, mode: str) -> Any:
    binding = Path(sys.prefix) / "bin" / "ugde-vdb-rebuild"
    with tempfile.TemporaryDirectory(prefix="ugde-vdb-csg-") as directory:
        a, b, output = (Path(directory) / name for name in ("a.vdb", "b.vdb", "result.vdb"))
        target.name = tool.name = "distance"
        openvdb.write(str(a), target)
        openvdb.write(str(b), tool)
        completed = subprocess.run(
            [str(binding), "csg", str(a), str(b), str(output), mode],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if completed.returncode != 0:
            raise ValueError(completed.stderr[-1000:] or "Native CSG failed")
        return openvdb.read(str(output), "distance")
