"""Physical sheet-lattice recipes using OpenVDB distances and NumPy quantiles."""

import math
from typing import Any

import numpy as np
import openvdb
from field_tools import rebuild


def lattice(parameters: dict[str, Any], clip: Any) -> tuple[Any, dict[str, Any]]:
    voxel = float(parameters["voxel_size"])
    cell = float(parameters["cell_size"])
    size = np.asarray(parameters["size"], dtype=float)
    pad = math.ceil(cell / voxel)
    dims = np.ceil(size / voxel).astype(int) + 1
    shape = dims + 2 * pad
    if np.prod(shape) > 1_000_000:
        raise ValueError("Padded lattice exceeds one million samples")
    xyz = np.meshgrid(*(np.arange(-pad, d + pad) * voxel for d in dims), indexing="ij", sparse=True)
    rx, ry, rz = np.deg2rad(parameters["orientation_deg"])
    cx, cy, cz = np.cos((rx, ry, rz))
    sx, sy, sz = np.sin((rx, ry, rz))
    xx, yy, zz = xyz
    x = (cy * cz * xx + cy * sz * yy - sy * zz) * 2 * math.pi / cell
    y = (
        ((cz * sy * sx - sz * cx) * xx + (sz * sy * sx + cz * cx) * yy + cy * sx * zz)
        * 2
        * math.pi
        / cell
    )
    z = (
        ((cz * sy * cx + sz * sx) * xx + (sz * sy * cx - cz * sx) * yy + cy * cx * zz)
        * 2
        * math.pi
        / cell
    )
    family = parameters["family"]
    if family == "gyroid":
        values = np.sin(x) * np.cos(y) + np.sin(y) * np.cos(z) + np.sin(z) * np.cos(x)
    elif family == "schwarz_p":
        values = np.cos(x) + np.cos(y) + np.cos(z)
    else:
        values = (
            np.sin(x) * np.sin(y) * np.sin(z)
            + np.sin(x) * np.cos(y) * np.cos(z)
            + np.cos(x) * np.sin(y) * np.cos(z)
            + np.cos(x) * np.cos(y) * np.sin(z)
        )
    implicit = openvdb.FloatGrid(background=4.0)
    implicit.transform = openvdb.createLinearTransform(voxelSize=voxel)
    implicit.copyFromArray(np.asarray(values, dtype=np.float32), ijk=(-pad, -pad, -pad))
    # Construct a signed distance to the periodic mid-surface, with a one-cell guard region.
    midpoint = rebuild(implicit, voxel, max(4, math.ceil(cell / (2 * voxel))))
    interior = np.empty(tuple(dims), dtype=np.float32)
    midpoint.copyToArray(interior)
    density = parameters.get("relative_density")
    if density is not None:
        half_thickness = float(np.quantile(np.abs(interior), float(density)))
    else:
        half_thickness = float(parameters["wall_thickness"]) / 2
    if half_thickness < 2 * voxel:
        raise ValueError(
            "Requested density produces walls thinner than four voxels; reduce voxel_size"
        )
    if half_thickness >= midpoint.background - voxel:
        raise ValueError("Requested thickness exceeds the available distance band")
    midpoint.mapAll(lambda value: abs(value) - half_thickness)
    midpoint.combine(clip, max)
    result = rebuild(midpoint, voxel, 3)
    evidence = {
        "wall_thickness_mm": 2 * half_thickness,
        "thickness_resolution_mm": 2 * voxel,
        "density_calibration": "numpy_quantile_of_openvdb_mid_surface_distance",
        "sampled_relative_density": float(np.mean(np.abs(interior) <= half_thickness)),
        "requested_relative_density": density,
        "clip_volume_mm3": float(np.prod(size)),
    }
    return result, evidence
