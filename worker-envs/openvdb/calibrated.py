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
    # A half-cell halo contains the nearest periodic sheets while keeping the
    # reinitialization volume proportional to the requested design envelope.
    pad = math.ceil(cell / (2 * voxel))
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
    # Construct a signed distance to the periodic mid-surface within its half-cell halo.
    midpoint = rebuild(implicit, voxel, max(4, math.ceil(cell / (2 * voxel))))
    distance_background = midpoint.background
    interior = np.empty(tuple(dims), dtype=np.float32)
    midpoint.copyToArray(interior)
    density = parameters.get("relative_density")
    gradient = np.asarray(parameters.get("relative_density_gradient", (0, 0, 0)), dtype=float)
    local_density_profile = []
    local_half_thicknesses = None
    if density is not None and np.any(gradient):
        coordinates = np.meshgrid(
            *(
                2 * np.arange(count, dtype=np.float32) * voxel / extent - 1
                for count, extent in zip(dims, size, strict=True)
            ),
            indexing="ij",
            sparse=True,
        )
        target_density = float(density) + sum(
            gradient[axis] * coordinates[axis] for axis in range(3)
        )
        lower, upper = float(target_density.min()), float(target_density.max())
        calibration_edges = np.linspace(lower, upper, 4)
        centers = []
        band_masks = []
        band_distances = []
        distances = np.abs(interior)
        for index, (low, high) in enumerate(
            zip(calibration_edges[:-1], calibration_edges[1:], strict=True)
        ):
            mask = (target_density >= low) & (
                target_density <= high if index == 2 else target_density < high
            )
            local_distances = distances[mask]
            local_targets = target_density[mask]
            if local_distances.size < 32:
                raise ValueError("Local density calibration has insufficient voxel samples")
            center_density = float(local_targets.mean())
            centers.append(center_density)
            band_masks.append(mask)
            band_distances.append(local_distances)

        calibration_quantiles = np.asarray(centers, dtype=float)
        calibration_iterations = 0
        density_tolerance = float(parameters["density_tolerance"])
        for calibration_iterations in range(1, 5):
            half_thicknesses = [
                float(np.quantile(local_distances, quantile))
                for local_distances, quantile in zip(
                    band_distances, calibration_quantiles, strict=True
                )
            ]
            if any(value < 2 * voxel for value in half_thicknesses):
                raise ValueError(
                    "Requested local density produces walls thinner than four voxels; reduce voxel_size"
                )
            if any(value >= distance_background - voxel for value in half_thicknesses):
                raise ValueError("Requested local density exceeds the available distance band")
            graded = openvdb.FloatGrid(background=float(max(half_thicknesses) + 2 * voxel))
            graded.transform = openvdb.createLinearTransform(voxelSize=voxel)
            graded.copyFromArray(
                np.asarray(
                    np.abs(interior) - np.interp(target_density, centers, half_thicknesses),
                    dtype=np.float32,
                )
            )
            # Preserve the original clipping grid for the next measured-calibration pass.
            graded.combine(clip.deepCopy(), max)
            points, triangles, quads = graded.convertToPolygons()
            if len(points) < 4 or len(triangles) + len(quads) < 2:
                raise ValueError(
                    "Calibrated lattice did not produce a clipped closed surface on pass "
                    f"{calibration_iterations}; quantiles={calibration_quantiles.tolist()}, "
                    f"half_thicknesses={half_thicknesses}"
                )
            midpoint = openvdb.FloatGrid.createLevelSetFromPolygons(
                points,
                triangles=triangles if len(triangles) else None,
                quads=quads if len(quads) else None,
                transform=openvdb.createLinearTransform(voxelSize=voxel),
                halfWidth=3.0,
            )
            final_values = np.empty(tuple(dims), dtype=np.float32)
            midpoint.copyToArray(final_values)
            measured_densities = np.asarray(
                [np.mean(final_values[mask] < 0) for mask in band_masks], dtype=float
            )
            density_errors = np.asarray(centers) - measured_densities
            if np.max(np.abs(density_errors)) <= density_tolerance * 0.5:
                break
            if calibration_iterations == 4:
                break
            calibration_quantiles = np.clip(calibration_quantiles + 0.75 * density_errors, 0.1, 0.8)
        local_half_thicknesses = half_thicknesses
        local_density_profile = [
            {
                "target_relative_density": target,
                "sampled_relative_density": float(measured),
                "calibration_quantile": float(quantile),
                "sample_count": int(np.count_nonzero(mask)),
            }
            for target, measured, quantile, mask in zip(
                centers, measured_densities, calibration_quantiles, band_masks, strict=True
            )
        ]
    else:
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
    if local_half_thicknesses is None:
        midpoint.combine(clip, max)
        result = rebuild(midpoint, voxel, 3)
    else:
        result = midpoint
    final_values = np.empty(tuple(dims), dtype=np.float32)
    result.copyToArray(final_values)
    evidence = {
        "wall_thickness_mm": 2 * half_thickness
        if local_half_thicknesses is None
        else [2 * value for value in local_half_thicknesses],
        "thickness_resolution_mm": 2 * voxel,
        "density_calibration": "openvdb_distance_quantile_with_final_field_feedback",
        "density_calibration_iterations": calibration_iterations
        if local_half_thicknesses is not None
        else 1,
        "sampled_relative_density": float(np.mean(final_values < 0)),
        "requested_relative_density": density,
        "requested_relative_density_gradient": gradient.tolist(),
        "local_density_profile": local_density_profile,
        "clip_volume_mm3": float(np.prod(size)),
    }
    return result, evidence
