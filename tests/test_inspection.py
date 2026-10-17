"""Revision-safe native CAD measurements and VTK evidence acceptance."""

import importlib.util
import math
import os
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from mcp.types import LATEST_PROTOCOL_VERSION
from pydantic import ValidationError
from test_cad_import import native_python  # noqa: F401
from test_mesh_fields import execute, qualified_openvdb, start  # noqa: F401

from design_engine.api.server import build_app
from design_engine.application import Engine, EngineError
from design_engine.inspection_contracts import InspectRequest, SnapshotArguments


def inspect_request(
    workspace: str, revision: str, name: str, arguments: dict, key: str = "inspect"
) -> InspectRequest:
    return InspectRequest.model_validate(
        {
            "workspace_id": workspace,
            "source_revision": revision,
            "idempotency_key": key,
            "operation": {"id": "evidence", "name": name, "version": 1, "arguments": arguments},
        }
    )


def box(
    engine: Engine, workspace: str, revision: str, key: str, size: list[int], cad: bool = True
) -> dict:
    return execute(
        engine,
        workspace,
        revision,
        key,
        {
            "id": key,
            "name": "geometry.cad_box" if cad else "geometry.box",
            "version": 1,
            "arguments": {"size": {"value": size, "unit": "mm"}},
        },
    )


@pytest.fixture
def vtk_available() -> None:
    if importlib.util.find_spec("pyvista") is None:
        if os.environ.get("UGDE_REQUIRE_RENDER") == "1":
            pytest.fail("Required PyVista render environment is missing")
        pytest.skip("Optional render environment not installed")


@pytest.mark.usefixtures("native_python")
@pytest.mark.parametrize(
    ("translation", "size", "distance", "volume", "relationship"),
    [
        ([15, 0, 0], [10, 10, 10], 5, 0, "separated"),
        ([10, 0, 0], [10, 10, 10], 0, 0, "touching"),
        ([8, 0, 0], [10, 10, 10], 0, 200, "interfering"),
        ([2, 2, 2], [2, 2, 2], 0, 8, "interfering"),
    ],
)
def test_exact_cad_clearance_and_containment(
    tmp_path: Path,
    translation: list[int],
    size: list[int],
    distance: float,
    volume: float,
    relationship: str,
) -> None:
    engine, workspace, revision = start(tmp_path)
    first = box(engine, workspace, revision, "first", [10, 10, 10])
    second = box(engine, workspace, first["result_revision"], "second", size)
    moved = execute(
        engine,
        workspace,
        second["result_revision"],
        "move",
        {
            "id": "move",
            "name": "geometry.cad_translate",
            "version": 1,
            "arguments": {
                "object_id": second["outputs"]["second"]["object_id"],
                "translation": {"value": translation, "unit": "mm"},
            },
        },
    )
    request = inspect_request(
        workspace,
        moved["result_revision"],
        "inspection.cad_clearance",
        {
            "target_id": first["outputs"]["first"]["object_id"],
            "tool_id": second["outputs"]["second"]["object_id"],
            "unit": "mm",
        },
    )
    result = engine.inspect(request)
    measurement = result["outputs"]["evidence"]["measurements"]
    assert measurement["distance_mm"] == pytest.approx(distance, abs=1e-6)
    assert measurement["intersection_volume_mm3"] == pytest.approx(volume, abs=1e-6)
    assert measurement["relationship"] == relationship
    assert "result_revision" not in result
    assert engine.inspect(request) == result
    assert engine.workspace(workspace)["main_revision"] == moved["result_revision"]


@pytest.mark.usefixtures("vtk_available")
@pytest.mark.parametrize("cad", [False, True])
def test_sections_have_known_lengths_and_pin_historical_revision(
    tmp_path: Path, cad: bool, request: pytest.FixtureRequest
) -> None:
    if cad:
        request.getfixturevalue("native_python")
    engine, workspace, revision = start(tmp_path)
    created = box(engine, workspace, revision, "box", [20, 10, 6], cad=cad)
    old_revision = created["result_revision"]
    object_id = created["outputs"]["box"]["object_id"]
    newer = box(engine, workspace, old_revision, "new", [1, 1, 1], cad=cad)
    origin = [0, 0, 3]
    query = inspect_request(
        workspace,
        old_revision,
        "inspection.section",
        {"object_ids": [object_id], "plane": {"origin": origin, "normal": [0, 0, 1]}, "unit": "mm"},
    )
    result = engine.inspect(query)
    output = result["outputs"]["evidence"]
    assert output["measurements"]["objects"][0]["length_mm"] == pytest.approx(60, abs=1e-5)
    assert output["measurements"]["empty"] is False
    assert engine.artifact(workspace, output["artifact_id"]).suffix == ".vtp"
    assert engine.workspace(workspace)["main_revision"] == newer["result_revision"]
    assert engine.inspect(query) == result
    with pytest.raises(EngineError) as conflict:
        engine.inspect(query.model_copy(update={"source_revision": newer["result_revision"]}))
    assert conflict.value.code == "idempotency_conflict"
    with TestClient(build_app(tmp_path), base_url="http://127.0.0.1:8000") as client:
        assert client.post("/api/inspect", json=query.model_dump(mode="json")).json() == result
    empty = inspect_request(
        workspace,
        old_revision,
        "inspection.section",
        {
            "object_ids": [object_id],
            "plane": {"origin": [0, 0, 100], "normal": [0, 0, 1]},
            "unit": "mm",
        },
        "empty",
    )
    assert engine.inspect(empty)["outputs"]["evidence"]["measurements"]["empty"] is True


@pytest.mark.usefixtures("vtk_available", "native_python")
def test_section_exposes_internal_cavity(tmp_path: Path) -> None:
    engine, workspace, revision = start(tmp_path)
    outer = box(engine, workspace, revision, "outer", [20, 20, 10])
    inner = execute(
        engine,
        workspace,
        outer["result_revision"],
        "inner",
        {
            "id": "inner",
            "name": "geometry.cad_cylinder",
            "version": 1,
            "arguments": {"radius": 3, "height": 10, "unit": "mm"},
        },
    )
    moved = execute(
        engine,
        workspace,
        inner["result_revision"],
        "move",
        {
            "id": "move",
            "name": "geometry.cad_translate",
            "version": 1,
            "arguments": {
                "object_id": inner["outputs"]["inner"]["object_id"],
                "translation": {"value": [10, 10, 0], "unit": "mm"},
            },
        },
    )
    cut = execute(
        engine,
        workspace,
        moved["result_revision"],
        "cut",
        {
            "id": "cut",
            "name": "geometry.cad_boolean",
            "version": 1,
            "arguments": {
                "target_id": outer["outputs"]["outer"]["object_id"],
                "tool_id": inner["outputs"]["inner"]["object_id"],
                "mode": "difference",
            },
        },
    )
    result = engine.inspect(
        inspect_request(
            workspace,
            cut["result_revision"],
            "inspection.section",
            {
                "object_ids": [outer["outputs"]["outer"]["object_id"]],
                "plane": {"origin": [0, 0, 5], "normal": [0, 0, 1]},
                "linear_deflection": 0.005,
                "unit": "mm",
            },
        )
    )
    assert result["outputs"]["evidence"]["measurements"]["objects"][0][
        "length_mm"
    ] == pytest.approx(80 + 6 * math.pi, abs=0.01)


def snapshot_args(object_id: str) -> dict:
    return {
        "object_ids": [object_id],
        "unit": "mm",
        "position": [40, 30, 30],
        "focal_point": [0, 0, 0],
        "view_up": [0, 0, 1],
        "parallel_scale": 20,
        "width": 320,
        "height": 240,
    }


@pytest.mark.usefixtures("vtk_available")
def test_offscreen_snapshot_camera_clip_and_workspace_isolation(tmp_path: Path) -> None:
    from PIL import Image

    engine, workspace, revision = start(tmp_path)
    created = box(engine, workspace, revision, "box", [20, 10, 6], cad=False)
    args = snapshot_args(created["outputs"]["box"]["object_id"])
    args.update({"clip_plane": {"origin": [10, 0, 0], "normal": [1, 0, 0]}, "opacity": 0.7})
    query = inspect_request(workspace, created["result_revision"], "inspection.snapshot", args)
    result = engine.inspect(query)
    output = result["outputs"]["evidence"]
    assert output["measurements"]["camera"]["position"] == [40, 30, 30]
    assert output["measurements"]["visible_objects"] == 1
    with Image.open(engine.artifact(workspace, output["artifact_id"])) as image:
        assert image.size == (320, 240)
        pixels = np.array(image)
        foreground = np.linalg.norm(pixels[:, :, :3].astype(float) - pixels[0, 0, :3], axis=2) > 20
        assert 500 < int(foreground.sum()) < image.width * image.height * 0.95
    with TestClient(build_app(tmp_path), base_url="http://127.0.0.1:8000") as client:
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
                    "clientInfo": {"name": "inspection-tests", "version": "1"},
                },
            },
        )
        headers["Mcp-Session-Id"] = handshake.headers["mcp-session-id"]
        headers["Mcp-Protocol-Version"] = handshake.json()["result"]["protocolVersion"]
        client.post(
            "/mcp/", headers=headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"}
        )
        response = client.post(
            "/mcp/",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "engine_snapshot",
                    "arguments": {"request": query.model_dump(mode="json")},
                },
            },
        )
        payload = response.json()["result"]
        assert not payload.get("isError", False)
        assert payload["content"][0]["type"] == "image"
        assert payload["content"][0]["mimeType"] == "image/png"
        assert payload["structuredContent"] == result
    other = engine.create_workspace("other")
    with pytest.raises(EngineError):
        engine.artifact(other["workspace_id"], output["artifact_id"])
    assert engine.workspace(workspace)["main_revision"] == created["result_revision"]


def test_invalid_camera_plane_and_failed_workers_do_not_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from design_engine.adapters import inspection

    for updates in [
        {"position": [0, 0, 0]},
        {"view_up": [0, 0, 0]},
        {"clip_plane": {"origin": [0, 0, 0], "normal": [0, 0, 0]}},
    ]:
        with pytest.raises(ValidationError):
            SnapshotArguments.model_validate({**snapshot_args("object"), **updates})
    engine, workspace, revision = start(tmp_path)
    created = box(engine, workspace, revision, "box", [20, 10, 6], cad=False)
    query = inspect_request(
        workspace,
        created["result_revision"],
        "inspection.section",
        {
            "object_ids": [created["outputs"]["box"]["object_id"]],
            "plane": {"origin": [0, 0, 0], "normal": [0, 0, 1]},
            "unit": "mm",
        },
    )
    before = list((tmp_path / "artifacts").iterdir())
    with monkeypatch.context() as unavailable:
        unavailable.setattr(inspection.sys, "executable", str(tmp_path / "missing-worker"))
        with pytest.raises(EngineError) as failure:
            engine.inspect(query)
        assert failure.value.code == "backend_failure"
    assert list((tmp_path / "artifacts").iterdir()) == before
    assert engine.workspace(workspace)["main_revision"] == created["result_revision"]


@pytest.mark.usefixtures("vtk_available", "qualified_openvdb")
def test_field_section_records_resolution_without_using_preview(tmp_path: Path) -> None:
    engine, workspace, revision = start(tmp_path)
    created = execute(
        engine,
        workspace,
        revision,
        "sphere",
        {
            "id": "sphere",
            "name": "geometry.field_sphere",
            "version": 1,
            "arguments": {"radius": 5, "voxel_size": 0.25, "unit": "mm"},
        },
    )
    object_id = created["outputs"]["sphere"]["object_id"]
    preview = engine.artifact(workspace, created["outputs"]["sphere"]["artifact_id"])
    preview.unlink()
    result = engine.inspect(
        inspect_request(
            workspace,
            created["result_revision"],
            "inspection.section",
            {
                "object_ids": [object_id],
                "plane": {"origin": [0, 0, 0], "normal": [0, 0, 1]},
                "unit": "mm",
            },
        )
    )
    output = result["outputs"]["evidence"]
    assert output["sources"][0]["voxel_size_mm"] == [0.25, 0.25, 0.25]
    assert output["measurements"]["objects"][0]["length_mm"] == pytest.approx(
        10 * math.pi, abs=0.15
    )
