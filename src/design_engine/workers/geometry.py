"""One native operation per subprocess; JSON enters and leaves on standard streams."""

import json
import sys
from pathlib import Path
from typing import Any

import manifold3d  # type: ignore[import-not-found]  # Native extension has no typing stubs.
import trimesh


def create_primitive(primitive: str, parameters: dict[str, Any], output: Path) -> dict[str, Any]:
    if primitive == "box":
        solid = manifold3d.Manifold.cube(parameters["size_mm"])
    elif primitive == "sphere":
        solid = manifold3d.Manifold.sphere(parameters["radius_mm"], circular_segments=64)
    elif primitive == "cylinder":
        solid = manifold3d.Manifold.cylinder(
            parameters["height_mm"], parameters["radius_mm"], circular_segments=64
        )
    else:
        raise ValueError(f"Unsupported Manifold primitive: {primitive}")
    if solid.is_empty() or solid.num_tri() == 0:
        raise ValueError("The native backend produced empty geometry")
    mesh = solid.to_mesh()
    # glTF uses meters; the authoritative dimensions and measurements remain in mm.
    vertices = mesh.vert_properties[:, :3] / 1000.0
    preview = trimesh.Trimesh(vertices=vertices, faces=mesh.tri_verts, process=False)
    exported = preview.export(file_type="glb")
    if not isinstance(exported, bytes):
        raise ValueError("GLB writer did not return binary data")
    output.write_bytes(exported)
    bounds = solid.bounding_box()
    return {
        "volume_mm3": solid.volume(),
        "bounds_mm": [[bounds[0], bounds[1], bounds[2]], [bounds[3], bounds[4], bounds[5]]],
        "triangle_count": solid.num_tri(),
        "backend": "manifold3d",
        "backend_version": "3.5.4",
    }


def main() -> None:
    request = json.load(sys.stdin)
    result = create_primitive(
        request["primitive"], request["parameters"], Path(request["output_path"])
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
