"""Subprocess adapter for the isolated OpenVDB Python worker."""

import json
import os
import signal
import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import trimesh


class BackendFailure(Exception):
    """OpenVDB rejected a request or failed to produce a valid artifact."""


def run(
    operation: str,
    parameters: dict[str, Any],
    *,
    vdb_path: Path,
    mesh_path: Path,
    target_vdb_path: Path | None = None,
    tool_vdb_path: Path | None = None,
    source_vdb_path: Path | None = None,
    mesh_arrays_path: Path | None = None,
    clip_mesh_arrays_path: Path | None = None,
) -> dict[str, Any]:
    repository = Path(__file__).resolve().parents[3]
    worker = repository / "worker-envs" / "openvdb" / "worker.py"
    default_python = repository / ".data" / "native-workers" / "openvdb" / "bin" / "python"
    request: dict[str, Any] = {
        "operation": operation,
        "parameters": parameters,
        "vdb_path": str(vdb_path),
        "mesh_path": str(mesh_path),
    }
    for name, path in (
        ("target_vdb_path", target_vdb_path),
        ("tool_vdb_path", tool_vdb_path),
        ("source_vdb_path", source_vdb_path),
        ("mesh_arrays_path", mesh_arrays_path),
        ("clip_mesh_arrays_path", clip_mesh_arrays_path),
    ):
        if path is not None:
            request[name] = str(path)
    environment = dict(os.environ)
    python = environment.get("UGDE_OPENVDB_PYTHON", str(default_python))
    try:
        with subprocess.Popen(
            [python, str(worker)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=environment,
            start_new_session=True,
        ) as process:
            try:
                stdout, stderr = process.communicate(json.dumps(request), timeout=90)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate()
                raise
            completed = subprocess.CompletedProcess(
                process.args, process.returncode, stdout, stderr
            )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BackendFailure(f"OpenVDB worker could not complete: {exc}") from exc
    if completed.returncode != 0:
        message = completed.stderr[-1000:].strip() or "OpenVDB worker failed"
        raise BackendFailure(message)
    try:
        result: dict[str, Any] = json.loads(completed.stdout)
    except (ValueError, TypeError) as exc:
        raise BackendFailure("OpenVDB worker returned invalid metadata") from exc
    expected = mesh_path if operation == "field_to_mesh" else vdb_path
    if not expected.is_file() or expected.stat().st_size == 0:
        raise BackendFailure("OpenVDB worker returned without its required artifact")
    return result


def mesh_arrays(path: Path, output: Path, voxel_size_mm: float = 1) -> trimesh.Trimesh:
    loaded = trimesh.load(path, force="mesh", process=False)
    if not isinstance(loaded, trimesh.Trimesh) or len(loaded.faces) == 0:
        raise BackendFailure("Managed mesh artifact contains no triangles")
    if not loaded.is_watertight:
        raise BackendFailure("Mesh-to-field conversion requires a watertight mesh")
    if not np.isfinite(loaded.vertices).all():
        raise BackendFailure("Managed mesh contains non-finite vertices")
    # Managed OBJ geometry is already expressed in millimeters; glTF previews alone use meters.
    vertices_mm = np.asarray(loaded.vertices, dtype=np.float32)
    if len(loaded.faces) > 2_000_000:
        raise BackendFailure("Mesh-to-field conversion exceeds two million triangles")
    voxel_count = np.prod(np.ceil(np.ptp(vertices_mm, axis=0) / voxel_size_mm) + 1)
    if voxel_count > 1_000_000:
        raise BackendFailure("Mesh-to-field conversion exceeds one million evaluation voxels")
    faces = np.asarray(loaded.faces, dtype=np.uint32)
    np.savez(output, vertices=vertices_mm, faces=faces)
    return loaded


def create_clip_box_arrays(size_mm: tuple[float, float, float], output: Path) -> None:
    import manifold3d  # type: ignore[import-not-found]  # Native extension has no typing stubs.

    solid = manifold3d.Manifold.cube(size_mm)
    if solid.status() != manifold3d.Error.NoError or solid.is_empty():
        raise BackendFailure("Manifold could not create the lattice clipping volume")
    mesh = solid.to_mesh()
    np.savez(output, vertices=mesh.vert_properties[:, :3], faces=mesh.tri_verts)


def mesh_to_preview(mesh_path: Path, preview_path: Path) -> dict[str, Any]:
    loaded = trimesh.load(mesh_path, force="mesh", process=False)
    if not isinstance(loaded, trimesh.Trimesh) or len(loaded.faces) == 0:
        raise BackendFailure("Surface extraction produced no triangle mesh")
    if not np.isfinite(loaded.vertices).all():
        raise BackendFailure("Surface extraction produced non-finite vertices")
    if loaded.is_watertight and loaded.volume < 0:
        loaded.invert()
    preview = trimesh.Trimesh(vertices=loaded.vertices / 1000.0, faces=loaded.faces, process=False)
    exported = preview.export(file_type="glb")
    if not isinstance(exported, bytes):
        raise BackendFailure("GLB writer did not return binary data")
    preview_path.write_bytes(exported)
    return {"volume_mm3": abs(float(loaded.volume)), "watertight": bool(loaded.is_watertight)}
