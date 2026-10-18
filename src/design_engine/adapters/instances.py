"""Library-backed rigid placements of native CAD and mesh part definitions."""

from pathlib import Path
from typing import Any

import trimesh

from design_engine.adapters.manifold import validate_mesh
from design_engine.adapters.opencascade import create_solid, stl_to_glb
from design_engine.project_contracts import RigidPlacement


def place(
    source: Path, representation: str, placement: RigidPlacement, directory: Path
) -> tuple[list[tuple[Path, str, str]], dict[str, Any]]:
    x, y, z, w = placement.quaternion_xyzw
    matrix = trimesh.transformations.quaternion_matrix([w, x, y, z])  # type: ignore[no-untyped-call]  # Upstream transformations lack annotations.
    matrix[:3, 3] = placement.translation_mm
    if representation == "opencascade_brep":
        step, stl, glb = (directory / f"placed{suffix}" for suffix in (".step", ".stl", ".glb"))
        measurements = create_solid(
            "cad_transform_matrix",
            {
                "source_step_path": str(source),
                "matrix": matrix[:3, :].tolist(),
            },
            step,
            stl,
        )
        _check_extent(measurements)
        stl_to_glb(stl, glb)
        return [
            (step, "model/step", "native_artifact_id"),
            (glb, "model/gltf-binary", "preview_artifact_id"),
        ], measurements
    if representation != "manifold_mesh":
        raise ValueError("Placed instances require CAD or mesh; explicitly convert fields first")
    mesh = trimesh.load_mesh(source, force="mesh")
    mesh.apply_transform(matrix)
    native, glb = directory / "placed.obj", directory / "placed.glb"
    raw = directory / "source.obj"
    mesh.export(raw)
    measurements = validate_mesh(raw, glb, native)
    _check_extent(measurements)
    return [
        (native, "model/obj", "mesh_artifact_id"),
        (glb, "model/gltf-binary", "preview_artifact_id"),
    ], measurements


def _check_extent(measurements: dict[str, Any]) -> None:
    if any(abs(value) > 10000 + 1e-6 for corner in measurements["bounds_mm"] for value in corner):
        raise ValueError("Placed part exceeds the qualified 10000 mm coordinate extent")
