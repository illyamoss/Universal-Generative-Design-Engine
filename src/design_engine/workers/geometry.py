"""One native operation per subprocess; JSON enters and leaves on standard streams."""

import io
import json
import sys
from pathlib import Path
from typing import Any

import manifold3d  # type: ignore[import-not-found]  # Native extension has no typing stubs.
import numpy as np
import trimesh


def mesh_from_path(path: str) -> manifold3d.Manifold:
    source = trimesh.load(path, force="mesh", process=False)
    if not isinstance(source, trimesh.Trimesh) or not source.is_watertight:
        raise ValueError("Manifold Boolean operands must be watertight triangle meshes")
    if source.volume < 0:
        source.invert()
    if len(source.faces) == 0:
        raise ValueError("Manifold Boolean operands cannot be empty")
    properties = source.vertices.astype("float32", copy=True)
    faces = source.faces.astype("uint32", copy=True)
    solid = manifold3d.Manifold(manifold3d.Mesh(properties, faces))
    if solid.status() != manifold3d.Error.NoError or solid.is_empty():
        raise ValueError(f"Manifold rejected an operand: {solid.status()}")
    return solid


def write_mesh(solid: manifold3d.Manifold, obj_path: Path, preview_path: Path) -> dict[str, Any]:
    if solid.is_empty() or solid.status() != manifold3d.Error.NoError or solid.volume() <= 0:
        raise ValueError("Manifold operation returned empty or invalid geometry")
    mesh = solid.to_mesh()
    model = trimesh.Trimesh(
        vertices=mesh.vert_properties[:, :3], faces=mesh.tri_verts, process=False
    )
    exported_obj = model.export(file_type="obj")
    if not isinstance(exported_obj, str):
        raise ValueError("OBJ writer returned invalid data")
    obj_path.write_text(exported_obj, encoding="utf-8")
    preview = trimesh.Trimesh(
        vertices=mesh.vert_properties[:, :3] / 1000.0, faces=mesh.tri_verts, process=False
    )
    exported_preview = preview.export(file_type="glb")
    if not isinstance(exported_preview, bytes):
        raise ValueError("GLB writer did not return binary data")
    preview_path.write_bytes(exported_preview)
    bounds = solid.bounding_box()
    return {
        "volume_mm3": solid.volume(),
        "bounds_mm": [[bounds[0], bounds[1], bounds[2]], [bounds[3], bounds[4], bounds[5]]],
        "triangle_count": solid.num_tri(),
        "backend": "manifold3d",
        "backend_version": "3.5.4",
    }


def create_primitive(
    primitive: str, parameters: dict[str, Any], output: Path, mesh_output: Path
) -> dict[str, Any]:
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
    return write_mesh(solid, mesh_output, output)


def main() -> None:
    try:
        request = json.load(sys.stdin)
        preview_path = Path(request["output_path"])
        mesh_path = Path(request["mesh_path"])
        if request.get("operation") == "boolean":
            target = mesh_from_path(request["target_path"])
            tool = mesh_from_path(request["tool_path"])
            modes = {
                "union": manifold3d.OpType.Add,
                "difference": manifold3d.OpType.Subtract,
                "intersection": manifold3d.OpType.Intersect,
            }
            solid = manifold3d.Manifold.batch_boolean([target, tool], modes[request["mode"]])
            if solid.status() != manifold3d.Error.NoError:
                raise ValueError(f"Manifold Boolean failed: {solid.status()}")
            result = write_mesh(solid, mesh_path, preview_path)
        elif request.get("operation") == "import_mesh":
            source_path = Path(request["source_path"])
            if source_path.stat().st_size > 16 * 1024 * 1024:
                raise ValueError("Mesh upload exceeds sixteen MiB")
            imported = trimesh.load(
                io.BytesIO(source_path.read_bytes()),
                file_type=source_path.suffix[1:],
                force="mesh",
                process=True,
                skip_materials=True,
                resolver={},
            )
            if not isinstance(imported, trimesh.Trimesh) or len(imported.faces) > 2_000_000:
                raise ValueError("Mesh upload is invalid or exceeds two million triangles")
            if request.get("source_up_axis", "Z") == "Y":
                imported.apply_transform(
                    np.array([[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1]], dtype=float)
                )
            if request["source_unit"] == "m":
                imported.vertices *= 1000
            if (
                not np.isfinite(imported.vertices).all()
                or np.max(np.abs(imported.vertices)) > 10000
            ):
                raise ValueError("Imported mesh must have finite coordinates within 10000 mm")
            canonical = mesh_path.with_name("import-source.obj")
            canonical.write_text(str(imported.export(file_type="obj")), encoding="utf-8")
            solid = mesh_from_path(str(canonical))
            result = write_mesh(solid, mesh_path, preview_path)
        elif request.get("operation") == "validate_mesh":
            solid = mesh_from_path(request["source_path"])
            result = write_mesh(solid, mesh_path, preview_path)
        else:
            result = create_primitive(
                request["primitive"], request["parameters"], preview_path, mesh_path
            )
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from exc
    print(json.dumps(result))


if __name__ == "__main__":
    main()
