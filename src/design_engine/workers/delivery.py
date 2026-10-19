"""Library-backed manufacturing policy evaluation and engineering mesh writers."""

import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
import trimesh

from design_engine.delivery_contracts import MAX_MANUFACTURING_RAY_TESTS

# Absorb floating-point noise in library-derived normals at the profile boundary.
ANGLE_TOLERANCE_DEG = 1e-6
MACHINING_NORMAL_TOLERANCE = 1e-8


def sampled_faces(mesh: trimesh.Trimesh, limit: int) -> np.ndarray:
    if len(mesh.faces) <= limit:
        return np.arange(len(mesh.faces))
    return np.linspace(0, len(mesh.faces) - 1, limit, dtype=np.int64)


def minimum_wall_finding(mesh: trimesh.Trimesh, profile: dict[str, Any]) -> dict[str, Any]:
    if not mesh.is_watertight:
        return {
            "status": "not_evaluated",
            "reason": "Minimum wall requires a watertight solid mesh",
        }
    indices = sampled_faces(mesh, profile["sampling_limit"])
    # Trimesh does not provide a typed signature for this proximity helper.
    thickness = trimesh.proximity.thickness(  # type: ignore[no-untyped-call]
        mesh,
        mesh.triangles_center[indices],
        normals=mesh.face_normals[indices],
        method="ray",
    )
    if not np.isfinite(thickness).all() or np.any(thickness <= 0):
        return {
            "status": "not_evaluated",
            "reason": "Trimesh did not return finite positive thickness at every sample",
        }
    minimum = float(thickness.min())
    minimum_index = int(np.argmin(thickness))
    thin_indices = indices[thickness < profile["minimum_wall"]]
    complete = len(indices) == len(mesh.faces)
    limit = profile["minimum_wall"]
    return {
        "status": "fail" if minimum < limit else "pass" if complete else "not_evaluated",
        "minimum_sampled_wall_mm": minimum,
        "minimum_sampled_face_index": int(indices[minimum_index]),
        "minimum_sampled_point_mm": mesh.triangles_center[indices[minimum_index]].tolist(),
        "undersize_sample_count": len(thin_indices),
        "undersize_face_indices": thin_indices[:1000].tolist(),
        "indices_truncated": len(thin_indices) > 1000,
        "required_minimum_mm": limit,
        "sampled_face_count": len(indices),
        "total_face_count": len(mesh.faces),
        "sample_coverage": len(indices) / len(mesh.faces),
        "sampling": "all triangle centroids" if complete else "uniform triangle-index samples",
        "method": "Trimesh 5.1.1 inward normal-ray thickness",
        "limitations": "Discrete face-centroid samples; not a continuous analytic minimum or a bound below the source tessellation resolution",
    }


def tool_access_finding(mesh: trimesh.Trimesh, profile: dict[str, Any]) -> dict[str, Any]:
    if not mesh.is_watertight:
        return {
            "status": "not_evaluated",
            "reason": "CNC access requires a watertight solid mesh",
        }
    indices = sampled_faces(mesh, profile["sampling_limit"])
    points = mesh.triangles_center[indices]
    normals = mesh.face_normals[indices]
    accessible = np.zeros(len(indices), dtype=bool)
    radius = profile["tool_diameter_mm"] / 2
    access_length = profile["tool_access_length_mm"]
    clearance = min(
        max(radius * 1e-6, min(profile["contact_tolerance"], radius * 1e-3)),
        access_length * 1e-3,
    )
    angles = np.arange(profile["tool_circumferential_samples"]) * (
        2 * np.pi / profile["tool_circumferential_samples"]
    )

    for axis_tuple in profile["tool_axes"]:
        axis = np.asarray(axis_tuple, dtype=float)
        candidates = np.flatnonzero(normals @ axis >= -MACHINING_NORMAL_TOLERANCE)
        if len(candidates) == 0:
            continue
        reference = np.array([1.0, 0.0, 0.0])
        if abs(float(axis @ reference)) > 0.9:
            reference = np.array([0.0, 1.0, 0.0])
        basis_u = np.cross(axis, reference)
        basis_u /= np.linalg.norm(basis_u)
        basis_v = np.cross(axis, basis_u)
        ring = np.cos(angles)[:, None] * basis_u + np.sin(angles)[:, None] * basis_v
        cutter_samples = np.concatenate((np.zeros((1, 3)), ring * (radius * 0.5), ring * radius))
        # Include flank contact, not just a tool tip centered on the surface.
        # Centering a disk on a vertical wall puts half the cutter inside the
        # finished part and incorrectly rejects ordinary profile milling.
        radial_normals = normals[candidates] - (normals[candidates] @ axis)[:, None] * axis
        lengths = np.linalg.norm(radial_normals, axis=1)
        radial_offsets = np.divide(
            radial_normals * radius,
            lengths[:, None],
            out=np.zeros_like(radial_normals),
            where=lengths[:, None] > MACHINING_NORMAL_TOLERANCE,
        )
        placements = np.stack((np.zeros_like(radial_offsets), radial_offsets), axis=1)
        origins = (
            points[candidates, None, None, :]
            + normals[candidates, None, None, :] * clearance
            + placements[:, :, None, :]
            + cutter_samples[None, None, :, :]
        ).reshape(-1, 3)
        directions = np.broadcast_to(axis, origins.shape)
        inside = mesh.contains(origins)
        hit_locations, hit_rays, _ = mesh.ray.intersects_location(
            origins,
            directions,
            multiple_hits=False,
        )
        blocked_rays = np.zeros(len(origins), dtype=bool)
        if len(hit_rays):
            hit_distances = np.einsum(
                "ij,ij->i",
                hit_locations - origins[hit_rays],
                directions[hit_rays],
            )
            blocked_rays[hit_rays[hit_distances <= access_length - clearance]] = True
        collisions = (inside | blocked_rays).reshape(len(candidates), 2, -1)
        clear = (~collisions.any(axis=2)).any(axis=1)
        accessible[candidates[clear]] = True

    blocked = np.flatnonzero(~accessible)
    complete = len(indices) == len(mesh.faces)
    radial_sampling = (
        f"centerline and two {profile['tool_circumferential_samples']}-point cutter radii"
    )
    return {
        "status": "fail" if len(blocked) else "pass" if complete else "not_evaluated",
        "tool_diameter_mm": profile["tool_diameter_mm"],
        "tool_access_length_mm": access_length,
        "tool_axes": profile["tool_axes"],
        "accessible_sample_count": int(accessible.sum()),
        "inaccessible_sample_count": len(blocked),
        "inaccessible_face_indices": indices[blocked[:1000]].tolist(),
        "indices_truncated": len(blocked) > 1000,
        "sampled_face_count": len(indices),
        "total_face_count": len(mesh.faces),
        "sample_coverage": len(indices) / len(mesh.faces),
        "sampling": f"all triangle centroids with {radial_sampling}"
        if complete
        else f"uniform triangle-index samples with {radial_sampling}",
        "method": "Trimesh 5.1.1 containment and finite rays; cylindrical end/flank-contact placements",
        "limitations": "Discrete face, radial and axial sampling for declared tool axes; not a toolpath, holder, fixture, machine-kinematic, cutting-force or continuous collision simulation",
    }


def manufacturing(mesh: trimesh.Trimesh, profile: dict[str, Any]) -> dict[str, Any]:
    frame = profile["pose"]
    transform = trimesh.transformations.rotation_matrix(  # type: ignore[no-untyped-call]  # Native transform helper lacks stubs.
        math.radians(frame["angle_deg"]), frame["axis"]
    )
    transform[:3, 3] = frame["origin"]
    mesh = mesh.copy()
    mesh.apply_transform(transform)
    tolerance = profile["contact_tolerance"]
    process = profile["process"]
    in_envelope = bool(
        np.all(mesh.bounds[0] >= -tolerance)
        and np.all(mesh.bounds[1] <= np.array(profile["build_volume"]) + tolerance)
    )
    findings: dict[str, Any] = {
        "closure": {
            "status": "pass" if mesh.is_watertight and mesh.is_winding_consistent else "fail",
            "method": "trimesh topology queries",
        },
        "build_envelope": {
            "status": "pass" if in_envelope else "fail",
            "bounds_mm": mesh.bounds.tolist(),
        },
    }
    if process in {"fdm", "sla", "sls", "metal_powder_bed"}:
        if profile["maximum_overhang_deg"] is None:
            findings["unsupported_overhang"] = {
                "status": "not_evaluated",
                "reason": "This additive profile does not declare an overhang limit",
            }
        else:
            overhang = np.degrees(np.arcsin(np.clip(-mesh.face_normals[:, 2], 0, 1)))
            heights = mesh.vertices[mesh.faces, 2]
            on_bed = np.max(np.abs(heights), axis=1) <= tolerance
            affected = np.flatnonzero(
                (overhang > profile["maximum_overhang_deg"] + ANGLE_TOLERANCE_DEG) & ~on_bed
            )
            findings["unsupported_overhang"] = {
                "status": "fail" if len(affected) else "pass",
                "affected_triangle_count": len(affected),
                "affected_triangle_indices": affected[:1000].tolist(),
                "indices_truncated": len(affected) > 1000,
                "area_mm2": float(mesh.area_faces[affected].sum()),
                "coverage": "all triangles; bed contacts excluded; no supports assumed",
            }
    if profile["minimum_wall"] is not None:
        findings["minimum_wall"] = minimum_wall_finding(mesh, profile)
    if profile["require_tool_access"]:
        findings["tool_access"] = tool_access_finding(mesh, profile)
    statuses = [finding["status"] for finding in findings.values()]
    return {
        "status": "fail"
        if "fail" in statuses
        else "not_evaluated"
        if "not_evaluated" in statuses
        else "pass",
        "findings": findings,
        "scope": "Declared process rules only; sampled geometry does not certify complete process capability",
    }


def main() -> None:
    request = json.load(sys.stdin)
    arguments = request["arguments"]
    meshes = []
    triangles = 0
    orientation_normalization = []
    tessellation_cleanup = []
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
        if source.get("representation") == "opencascade_brep":
            # STL float coordinates can collapse native pole triangles to zero
            # area. Drop only those degeneracies, never fill or bridge holes.
            count = len(mesh.faces)
            mesh.update_faces(mesh.nondegenerate_faces(height=0))
            mesh.remove_unreferenced_vertices()
            tessellation_cleanup.append(
                {
                    "object_id": source["object_id"],
                    "removed_degenerate_triangles": count - len(mesh.faces),
                }
            )
        triangles += len(mesh.faces)
        if triangles > 2_000_000:
            raise ValueError("Delivery exceeds the two million triangle scene budget")
        meshes.append((source["object_id"], mesh))
    result: dict[str, Any] = {
        "backend": "trimesh",
        "trimesh_version": trimesh.__version__,
        "triangle_count": triangles,
        "tessellation_cleanup": tessellation_cleanup,
        "orientation_normalization": {
            "method": "trimesh.fix_normals(multibody=True) on derived OpenVDB surfaces",
            "object_ids": orientation_normalization,
        },
    }
    if request["name"] == "manufacturing.check":
        profile = arguments["profile"]
        if profile["process"] == "cnc_milling":
            ray_budget = sum(
                min(len(mesh.faces), profile["sampling_limit"])
                * len(profile["tool_axes"])
                * 2
                * (2 * profile["tool_circumferential_samples"] + 1)
                for _, mesh in meshes
            )
            if ray_budget > MAX_MANUFACTURING_RAY_TESTS:
                raise ValueError(
                    f"CNC scene exceeds the {MAX_MANUFACTURING_RAY_TESTS}-ray evaluation budget; reduce sampling or selected objects"
                )
        results = [
            {"object_id": identity, **manufacturing(mesh, profile)} for identity, mesh in meshes
        ]
        statuses = [item["status"] for item in results]
        result.update(
            objects=results,
            status="fail"
            if "fail" in statuses
            else "not_evaluated"
            if "not_evaluated" in statuses
            else "pass",
            profile=profile,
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
