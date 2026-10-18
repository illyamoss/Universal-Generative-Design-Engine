"""Independent interchange, physical lattice and distance-field acceptance fixtures."""

import base64
import json
import os
import subprocess
from pathlib import Path

import numpy as np
import pytest
import trimesh
from test_cad_import import native_python  # noqa: F401
from test_mesh_fields import execute, qualified_openvdb, start  # noqa: F401

from design_engine.application import EngineError


@pytest.mark.parametrize("format", ["stl", "obj", "ply", "glb"])
def test_managed_mesh_import_preserves_units_source_and_history(
    tmp_path: Path, format: str
) -> None:
    engine, workspace, revision = start(tmp_path)
    mesh = trimesh.creation.box(extents=[0.02, 0.01, 0.005])
    exported = mesh.export(file_type=format)
    data = exported.encode() if isinstance(exported, str) else exported
    result = execute(
        engine,
        workspace,
        revision,
        "import",
        {
            "id": "import",
            "name": "geometry.mesh_import",
            "version": 1,
            "arguments": {
                "format": format,
                "data_base64": base64.b64encode(data).decode(),
                "source_unit": "m",
                "source_up_axis": "Y",
            },
        },
    )
    output = result["outputs"]["import"]
    assert output["measurements"]["volume_mm3"] == pytest.approx(1000, rel=1e-5)
    document = engine.revision(workspace, result["result_revision"])["document"]
    obj = document["objects"][0]
    assert engine.artifact(workspace, obj["source_artifact_id"]).read_bytes() == data
    assert "data_base64" not in document["operations"][0]["arguments"]
    assert output["measurements"]["bounds_mm"][1] == pytest.approx([10, 2.5, 5], abs=1e-5)
    assert engine.revision(workspace, revision)["document"]["objects"] == []


def test_open_mesh_and_invalid_upload_never_publish(tmp_path: Path) -> None:
    engine, workspace, revision = start(tmp_path)
    data = b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"
    for payload in ["invalid?", base64.b64encode(data).decode()]:
        with pytest.raises(EngineError):
            execute(
                engine,
                workspace,
                revision,
                payload,
                {
                    "id": "bad",
                    "name": "geometry.mesh_import",
                    "version": 1,
                    "arguments": {"format": "obj", "data_base64": payload, "source_unit": "mm"},
                },
            )
        assert engine.workspace(workspace)["main_revision"] == revision
        assert list((tmp_path / "artifacts").iterdir()) == []


@pytest.mark.usefixtures("qualified_openvdb")
def test_cad_mesh_field_conversion_keeps_source(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    if not (repository / ".data/native-workers/opencascade/bin/python").exists():
        if os.environ.get("UGDE_REQUIRE_OCC") == "1":
            pytest.fail("Required CAD conversion worker is missing")
        pytest.skip("OpenCASCADE worker not installed")
    engine, workspace, revision = start(tmp_path)
    cad = execute(
        engine,
        workspace,
        revision,
        "cad",
        {
            "id": "cad",
            "name": "geometry.cad_box",
            "version": 1,
            "arguments": {"size": {"value": [10, 8, 6], "unit": "mm"}},
        },
    )
    converted = execute(
        engine,
        workspace,
        cad["result_revision"],
        "mesh",
        {
            "id": "mesh",
            "name": "geometry.cad_to_mesh",
            "version": 1,
            "arguments": {
                "object_id": cad["outputs"]["cad"]["object_id"],
                "linear_deflection": 0.05,
                "unit": "mm",
            },
        },
    )
    assert converted["outputs"]["mesh"]["measurements"]["volume_mm3"] == pytest.approx(480)
    field = execute(
        engine,
        workspace,
        converted["result_revision"],
        "field",
        {
            "id": "field",
            "name": "geometry.field_from_mesh",
            "version": 1,
            "arguments": {
                "object_id": converted["outputs"]["mesh"]["object_id"],
                "voxel_size": 0.5,
                "unit": "mm",
            },
        },
    )
    assert len(engine.revision(workspace, field["result_revision"])["document"]["objects"]) == 3


@pytest.mark.usefixtures("native_python", "qualified_openvdb")
@pytest.mark.parametrize("source_representation", ["manifold_mesh", "openvdb_level_set"])
def test_mesh_to_cad_reconstructs_and_measures_manifold_step(
    tmp_path: Path, source_representation: str
) -> None:
    engine, workspace, revision = start(tmp_path)
    made = execute(
        engine,
        workspace,
        revision,
        "box",
        {
            "id": "box",
            "name": "geometry.box",
            "version": 1,
            "arguments": {"size": {"value": [10, 8, 6], "unit": "mm"}},
        },
    )
    source_id = made["outputs"]["box"]["object_id"]
    source_revision = made["result_revision"]
    if source_representation == "openvdb_level_set":
        field = execute(
            engine,
            workspace,
            source_revision,
            "field",
            {
                "id": "field",
                "name": "geometry.field_from_mesh",
                "version": 1,
                "arguments": {"object_id": source_id, "voxel_size": 0.25, "unit": "mm"},
            },
        )
        source_id = field["outputs"]["field"]["object_id"]
        source_revision = field["result_revision"]

    reconstructed = execute(
        engine,
        workspace,
        source_revision,
        "step",
        {
            "id": "step",
            "name": "geometry.mesh_to_cad",
            "version": 1,
            "arguments": {"object_id": source_id, "unit": "mm"},
        },
    )
    output = reconstructed["outputs"]["step"]
    report = output["measurements"]["mesh_reconstruction"]
    assert report["status"] == "pass"
    assert report["source_representation"] == source_representation
    assert report["relative_volume_error"] <= report["maximum_relative_volume_error"]
    assert report["maximum_bounds_error_mm"] <= report["bounds_error_limit_mm"]
    assert (
        report["editable_faces"]
        == "triangulated; no analytic surface fitting or parametric history"
    )
    document = engine.revision(workspace, reconstructed["result_revision"])["document"]
    assert len(document["objects"]) == (3 if source_representation == "openvdb_level_set" else 2)
    cad = next(item for item in document["objects"] if item["id"] == output["object_id"])
    assert cad["representation"] == "opencascade_brep"
    assert "native_artifact_id" in cad


@pytest.mark.usefixtures("qualified_openvdb")
@pytest.mark.parametrize("family", ["gyroid", "schwarz_p", "schwarz_d"])
def test_calibrated_lattice_reports_and_enforces_local_density_gradient(
    tmp_path: Path, family: str
) -> None:
    engine, workspace, revision = start(tmp_path)
    result = execute(
        engine,
        workspace,
        revision,
        "graded-lattice",
        {
            "id": "graded-lattice",
            "name": "geometry.field_lattice_calibrated",
            "version": 1,
            "arguments": {
                "family": family,
                "size": [18, 6, 6],
                "cell_size": 6,
                "voxel_size": 0.25,
                "relative_density": 0.7,
                "relative_density_gradient": [0.05, 0, 0],
                "density_tolerance": 0.05,
                "unit": "mm",
            },
        },
    )
    evidence = result["outputs"]["graded-lattice"]["measurements"]
    profile = evidence["local_density_profile"]
    assert evidence["density_calibration"] == "openvdb_distance_quantile_with_final_field_feedback"
    assert 1 <= evidence["density_calibration_iterations"] <= 4
    assert len(profile) == 3
    assert [item["target_relative_density"] for item in profile] == sorted(
        item["target_relative_density"] for item in profile
    )
    assert [item["sampled_relative_density"] for item in profile] == sorted(
        item["sampled_relative_density"] for item in profile
    )
    assert all(
        abs(item["sampled_relative_density"] - item["target_relative_density"]) <= 0.05
        for item in profile
    )
    assert all(0.1 <= item["calibration_quantile"] <= 0.8 for item in profile)


@pytest.mark.usefixtures("qualified_openvdb")
def test_calibrated_lattice_accepts_combined_axis_gradients(tmp_path: Path) -> None:
    engine, workspace, revision = start(tmp_path)
    result = execute(
        engine,
        workspace,
        revision,
        "graded-lattice",
        {
            "id": "graded-lattice",
            "name": "geometry.field_lattice_calibrated",
            "version": 1,
            "arguments": {
                "family": "gyroid",
                "size": [18, 18, 6],
                "cell_size": 6,
                "voxel_size": 0.3,
                "relative_density": 0.7,
                "relative_density_gradient": [0.03, 0.03, 0],
                "density_tolerance": 0.05,
                "unit": "mm",
            },
        },
    )
    profile = result["outputs"]["graded-lattice"]["measurements"]["local_density_profile"]
    assert len(profile) == 3
    assert all(
        abs(item["sampled_relative_density"] - item["target_relative_density"]) <= 0.05
        for item in profile
    )


@pytest.mark.usefixtures("qualified_openvdb")
def test_distance_rebuild_and_offset_against_analytic_sphere(tmp_path: Path) -> None:
    engine, workspace, revision = start(tmp_path)
    sphere = execute(
        engine,
        workspace,
        revision,
        "sphere",
        {
            "id": "sphere",
            "name": "geometry.field_sphere",
            "version": 1,
            "arguments": {"radius": 5, "center": [5, 0, 0], "voxel_size": 0.5, "unit": "mm"},
        },
    )
    bounds = sphere["outputs"]["sphere"]["measurements"]["bounds_mm"]
    assert bounds[0] == pytest.approx([0, -5, -5], abs=0.1)
    rebuilt = execute(
        engine,
        workspace,
        sphere["result_revision"],
        "rebuild",
        {
            "id": "rebuild",
            "name": "geometry.field_reinitialize",
            "version": 1,
            "arguments": {
                "object_id": sphere["outputs"]["sphere"]["object_id"],
                "voxel_size": 0.5,
                "half_width_voxels": 6,
                "unit": "mm",
            },
        },
    )
    evidence = rebuilt["outputs"]["rebuild"]["measurements"]
    assert evidence["distance_state"] == "reinitialized"
    assert evidence["distance_qualification"]["gradient_rms_residual"] < 0.03
    offset = execute(
        engine,
        workspace,
        rebuilt["result_revision"],
        "offset",
        {
            "id": "offset",
            "name": "geometry.field_offset",
            "version": 1,
            "arguments": {
                "object_id": rebuilt["outputs"]["rebuild"]["object_id"],
                "distance": 1,
                "unit": "mm",
            },
        },
    )
    result = offset["outputs"]["offset"]["measurements"]
    assert result["bounds_mm"][0] == pytest.approx([-1, -6, -6], abs=0.15)
    assert result["bounds_mm"][1] == pytest.approx([11, 6, 6], abs=0.15)


@pytest.mark.usefixtures("qualified_openvdb")
@pytest.mark.parametrize("family", ["gyroid", "schwarz_p", "schwarz_d"])
@pytest.mark.parametrize("control", [{"wall_thickness": 1}, {"relative_density": 0.6}])
def test_physical_lattice_calibration(tmp_path: Path, family: str, control: dict) -> None:
    engine, workspace, revision = start(tmp_path)
    result = execute(
        engine,
        workspace,
        revision,
        "lattice",
        {
            "id": "lattice",
            "name": "geometry.field_lattice_calibrated",
            "version": 1,
            "arguments": {
                "family": family,
                "size": [6, 6, 6],
                "cell_size": 6,
                "voxel_size": 0.25,
                "unit": "mm",
                **control,
            },
        },
    )
    output = result["outputs"]["lattice"]
    measured = output["measurements"]
    assert 0 < measured["measured_relative_density"] < 1
    if "relative_density" in control:
        assert measured["measured_relative_density"] == pytest.approx(0.6, abs=0.05)
    else:
        assert measured["wall_thickness_mm"] == 1
    if "wall_thickness" in control:
        field = engine.artifact(workspace, output["field_artifact_id"])
        python = Path(
            os.environ.get(
                "UGDE_OPENVDB_PYTHON",
                str(
                    Path(__file__).resolve().parents[1] / ".data/native-workers/openvdb/bin/python"
                ),
            )
        )
        if family == "gyroid":
            coordinates = [(12, 6, z) for z in range(9)]
            step = 0.25
        else:
            center = 6 if family == "schwarz_p" else 12
            coordinates = [(i, i, i) for i in range(center - 4, center + 5)]
            step = 0.25 * 3**0.5
        code = "import openvdb,json,sys;g=openvdb.read(sys.argv[1],'distance');a=g.getConstAccessor();print(json.dumps([a.getValue(tuple(c)) for c in json.loads(sys.argv[2])]))"
        sampled = json.loads(
            subprocess.check_output(
                [str(python), "-c", code, str(field), json.dumps(coordinates)], text=True
            )
        )
        # Known analytic mid-surface normals define independent physical wall sections.
        crossings = []
        for index, (a, b) in enumerate(zip(sampled, sampled[1:], strict=False)):
            if a * b < 0:
                crossings.append(
                    (index + float(np.interp(0, sorted([a, b]), [0, 1] if a < b else [1, 0])))
                    * step
                )
        assert len(crossings) >= 2
        assert crossings[1] - crossings[0] == pytest.approx(1, abs=0.3)


@pytest.mark.usefixtures("qualified_openvdb")
def test_reinitialization_crash_cleanup_and_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, workspace, revision = start(tmp_path / "engine")
    sphere = execute(
        engine,
        workspace,
        revision,
        "sphere",
        {
            "id": "sphere",
            "name": "geometry.field_sphere",
            "version": 1,
            "arguments": {"radius": 5, "voxel_size": 0.5, "unit": "mm"},
        },
    )
    revision = sphere["result_revision"]
    original = {p.name: p.read_bytes() for p in (engine.root / "artifacts").iterdir()}
    operation = {
        "id": "rebuild",
        "name": "geometry.field_reinitialize",
        "version": 1,
        "arguments": {
            "object_id": sphere["outputs"]["sphere"]["object_id"],
            "voxel_size": 0.5,
            "half_width_voxels": 6,
            "unit": "mm",
        },
    }
    failed = tmp_path / "failed-worker"
    failed.write_text("#!/bin/sh\nexit 7\n")
    failed.chmod(0o755)
    with monkeypatch.context() as patch:
        patch.setenv("UGDE_OPENVDB_PYTHON", str(failed))
        with pytest.raises(EngineError):
            execute(engine, workspace, revision, "retry", operation)
    assert engine.workspace(workspace)["main_revision"] == revision
    assert {p.name: p.read_bytes() for p in (engine.root / "artifacts").iterdir()} == original
    succeeded = execute(engine, workspace, revision, "retry", operation)
    assert succeeded["status"] == "succeeded"


def test_glb_scene_transforms_survive_solid_import(tmp_path: Path) -> None:
    engine, workspace, revision = start(tmp_path)
    scene = trimesh.Scene()
    for x in (0, 0.02):
        transform = np.eye(4)
        transform[0, 3] = x
        scene.add_geometry(trimesh.creation.box(extents=[0.01, 0.01, 0.01]), transform=transform)
    data = scene.export(file_type="glb")
    result = execute(
        engine,
        workspace,
        revision,
        "scene",
        {
            "id": "scene",
            "name": "geometry.mesh_import",
            "version": 1,
            "arguments": {
                "format": "glb",
                "data_base64": base64.b64encode(data).decode(),
                "source_unit": "m",
                "source_up_axis": "Y",
            },
        },
    )
    measured = result["outputs"]["scene"]["measurements"]
    assert measured["volume_mm3"] == pytest.approx(2000, rel=1e-6)
    assert measured["bounds_mm"][0] == pytest.approx([-5, -5, -5], abs=1e-5)
    assert measured["bounds_mm"][1] == pytest.approx([25, 5, 5], abs=1e-5)


@pytest.mark.usefixtures("qualified_openvdb")
def test_reinitialization_preserves_cavity_and_gates_distance_operations(tmp_path: Path) -> None:
    engine, workspace, revision = start(tmp_path)
    objects = []
    for index, radius in enumerate((5, 2)):
        created = execute(
            engine,
            workspace,
            revision,
            str(index),
            {
                "id": str(index),
                "name": "geometry.field_sphere",
                "version": 1,
                "arguments": {"radius": radius, "voxel_size": 0.5, "unit": "mm"},
            },
        )
        revision = created["result_revision"]
        objects.append(created["outputs"][str(index)]["object_id"])
    shell = execute(
        engine,
        workspace,
        revision,
        "shell",
        {
            "id": "shell",
            "name": "geometry.field_boolean",
            "version": 1,
            "arguments": {
                "target_id": objects[0],
                "tool_id": objects[1],
                "mode": "difference",
                "unit": "mm",
            },
        },
    )
    revision = shell["result_revision"]
    with pytest.raises(EngineError, match="require a reinitialized field"):
        execute(
            engine,
            workspace,
            revision,
            "unqualified",
            {
                "id": "unqualified",
                "name": "geometry.field_offset",
                "version": 1,
                "arguments": {"object_id": objects[0], "distance": 0.1, "unit": "mm"},
            },
        )
    assert engine.workspace(workspace)["main_revision"] == revision
    rebuilt = execute(
        engine,
        workspace,
        revision,
        "rebuild",
        {
            "id": "rebuild",
            "name": "geometry.field_reinitialize",
            "version": 1,
            "arguments": {
                "object_id": objects[0],
                "voxel_size": 0.5,
                "half_width_voxels": 5,
                "unit": "mm",
            },
        },
    )
    field = engine.artifact(workspace, rebuilt["outputs"]["rebuild"]["field_artifact_id"])
    python = os.environ.get(
        "UGDE_OPENVDB_PYTHON",
        str(Path(__file__).resolve().parents[1] / ".data/native-workers/openvdb/bin/python"),
    )
    code = "import openvdb,json,sys;g=openvdb.read(sys.argv[1],'distance');a=g.getConstAccessor();print(json.dumps([a.getValue(p) for p in [(0,0,0),(6,0,0),(14,0,0)]]))"
    center, wall, outside = json.loads(
        subprocess.check_output([python, "-c", code, str(field)], text=True)
    )
    assert center == pytest.approx(2, abs=0.2)
    assert wall == pytest.approx(-1, abs=0.2)
    assert outside == pytest.approx(2, abs=0.2)
