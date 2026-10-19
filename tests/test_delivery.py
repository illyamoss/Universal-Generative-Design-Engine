"""Real engineering writers, profile evidence and portable dependency packages."""

import hashlib
import json
import zipfile
from pathlib import Path

import pytest
import trimesh
from fastapi.testclient import TestClient
from mcp.types import LATEST_PROTOCOL_VERSION
from test_cad_import import native_python  # noqa: F401
from test_inspection import box
from test_mesh_fields import field_sphere, qualified_openvdb, start  # noqa: F401

from design_engine.adapters import delivery
from design_engine.api.server import build_app
from design_engine.application import EngineError
from design_engine.delivery_contracts import DeliveryRequest, ManufacturingProfile


def request(workspace, revision, identity, format=None, profile=None, key="delivery"):
    arguments = {"object_ids": [identity], "unit": "mm"}
    arguments.update({"format": format} if format else {"profile": profile})
    return DeliveryRequest.model_validate(
        {
            "workspace_id": workspace,
            "source_revision": revision,
            "idempotency_key": key,
            "operation": {
                "id": "delivery",
                "name": "artifact.export" if format else "manufacturing.check",
                "arguments": arguments,
            },
        }
    )


def profile(**overrides):
    return {
        "name": "fixture",
        "version": "1",
        "material": "PLA",
        "process": "fdm",
        "build_volume": [100, 100, 100],
        "unit": "mm",
        **overrides,
    }


@pytest.mark.parametrize("format", ["stl", "3mf", "glb", "hybrid"])
def test_real_exports_and_dependency_packages(tmp_path: Path, format: str):
    engine, workspace, revision = start(tmp_path)
    created = box(engine, workspace, revision, "part", [10, 20, 30], cad=False)
    identity = created["outputs"]["part"]["object_id"]
    revision = created["result_revision"]
    req = request(workspace, revision, identity, format)
    result = engine.deliver(req)
    assert engine.deliver(req) == result
    assert engine.workspace(workspace)["main_revision"] == revision
    output = result["outputs"]["delivery"]
    package = engine.artifact(workspace, output["package_artifact_id"])
    with zipfile.ZipFile(package) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["source_revision"] == revision
        assert manifest["object_ids"] == [identity]
        assert manifest["dependency_artifact_ids"]
        for item in manifest["files"]:
            data = archive.read(item["path"])
            assert hashlib.sha256(data).hexdigest() == item["sha256"]
        assert any(item["role"] == "selected_authority" for item in manifest["files"])
    assert engine.revision(workspace, revision)["document"]["objects"][0]["id"] == identity
    if format == "hybrid":
        assert (
            engine.artifact(workspace, output["artifact_id"]).read_bytes() == package.read_bytes()
        )
        return
    artifact = engine.artifact(workspace, output["artifact_id"])
    scene = trimesh.load(artifact, file_type=format, force="scene")
    expected_extent = [10, 20, 30] if format != "glb" else [0.01, 0.03, 0.02]
    assert scene.extents == pytest.approx(expected_extent, rel=1e-6)
    volume = scene.to_geometry().volume
    assert volume == pytest.approx(6000 if format != "glb" else 6e-6, rel=1e-6)
    if format == "3mf":
        with zipfile.ZipFile(artifact) as archive:
            model = next(name for name in archive.namelist() if name.endswith(".model"))
            assert b'unit="millimeter"' in archive.read(model)


@pytest.mark.parametrize(
    ("overrides", "status"),
    [
        ({}, "pass"),
        ({"build_volume": [5, 100, 100]}, "fail"),
        ({"minimum_wall": 1}, "pass"),
        (
            {
                "process": "cnc_milling",
                "tool_diameter_mm": 2,
                "tool_access_length_mm": 12,
                "tool_axes": [[0, 0, 1]],
            },
            "fail",
        ),
        ({"pose": {"origin": [0, 0, 5]}}, "fail"),
    ],
)
def test_profile_findings_and_unknown_coverage(tmp_path, overrides, status):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "part", [10, 20, 30], cad=False)
    identity = made["outputs"]["part"]["object_id"]
    req = request(workspace, made["result_revision"], identity, profile=profile(**overrides))
    result = engine.deliver(req)
    measurements = result["outputs"]["delivery"]["measurements"]
    assert measurements["status"] == status
    assert measurements["objects"][0]["findings"]["closure"]["status"] == "pass"
    assert engine.deliver(req) == result


def test_minimum_wall_screen_reports_a_known_box_thickness_and_sampling_coverage():
    from design_engine.workers.delivery import minimum_wall_finding

    profile_data = {
        "sampling_limit": 2048,
        "minimum_wall": 9,
    }
    solid = trimesh.creation.box(extents=[10, 20, 30])
    finding = minimum_wall_finding(solid, profile_data)
    assert finding["status"] == "pass"
    assert finding["minimum_sampled_wall_mm"] == pytest.approx(10)
    assert finding["sample_coverage"] == 1

    too_thick = minimum_wall_finding(solid, {**profile_data, "minimum_wall": 11})
    assert too_thick["status"] == "fail"

    finely_tessellated = solid.subdivide()
    sampled = minimum_wall_finding(
        finely_tessellated,
        {**profile_data, "sampling_limit": 16},
    )
    assert sampled["status"] == "not_evaluated"
    assert sampled["sampled_face_count"] == 16
    assert sampled["sample_coverage"] < 1

    open_solid = solid.copy()
    open_solid.update_faces(range(len(open_solid.faces) - 1))
    assert minimum_wall_finding(open_solid, profile_data)["status"] == "not_evaluated"


def test_cnc_tool_access_uses_declared_tool_diameter_to_screen_a_pocket():
    from design_engine.workers.delivery import manufacturing, tool_access_finding

    blank = trimesh.creation.box(
        extents=[30, 30, 20],
        transform=trimesh.transformations.translation_matrix([0, 0, 10]),
    )
    pocket_tool = trimesh.creation.box(
        extents=[4, 4, 12],
        transform=trimesh.transformations.translation_matrix([0, 0, 16]),
    )
    pocket = trimesh.boolean.difference([blank, pocket_tool], engine="manifold")
    assert pocket.is_watertight
    base_profile = {
        "process": "cnc_milling",
        "pose": {"origin": [0, 0, 0], "axis": [0, 0, 1], "angle_deg": 0},
        "contact_tolerance": 0.01,
        "build_volume": [100, 100, 100],
        "tool_axes": [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]],
        "tool_circumferential_samples": 8,
        "tool_access_length_mm": 2,
        "sampling_limit": 2048,
        "minimum_wall": None,
        "maximum_overhang_deg": None,
        "require_tool_access": True,
    }
    fits = manufacturing(pocket, {**base_profile, "tool_diameter_mm": 2})
    collides = manufacturing(pocket, {**base_profile, "tool_diameter_mm": 6})
    assert fits["findings"]["tool_access"]["status"] == "pass"
    assert collides["findings"]["tool_access"]["status"] == "fail"
    assert collides["findings"]["tool_access"]["inaccessible_sample_count"] > 0
    assert "not a toolpath" in collides["findings"]["tool_access"]["limitations"]

    open_pocket = pocket.copy()
    open_pocket.update_faces(range(len(open_pocket.faces) - 1))
    unknown = tool_access_finding(open_pocket, {**base_profile, "tool_diameter_mm": 2})
    assert unknown["status"] == "not_evaluated"


def test_two_sided_plate_profile_is_accessible_by_cutter_flank():
    from design_engine.workers.delivery import tool_access_finding

    plate = trimesh.creation.box(extents=[80, 14, 4])
    finding = tool_access_finding(
        plate,
        {
            "sampling_limit": 2048,
            "tool_diameter_mm": 3,
            "tool_access_length_mm": 40,
            "contact_tolerance": 0.01,
            "tool_circumferential_samples": 8,
            "tool_axes": [[0, 0, 1], [0, 0, -1]],
        },
    )
    assert finding["status"] == "pass"
    assert finding["inaccessible_sample_count"] == 0


def test_cad_degenerate_stl_triangles_do_not_create_false_open_solids(tmp_path: Path):
    import numpy as np

    mesh = trimesh.creation.box(extents=[10, 10, 10])
    vertices = mesh.vertices.copy()
    bad = trimesh.Trimesh(
        vertices=vertices, faces=np.vstack([mesh.faces, [0, 0, 1]]), process=False
    )
    source = tmp_path / "cad.stl"
    bad.export(source)
    result = delivery.run(
        {
            "name": "manufacturing.check",
            "sources": [
                {"object_id": "cad", "path": str(source), "representation": "opencascade_brep"}
            ],
            "arguments": {
                "profile": ManufacturingProfile.model_validate(
                    DeliveryRequest.model_validate(
                        {
                            "workspace_id": "w",
                            "source_revision": "r",
                            "idempotency_key": "check",
                            "operation": {
                                "id": "check",
                                "name": "manufacturing.check",
                                "arguments": {
                                    "object_ids": ["cad"],
                                    "unit": "mm",
                                    "profile": profile(pose={"origin": [5, 5, 5]}),
                                },
                            },
                        }
                    ).operation.arguments["profile"]
                ).model_dump(mode="json")
            },
        }
    )
    assert result["objects"][0]["findings"]["closure"]["status"] == "pass"
    assert result["tessellation_cleanup"][0]["removed_degenerate_triangles"] == 1


@pytest.mark.parametrize(
    ("process", "overhang"),
    [("sla", 35), ("sls", 50), ("metal_powder_bed", 40)],
)
def test_additive_process_profiles_require_their_declared_overhang(process, overhang):
    from pydantic import ValidationError

    from design_engine.delivery_contracts import ManufacturingProfile

    valid = ManufacturingProfile.model_validate(
        profile(process=process, maximum_overhang_deg=overhang)
    )
    assert valid.maximum_overhang_deg == overhang
    with pytest.raises(ValidationError, match="explicit overhang limit"):
        ManufacturingProfile.model_validate(profile(process=process))


def test_cnc_profile_requires_bounded_unit_axes_and_explicit_cutter():
    from pydantic import ValidationError

    from design_engine.delivery_contracts import ManufacturingProfile

    data = profile(
        process="cnc_milling",
        tool_diameter_mm=4,
        tool_access_length_mm=12,
        tool_axes=[[0, 0, 1]],
    )
    assert ManufacturingProfile.model_validate(data).require_tool_access
    assert ManufacturingProfile.model_validate(profile()).maximum_overhang_deg == 45
    with pytest.raises(ValidationError, match="unit vector"):
        ManufacturingProfile.model_validate({**data, "tool_axes": [[0, 0, 0.9]]})
    with pytest.raises(ValidationError):
        ManufacturingProfile.model_validate({**data, "tool_axes": [[0, 0, float("nan")]]})
    with pytest.raises(ValidationError, match="access length"):
        ManufacturingProfile.model_validate({**data, "tool_access_length_mm": None})


def test_failure_recovery_scope_and_protocol(tmp_path, monkeypatch):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "part", [10, 20, 30], cad=False)
    identity = made["outputs"]["part"]["object_id"]
    req = request(workspace, made["result_revision"], identity, "stl")
    original = delivery.run
    with monkeypatch.context() as patch:
        patch.setattr(
            delivery,
            "run",
            lambda payload: (_ for _ in ()).throw(delivery.DeliveryFailure("fixture failure")),
        )
        with pytest.raises(EngineError, match="fixture failure"):
            engine.deliver(req)
    assert delivery.run is original
    result = engine.deliver(req)
    with TestClient(build_app(engine.root), base_url="http://127.0.0.1:8000") as client:
        assert client.post("/api/deliver", json=req.model_dump(mode="json")).json() == result
        headers = {"Accept": "application/json, text/event-stream"}
        handshake = client.post(
            "/mcp/",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": LATEST_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "delivery-test", "version": "1"},
                },
            },
        )
        headers["Mcp-Session-Id"] = handshake.headers["mcp-session-id"]
        headers["Mcp-Protocol-Version"] = handshake.json()["result"]["protocolVersion"]
        client.post(
            "/mcp/", headers=headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"}
        )
        replay = client.post(
            "/mcp/",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "engine_export_geometry",
                    "arguments": {"request": req.model_dump(mode="json")},
                },
            },
        )
        assert replay.json()["result"]["structuredContent"] == result

    with pytest.raises(EngineError, match="STEP requires"):
        engine.deliver(request(workspace, made["result_revision"], identity, "step", key="step"))
    with pytest.raises(EngineError):
        engine.deliver(request("other", made["result_revision"], identity, "stl", key="other"))


@pytest.mark.usefixtures("native_python")
def test_cad_step_export_and_mesh_tessellation(tmp_path):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "part", [10, 20, 30])
    identity = made["outputs"]["part"]["object_id"]
    for format in ("step", "stl"):
        result = engine.deliver(
            request(workspace, made["result_revision"], identity, format, key=format)
        )
        output = result["outputs"]["delivery"]
        assert engine.artifact(workspace, output["artifact_id"]).stat().st_size > 0
        if format == "step":
            assert output["measurements"]["volume_mm3"] == pytest.approx(6000)
            assert output["measurements"]["solid_count"] == 1
        else:
            mesh = trimesh.load(engine.artifact(workspace, output["artifact_id"]), force="mesh")
            assert mesh.is_watertight
            assert mesh.volume == pytest.approx(6000)


def test_overhang_area_and_build_pose_are_measured(tmp_path):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "part", [10, 20, 30], cad=False)
    req = request(
        workspace,
        made["result_revision"],
        made["outputs"]["part"]["object_id"],
        profile=profile(pose={"origin": [0, 0, 5]}),
    )
    result = engine.deliver(req)["outputs"]["delivery"]["measurements"]
    findings = result["objects"][0]["findings"]
    assert findings["build_envelope"]["bounds_mm"] == [[0, 0, 5], [10, 20, 35]]
    assert findings["unsupported_overhang"]["area_mm2"] == pytest.approx(200)
    assert findings["unsupported_overhang"]["affected_triangle_count"] == 2
    assert findings["build_envelope"]["status"] == "pass"


@pytest.mark.usefixtures("native_python")
def test_step_multiple_named_components(tmp_path):
    engine, workspace, revision = start(tmp_path)
    first = box(engine, workspace, revision, "first", [10, 20, 30])
    second = box(engine, workspace, first["result_revision"], "second", [2, 3, 4])
    ids = [first["outputs"]["first"]["object_id"], second["outputs"]["second"]["object_id"]]
    req = request(workspace, second["result_revision"], ids[0], "step")
    req.operation.arguments["object_ids"] = ids
    result = engine.deliver(req)["outputs"]["delivery"]
    assert result["measurements"]["solid_count"] == 2
    assert result["measurements"]["components"] == 2
    assert result["measurements"]["volume_mm3"] == pytest.approx(6024)
    data = engine.artifact(workspace, result["artifact_id"]).read_text()
    assert all(identity in data for identity in ids)


def test_manifest_budget_and_dependency_reference_detection(tmp_path):
    from design_engine.delivery_package import build_package, referenced_artifacts

    identity = "art_" + "1" * 32
    assert referenced_artifacts({"assembly": {"old": identity}, "untrusted": "../../secret"}) == {
        identity
    }
    sparse = tmp_path / "large.obj"
    with sparse.open("wb") as file:
        file.truncate(256 * 1024 * 1024 + 1)
    with pytest.raises(ValueError, match="256 MiB"):
        build_package(tmp_path, {}, {}, [("large.obj", sparse, "authority")])


@pytest.mark.usefixtures("qualified_openvdb")
def test_field_authority_export_and_resolution(tmp_path):
    engine, workspace, revision = start(tmp_path)
    made = field_sphere(engine, workspace, revision, "sphere", "sphere", [10, 10, 10])
    identity = made["outputs"]["sphere"]["object_id"]
    req = request(workspace, made["result_revision"], identity, "stl")
    result = engine.deliver(req)["outputs"]["delivery"]
    assert result["sources"][0]["voxel_size_mm"] == [1, 1, 1]
    mesh = trimesh.load(engine.artifact(workspace, result["artifact_id"]), force="mesh")
    assert mesh.is_watertight
    assert mesh.volume == pytest.approx(4 / 3 * 3.141592653589793 * 10**3, rel=0.03)
    with zipfile.ZipFile(engine.artifact(workspace, result["package_artifact_id"])) as archive:
        assert any(name.endswith(".vdb") for name in archive.namelist())
