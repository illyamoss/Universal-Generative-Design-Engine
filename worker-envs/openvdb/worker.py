"""Isolated OpenVDB operations; only files and JSON metadata cross this boundary."""

import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
import openvdb
from calibrated import lattice as calibrated_lattice
from field_tools import csg, distance_evidence, rebuild

MAX_ACTIVE_VOXELS = 1_000_000
MAX_MESH_TRIANGLES = 2_000_000


def _version() -> str:
    return ".".join(map(str, openvdb.LIBRARY_VERSION))


def _write_mesh(grid: Any, output_path: Path, adaptivity: float = 0) -> dict[str, Any]:
    points, triangles, quads = grid.convertToPolygons(adaptivity=adaptivity)
    if len(points) < 4 or len(triangles) + 2 * len(quads) < 4:
        raise ValueError("OpenVDB extraction returned no closed surface")
    faces = [*(triangles.tolist())]
    for a, b, c, d in quads:
        faces.extend(([a, b, c], [a, c, d]))
    if len(faces) > MAX_MESH_TRIANGLES:
        raise ValueError("Extracted mesh exceeds the two million triangle limit")
    with output_path.open("w", encoding="utf-8", newline="\n") as stream:
        for x, y, z in points:
            stream.write(f"v {float(x):.9g} {float(y):.9g} {float(z):.9g}\n")
        for a, b, c in faces:
            stream.write(f"f {int(a) + 1} {int(b) + 1} {int(c) + 1}\n")
    return {"vertex_count": len(points), "triangle_count": len(faces)}


def _finish(grid: Any, vdb_path: Path, mesh_path: Path, operation: str) -> dict[str, Any]:
    active = int(grid.activeVoxelCount())
    if active == 0 or active > MAX_ACTIVE_VOXELS:
        raise ValueError("OpenVDB result is empty or exceeds the one million active voxel limit")
    grid.name = "distance"
    grid["sign_convention"] = "negative_inside"
    openvdb.write(str(vdb_path), grid)
    mesh = _write_mesh(grid, mesh_path)
    points, _, _ = grid.convertToPolygons()
    bounds = [points.min(axis=0).tolist(), points.max(axis=0).tolist()]
    return {
        "operation": operation,
        "backend": "openvdb",
        "backend_version": _version(),
        "representation": "openvdb_level_set",
        "voxel_size_mm": list(grid.transform.voxelSize()),
        "background_mm": float(grid.background),
        "active_voxel_count": active,
        "bounds_mm": bounds,
        **mesh,
    }


def _read_grid(path: str) -> Any:
    grid = openvdb.read(path, "distance")
    if grid.gridClass != "level set":
        raise ValueError("Managed OpenVDB asset is not a level-set grid")
    return grid


def run(request: dict[str, Any]) -> dict[str, Any]:
    operation = request["operation"]
    vdb_path = Path(request["vdb_path"])
    mesh_path = Path(request["mesh_path"])
    parameters = request["parameters"]
    evidence: dict[str, Any] = {}
    if operation == "field_sphere":
        voxel = float(parameters["voxel_size_mm"])
        center = tuple(float(value) for value in parameters["center_mm"])
        grid = openvdb.createLevelSetSphere(
            float(parameters["radius_mm"]),
            center=center,
            voxelSize=voxel,
            halfWidth=float(parameters["half_width_voxels"]),
        )
    elif operation in {"field_reinitialize", "field_offset"}:
        source = _read_grid(request["source_vdb_path"])
        voxel = float(source.transform.voxelSize()[0])
        if operation == "field_offset":
            if source.metadata.get("distance_state") not in {"native", "reinitialized"}:
                raise ValueError("Distance-sensitive offsets require a reinitialized field")
            distance = float(parameters["distance"])
            if abs(distance) + 2 * voxel >= source.background:
                raise ValueError(
                    "Offset exceeds the qualified distance band; reinitialize with a wider band"
                )
            source.mapAll(lambda value: value - distance)
            half_width = 5
        else:
            voxel = float(parameters["voxel_size"])
            half_width = parameters["half_width_voxels"]
        grid = rebuild(source, voxel, half_width)
        evidence["distance_qualification"] = distance_evidence(grid)
    elif operation == "field_lattice_calibrated":
        voxel = float(parameters["voxel_size"])
        with np.load(request["clip_mesh_arrays_path"], allow_pickle=False) as arrays:
            clip = openvdb.FloatGrid.createLevelSetFromPolygons(
                np.ascontiguousarray(arrays["vertices"], dtype=np.float32),
                triangles=np.ascontiguousarray(arrays["faces"], dtype=np.uint32),
                transform=openvdb.createLinearTransform(voxelSize=voxel),
                halfWidth=3,
            )
        grid, evidence = calibrated_lattice(parameters, clip)
    elif operation == "field_from_mesh":
        with np.load(request["mesh_arrays_path"], allow_pickle=False) as arrays:
            points = np.ascontiguousarray(arrays["vertices"], dtype=np.float32)
            triangles = np.ascontiguousarray(arrays["faces"], dtype=np.uint32)
        if len(triangles) == 0:
            raise ValueError("Mesh conversion requires a non-empty closed triangle mesh")
        grid = openvdb.FloatGrid.createLevelSetFromPolygons(
            points,
            triangles=triangles,
            transform=openvdb.createLinearTransform(voxelSize=float(parameters["voxel_size_mm"])),
            halfWidth=float(parameters["half_width_voxels"]),
        )
    elif operation == "field_boolean":
        target = _read_grid(request["target_vdb_path"])
        tool = _read_grid(request["tool_vdb_path"])
        tolerance = max(1e-6, float(parameters["voxel_size_mm"]) * 1e-6)
        if any(
            not math.isclose(a, b, rel_tol=0, abs_tol=tolerance)
            for a, b in zip(target.transform.voxelSize(), tool.transform.voxelSize(), strict=True)
        ):
            raise ValueError("Field operands require matching voxel sizes")
        mode = parameters["mode"]
        if mode == "union":
            combine = min
        elif mode == "intersection":
            combine = max
        elif mode == "difference":

            def combine(a: float, b: float) -> float:
                return max(a, -b)

        else:
            sharpness = float(parameters["sharpness_per_mm"])

            def combine(a: float, b: float) -> float:
                nearest = min(a, b)
                return (
                    nearest
                    - math.log(
                        math.exp(-sharpness * (a - nearest)) + math.exp(-sharpness * (b - nearest))
                    )
                    / sharpness
                )

        if mode in {"union", "difference", "intersection"}:
            grid = csg(target, tool, mode)
        else:
            grid = target.deepCopy()
            grid.combine(tool, combine)
    elif operation == "field_to_mesh":
        grid = _read_grid(request["source_vdb_path"])
        counts = _write_mesh(grid, mesh_path, float(parameters["adaptivity"]))
        points, _, _ = grid.convertToPolygons(adaptivity=float(parameters["adaptivity"]))
        return {
            "operation": operation,
            "backend": "openvdb",
            "backend_version": _version(),
            "representation": "manifold_mesh",
            "voxel_size_mm": list(grid.transform.voxelSize()),
            "bounds_mm": [points.min(axis=0).tolist(), points.max(axis=0).tolist()],
            **counts,
        }
    elif operation == "field_lattice":
        size = np.asarray(parameters["size_mm"], dtype=np.float64)
        voxel = float(parameters["voxel_size_mm"])
        cell = float(parameters["cell_size_mm"])
        # Dense evaluation is bounded before allocation; the resulting field stays sparse on disk.
        dims = np.ceil(size / voxel).astype(int) + 1
        if int(np.prod(dims, dtype=np.int64)) > MAX_ACTIVE_VOXELS:
            raise ValueError("Lattice exceeds the one million voxel evaluation limit")
        x = np.arange(dims[0]) * voxel * (2 * math.pi / cell)
        y = np.arange(dims[1]) * voxel * (2 * math.pi / cell)
        z = np.arange(dims[2]) * voxel * (2 * math.pi / cell)
        rx, ry, rz = np.deg2rad(parameters["orientation_deg"])
        xx, yy, zz = np.meshgrid(x, y, z, indexing="ij", sparse=True)
        # Inverse XYZ Euler rotation maps world sample coordinates into lattice coordinates.
        cx, cy, cz = math.cos(rx), math.cos(ry), math.cos(rz)
        sx, sy, sz = math.sin(rx), math.sin(ry), math.sin(rz)
        local_x = cy * cz * xx + cy * sz * yy - sy * zz
        local_y = (cz * sy * sx - sz * cx) * xx + (sz * sy * sx + cz * cx) * yy + cy * sx * zz
        local_z = (cz * sy * cx + sz * sx) * xx + (sz * sy * cx - cz * sx) * yy + cy * cx * zz
        family = parameters["family"]
        if family == "gyroid":
            values = (
                np.sin(local_x) * np.cos(local_y)
                + np.sin(local_y) * np.cos(local_z)
                + np.sin(local_z) * np.cos(local_x)
            )
        elif family == "schwarz_p":
            values = np.cos(local_x) + np.cos(local_y) + np.cos(local_z)
        else:
            values = (
                np.sin(local_x) * np.sin(local_y) * np.sin(local_z)
                + np.sin(local_x) * np.cos(local_y) * np.cos(local_z)
                + np.cos(local_x) * np.sin(local_y) * np.cos(local_z)
                + np.cos(local_x) * np.cos(local_y) * np.sin(local_z)
            )
        threshold = float(parameters["surface_threshold"])
        gradient = parameters["density_gradient"]
        threshold = threshold + sum(
            gradient[axis] * (coordinate / size[axis] - 0.5)
            for axis, coordinate in enumerate((xx, yy, zz))
        )
        if family == "gyroid":
            values = np.abs(values) - threshold
        else:
            values = values - threshold
        values = np.asarray(values, dtype=np.float32)
        # Clip the periodic implicit surface with an OpenVDB level set generated from a Manifold box.
        with np.load(request["clip_mesh_arrays_path"], allow_pickle=False) as arrays:
            clip = openvdb.FloatGrid.createLevelSetFromPolygons(
                np.ascontiguousarray(arrays["vertices"], dtype=np.float32),
                triangles=np.ascontiguousarray(arrays["faces"], dtype=np.uint32),
                transform=openvdb.createLinearTransform(voxelSize=voxel),
                halfWidth=3.0,
            )
        grid = openvdb.FloatGrid(background=float(np.max(values)) + 1)
        grid.transform = openvdb.createLinearTransform(voxelSize=voxel)
        grid.gridClass = "level set"
        grid.copyFromArray(values)
        grid.combine(clip, max)
        points, triangles, quads = grid.convertToPolygons()
        if len(points) < 4 or len(triangles) + len(quads) < 2:
            raise ValueError("Lattice recipe did not produce a closed clipped surface")
        grid = openvdb.FloatGrid.createLevelSetFromPolygons(
            points,
            triangles=triangles if len(triangles) else None,
            quads=quads if len(quads) else None,
            transform=openvdb.createLinearTransform(voxelSize=voxel),
            halfWidth=3.0,
        )
    else:
        raise ValueError(f"Unsupported OpenVDB operation: {operation}")
    if operation in {"field_sphere", "field_from_mesh"}:
        grid["distance_state"] = "native"
    elif operation == "field_boolean":
        grid["distance_state"] = "approximate"
    return {
        **_finish(grid, vdb_path, mesh_path, operation),
        **evidence,
        "distance_state": grid.metadata.get("distance_state", "unqualified"),
    }


def main() -> None:
    try:
        result = run(json.load(sys.stdin))
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from exc
    print(json.dumps(result))


if __name__ == "__main__":
    main()
