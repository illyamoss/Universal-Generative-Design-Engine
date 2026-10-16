"""One native operation per subprocess; JSON enters and leaves on standard streams."""

import json
import sys
from pathlib import Path
from typing import Any

import manifold3d  # type: ignore[import-not-found]  # Native extension has no typing stubs.
import trimesh


def create_box(size_mm: tuple[float, float, float], output: Path) -> dict[str, Any]:
    solid = manifold3d.Manifold.cube(size_mm)
    if solid.is_empty() or solid.num_tri() == 0:
        raise ValueError("The native backend produced an empty box")
    mesh = solid.to_mesh()
    # glTF uses meters; the authoritative dimensions and measurements remain in mm.
    vertices = mesh.vert_properties[:, :3] / 1000.0
    preview = trimesh.Trimesh(vertices=vertices, faces=mesh.tri_verts, process=False)
    exported = preview.export(file_type="glb")
    if not isinstance(exported, bytes):
        raise ValueError("GLB writer did not return binary data")
    output.write_bytes(exported)
    return {
        "volume_mm3": solid.volume(),
        "bounds_mm": [[0.0, 0.0, 0.0], list(size_mm)],
        "triangle_count": solid.num_tri(),
        "backend": "manifold3d",
        "backend_version": "3.5.4",
    }


def main() -> None:
    request = json.load(sys.stdin)
    result = create_box(tuple(request["size_mm"]), Path(request["output_path"]))
    print(json.dumps(result))


if __name__ == "__main__":
    main()
