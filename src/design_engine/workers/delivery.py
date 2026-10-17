"""Library-backed manufacturing policy evaluation and engineering mesh writers."""

import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
import trimesh

# Absorb floating-point noise in library-derived normals at the profile boundary.
ANGLE_TOLERANCE_DEG = 1e-6


def manufacturing(mesh: trimesh.Trimesh, profile: dict[str, Any]) -> dict[str, Any]:
    frame = profile["pose"]
    transform = trimesh.transformations.rotation_matrix(  # type: ignore[no-untyped-call]  # Native transform helper lacks stubs.
        math.radians(frame["angle_deg"]), frame["axis"]
    )
    transform[:3, 3] = frame["origin"]
    mesh = mesh.copy()
    mesh.apply_transform(transform)
    tolerance = profile["contact_tolerance"]
    overhang = np.degrees(np.arcsin(np.clip(-mesh.face_normals[:, 2], 0, 1)))
    heights = mesh.vertices[mesh.faces, 2]
    on_bed = np.max(np.abs(heights), axis=1) <= tolerance
    affected = np.flatnonzero(
        (overhang > profile["maximum_overhang_deg"] + ANGLE_TOLERANCE_DEG) & ~on_bed
    )
    in_envelope = bool(
        np.all(mesh.bounds[0] >= -tolerance)
        and np.all(mesh.bounds[1] <= np.array(profile["build_volume"]) + tolerance)
    )
    findings = {
        "closure": {
            "status": "pass" if mesh.is_watertight and mesh.is_winding_consistent else "fail",
            "method": "trimesh topology queries",
        },
        "build_envelope": {
            "status": "pass" if in_envelope else "fail",
            "bounds_mm": mesh.bounds.tolist(),
        },
        "unsupported_overhang": {
            "status": "fail" if len(affected) else "pass",
            "affected_triangle_count": len(affected),
            "affected_triangle_indices": affected[:1000].tolist(),
            "indices_truncated": len(affected) > 1000,
            "area_mm2": float(mesh.area_faces[affected].sum()),
            "coverage": "all triangles; bed contacts excluded; no supports assumed",
        },
    }
    if profile["minimum_wall"] is not None:
        findings["minimum_wall"] = {
            "status": "not_evaluated",
            "reason": "No qualified global minimum-wall evaluator is installed",
        }
    if profile["require_tool_access"]:
        findings["tool_access"] = {
            "status": "not_evaluated",
            "reason": "No qualified toolpath/access evaluator is installed",
        }
    statuses = [finding["status"] for finding in findings.values()]
    return {
        "status": "fail"
        if "fail" in statuses
        else "not_evaluated"
        if "not_evaluated" in statuses
        else "pass",
        "findings": findings,
    }


def main() -> None:
    request = json.load(sys.stdin)
    arguments = request["arguments"]
    meshes = []
    triangles = 0
    orientation_normalization = []
    for source in request["sources"]:
        mesh = trimesh.load(source["path"], force="mesh", process=True)
        if (
            not isinstance(mesh, trimesh.Trimesh)
            or mesh.is_empty
            or not np.isfinite(mesh.vertices).all()
        ):
            raise ValueError("Delivery requires nonempty finite geometry")
        if source.get("representation") == "openvdb_level_set":
            mesh.fix_normals(multibody=True)
            orientation_normalization.append(source["object_id"])
        triangles += len(mesh.faces)
        if triangles > 2_000_000:
            raise ValueError("Delivery exceeds the two million triangle scene budget")
        meshes.append((source["object_id"], mesh))
    result: dict[str, Any] = {
        "backend": "trimesh",
        "trimesh_version": trimesh.__version__,
        "triangle_count": triangles,
        "orientation_normalization": {
            "method": "trimesh.fix_normals(multibody=True) on derived OpenVDB surfaces",
            "object_ids": orientation_normalization,
        },
    }
    if request["name"] == "manufacturing.check":
        results = [
            {"object_id": identity, **manufacturing(mesh, arguments["profile"])}
            for identity, mesh in meshes
        ]
        statuses = [item["status"] for item in results]
        result.update(
            objects=results,
            status="fail"
            if "fail" in statuses
            else "not_evaluated"
            if "not_evaluated" in statuses
            else "pass",
            profile=arguments["profile"],
        )
    else:
        format = arguments["format"]
        if format in {"stl", "3mf"} and any(
            not mesh.is_watertight or not mesh.is_winding_consistent or mesh.volume <= 0
            for _, mesh in meshes
        ):
            raise ValueError(
                "Manufacturing mesh export requires closed oriented positive-volume solids"
            )
        if format == "stl":
            combined = trimesh.util.concatenate([mesh for _, mesh in meshes])
            if not isinstance(combined, trimesh.Trimesh):
                raise ValueError("STL writer requires triangle geometry")
            data = combined.export(file_type="stl")
        else:
            scene = trimesh.Scene()
            for identity, mesh in meshes:
                scene.add_geometry(mesh, node_name=identity, geom_name=identity)
            if format == "glb":
                rotation = trimesh.transformations.rotation_matrix(-math.pi / 2, [1, 0, 0])  # type: ignore[no-untyped-call]  # Trimesh transformation helpers lack stubs.
                scene.apply_transform(rotation)  # type: ignore[no-untyped-call]  # Scene transform methods lack annotations.
                scene.apply_scale(0.001)  # type: ignore[no-untyped-call]  # Scene transform methods lack annotations.
            data = scene.export(file_type=format)  # type: ignore[no-untyped-call]  # Scene.export lacks annotations.
        if not isinstance(data, bytes):
            raise ValueError("Mesh writer produced no binary output")
        Path(request["output_path"]).write_bytes(data)
        result.update(
            format=format,
            unit="m" if format == "glb" else "mm",
            up_axis="Y" if format == "glb" else "Z",
            warnings=[
                "Separate objects are exported without boolean fusion; STL has no embedded units."
            ]
            if format == "stl"
            else [],
        )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
