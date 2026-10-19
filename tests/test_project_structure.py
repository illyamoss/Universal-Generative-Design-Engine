"""Real-library structured design, placement, replay and frozen-focus acceptance."""

import math
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_composition import occ_worker  # noqa: F401

from design_engine.api.server import build_app
from design_engine.application import Engine, EngineError
from design_engine.contracts import ExecuteRequest
from design_engine.project_contracts import ViewerSelection


def run(
    engine: Engine,
    wid: str,
    operation: str,
    args: dict[str, Any],
    *,
    revision: str | None = None,
    metadata: dict[str, Any] | None = None,
    selection: dict[str, str] | None = None,
) -> dict[str, Any]:
    rev = revision or engine.workspace(wid)["main_revision"]
    import uuid

    key = uuid.uuid4().hex
    return engine.execute(
        ExecuteRequest.model_validate(
            {
                "workspace_id": wid,
                "source_revision": rev,
                "expected_revision": rev,
                "target_pointer": "main",
                "idempotency_key": key,
                "selection": selection,
                "operations": [
                    {
                        "id": key,
                        "name": operation,
                        "version": 1,
                        "arguments": args,
                        "object": metadata,
                    }
                ],
            }
        )
    )


def output(result: dict[str, Any]) -> str:
    return str(next(iter(result["outputs"].values()))["object_id"])


@pytest.mark.usefixtures("occ_worker")
def test_detached_parameterized_boolean_tool_rebuilds_with_its_source(tmp_path: Path):
    engine = Engine(tmp_path)
    wid = engine.create_workspace("start")["workspace_id"]
    solid = output(
        run(engine, wid, "geometry.cad_box", {"size": {"value": [20, 20, 10], "unit": "mm"}})
    )
    run(
        engine,
        wid,
        "document.set_parameter",
        {"name": "radius", "definition": {"value": 2, "unit": "mm"}},
    )
    fluid = output(
        run(
            engine,
            wid,
            "geometry.cad_cylinder",
            {"radius": {"parameter": "radius"}, "height": 10, "unit": "mm"},
        )
    )
    run(
        engine,
        wid,
        "geometry.cad_translate",
        {"object_id": fluid, "translation": {"value": [10, 10, 0], "unit": "mm"}},
    )
    cutter = output(
        run(
            engine,
            wid,
            "document.create_instance",
            {"object_id": fluid, "name": "Subtraction copy"},
        )
    )
    run(engine, wid, "document.detach_instance", {"object_id": cutter})
    run(
        engine,
        wid,
        "geometry.cad_boolean",
        {"target_id": solid, "tool_id": cutter, "mode": "difference"},
    )
    before = engine.workspace(wid)["main_revision"]
    run(
        engine,
        wid,
        "document.set_parameter",
        {"name": "radius", "definition": {"value": 3, "unit": "mm"}},
    )
    current = engine.revision(wid, engine.workspace(wid)["main_revision"])
    parts = {o["id"]: o for o in current["document"]["objects"]}
    assert parts[fluid]["measurements"]["volume_mm3"] == pytest.approx(90 * math.pi, abs=1e-6)
    assert parts[solid]["measurements"]["volume_mm3"] == pytest.approx(
        4000 - 90 * math.pi, abs=1e-6
    )
    assert engine.revision(wid, before)["document"]["parameters"]["radius"]["value"] == 2


def test_structure_instances_colors_and_guarded_edits(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid = engine.create_workspace("start", "Frame")["workspace_id"]
    group = output(run(engine, wid, "document.create_group", {"name": "Frame assembly"}))
    arm = output(
        run(
            engine,
            wid,
            "geometry.box",
            {"size": {"value": [20, 10, 5], "unit": "mm"}},
            metadata={"name": "Arm definition", "parent_id": group, "color": "#234567"},
        )
    )
    instances = [
        output(
            run(
                engine,
                wid,
                "document.create_instance",
                {
                    "object_id": arm,
                    "name": f"Arm {i}",
                    "parent_id": group,
                    "placement": {"translation_mm": [30 * i, 0, 0]},
                },
            )
        )
        for i in range(1, 5)
    ]
    context = engine.project_context(wid)
    rev = context["revision_id"]
    assert context["model"]["total"] == 6
    assert context["model"]["nodes"][-1]["path"] == ["Frame assembly", "Arm 4"]
    assert context["model"]["nodes"][-1]["appearance"] == {"color": "#234567"}
    detail = engine.project_part(wid, rev, instances[-1])
    assert detail["object"]["measurements"]["bounds_mm"] == [[120, 0, 0], [140, 10, 5]]
    assert detail["object"]["measurements"]["volume_mm3"] == pytest.approx(1000)
    assert detail["instances"] == instances
    focus = engine.set_viewer_selection(
        ViewerSelection(workspace_id=wid, revision_id=rev, object_ids=[instances[0]])
    )
    # A subsequent click issues a different token without retargeting the original edit.
    engine.set_viewer_selection(
        ViewerSelection(workspace_id=wid, revision_id=rev, object_ids=[instances[1]]),
        focus["context_id"],
    )
    token = {"token": focus["selection_token"]}
    with pytest.raises(EngineError, match="Explicit edit targets"):
        run(
            engine,
            wid,
            "document.configure_object",
            {"object_id": instances[1], "name": "Wrong"},
            selection=token,
        )
    with pytest.raises(EngineError, match="Detach"):
        run(
            engine,
            wid,
            "document.set_width",
            {"object_id": instances[0], "width": 15, "unit": "mm"},
            selection=token,
        )
    run(
        engine,
        wid,
        "document.configure_object",
        {"object_id": instances[0], "name": "Front left"},
        selection=token,
    )
    with pytest.raises(EngineError, match="Selection token"):
        run(
            engine,
            wid,
            "document.configure_object",
            {"object_id": instances[0], "name": "Stale"},
            selection=token,
        )
    shared_focus = engine.set_viewer_selection(
        ViewerSelection(
            workspace_id=wid,
            revision_id=engine.workspace(wid)["main_revision"],
            object_ids=[instances[0]],
        )
    )
    with pytest.raises(EngineError, match="Shared part edits"):
        run(
            engine,
            wid,
            "document.set_width",
            {"object_id": arm, "width": 12, "unit": "mm"},
            selection={"token": shared_focus["selection_token"]},
        )
    run(
        engine,
        wid,
        "document.set_width",
        {"object_id": arm, "width": 12, "unit": "mm"},
        selection={"token": shared_focus["selection_token"], "scope": "definition"},
    )
    current = engine.workspace(wid)["main_revision"]
    for instance in instances:
        assert engine.project_part(wid, current, instance)["object"]["measurements"][
            "volume_mm3"
        ] == pytest.approx(600)
    run(engine, wid, "document.detach_instance", {"object_id": instances[0]})
    run(engine, wid, "document.set_width", {"object_id": arm, "width": 16, "unit": "mm"})
    current = engine.workspace(wid)["main_revision"]
    assert engine.project_part(wid, current, instances[0])["object"]["measurements"][
        "volume_mm3"
    ] == pytest.approx(600)
    assert engine.project_part(wid, current, instances[1])["object"]["measurements"][
        "volume_mm3"
    ] == pytest.approx(800)
    with pytest.raises(EngineError, match="referenced definition"):
        run(engine, wid, "document.delete_object", {"object_id": arm})
    with pytest.raises(EngineError, match="cycles"):
        run(engine, wid, "document.configure_object", {"object_id": group, "parent_id": group})
    assert Engine(tmp_path).project_part(wid, rev, arm)["object"]["measurements"][
        "volume_mm3"
    ] == pytest.approx(1000)


def test_http_context_and_metadata_batch_atomicity(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid = engine.create_workspace("start")["workspace_id"]
    part = output(
        run(
            engine,
            wid,
            "geometry.sphere",
            {"radius": 4, "unit": "mm"},
            metadata={"name": "Housing"},
        )
    )
    rev = engine.workspace(wid)["main_revision"]
    with TestClient(build_app(tmp_path), base_url="http://127.0.0.1:8000") as client:
        focus = client.post(
            "/api/viewer-contexts",
            json={"workspace_id": wid, "revision_id": rev, "object_ids": [part]},
        ).json()
        context = client.get(
            f"/api/workspaces/{wid}/context", params={"context_id": focus["context_id"]}
        ).json()
        assert context["focus_details"][0]["object"]["label"] == "Housing"
        assert (
            client.get(f"/api/workspaces/{wid}/revisions/{rev}/tree").json()["nodes"][0]["name"]
            == "Housing"
        )
        response = client.post(
            "/api/execute",
            json={
                "workspace_id": wid,
                "source_revision": rev,
                "expected_revision": rev,
                "target_pointer": "main",
                "idempotency_key": "atomic",
                "operations": [
                    {
                        "id": "color",
                        "name": "appearance.set",
                        "version": 1,
                        "arguments": {"object_ids": [part], "color": "#ff0000"},
                    },
                    {
                        "id": "invalid",
                        "name": "document.configure_object",
                        "version": 1,
                        "arguments": {"object_id": part, "parent_id": "missing"},
                    },
                ],
            },
        )
        assert response.status_code != 200
    assert engine.workspace(wid)["main_revision"] == rev
    assert "appearance" not in engine.project_part(wid, rev, part)["object"]


def test_parameter_replay_preserves_structure_and_overrides(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid = engine.create_workspace("start")["workspace_id"]
    run(
        engine,
        wid,
        "document.set_parameter",
        {"name": "arm_width", "definition": {"value": 20, "unit": "mm"}},
    )
    run(
        engine,
        wid,
        "document.set_parameter",
        {"name": "arm_offset", "definition": {"value": 40, "unit": "mm"}},
    )
    group = output(run(engine, wid, "document.create_group", {"name": "Arms"}))
    arm = output(
        run(
            engine,
            wid,
            "geometry.box",
            {"size": {"value": [{"parameter": "arm_width"}, 10, 5], "unit": "mm"}},
            metadata={"name": "Master arm", "parent_id": group, "color": "#203040"},
        )
    )
    copy = output(
        run(
            engine,
            wid,
            "document.create_instance",
            {
                "object_id": arm,
                "name": "Left arm",
                "parent_id": group,
                "placement": {"translation_mm": [{"parameter": "arm_offset"}, 0, 0]},
            },
        )
    )
    run(engine, wid, "appearance.set", {"object_ids": [copy], "color": "#aa5500"})
    before = engine.workspace(wid)["main_revision"]
    run(
        engine,
        wid,
        "document.set_parameter",
        {"name": "arm_width", "definition": {"value": 30, "unit": "mm"}},
    )
    revision = engine.workspace(wid)["main_revision"]
    detail = engine.project_part(wid, revision, copy)
    assert detail["object"]["measurements"]["bounds_mm"] == [[40, 0, 0], [70, 10, 5]]
    assert detail["object"]["label"] == "Left arm"
    assert detail["object"]["appearance"] == {"color": "#aa5500"}
    assert detail["path"] == ["Arms", "Left arm"]
    assert detail["parameter_definitions"]["arm_width"]["value"] == 30
    assert engine.project_part(wid, before, copy)["object"]["measurements"][
        "volume_mm3"
    ] == pytest.approx(1000)

    run(
        engine,
        wid,
        "document.set_parameter",
        {"name": "arm_offset", "definition": {"value": 50, "unit": "mm"}},
    )
    latest = engine.workspace(wid)["main_revision"]
    assert engine.project_part(wid, latest, copy)["object"]["measurements"]["bounds_mm"] == [
        [50, 0, 0],
        [80, 10, 5],
    ]


def test_named_mcp_tools_and_focus_handoff(tmp_path: Path) -> None:
    from mcp.types import LATEST_PROTOCOL_VERSION

    with TestClient(build_app(tmp_path), base_url="http://127.0.0.1:8000") as client:
        headers = {"Accept": "application/json, text/event-stream"}
        initialized = client.post(
            "/mcp/",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": LATEST_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "project-acceptance", "version": "1"},
                },
            },
        )
        headers["Mcp-Session-Id"] = initialized.headers["mcp-session-id"]
        headers["Mcp-Protocol-Version"] = initialized.json()["result"]["protocolVersion"]
        client.post(
            "/mcp/", headers=headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"}
        )

        def call(name: str, arguments: dict[str, Any]) -> Any:
            result = client.post(
                "/mcp/",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": name,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": arguments},
                },
            ).json()["result"]
            assert not result.get("isError"), result
            return result["structuredContent"]

        workspace = call(
            "engine_initialize_workspace",
            {"idempotency_key": "mcp-start", "name": "Aircraft frame"},
        )
        wid = workspace["workspace_id"]
        result = call(
            "engine_execute",
            {
                "request": {
                    "workspace_id": wid,
                    "source_revision": workspace["result_revision"],
                    "expected_revision": workspace["result_revision"],
                    "target_pointer": "main",
                    "idempotency_key": "named",
                    "operations": [
                        {
                            "id": "arm",
                            "name": "geometry.box",
                            "version": 1,
                            "arguments": {"size": {"value": [20, 10, 5], "unit": "mm"}},
                            "object": {"name": "Rear arm", "color": "#445566"},
                        }
                    ],
                }
            },
        )
        rev, part = result["result_revision"], result["outputs"]["arm"]["object_id"]
        focus = client.post(
            "/api/viewer-contexts",
            json={"workspace_id": wid, "revision_id": rev, "object_ids": [part]},
        ).json()
        context = call(
            "engine_get_project_context", {"workspace_id": wid, "context_id": focus["context_id"]}
        )
        assert context["focus_details"][0]["object"]["label"] == "Rear arm"
        assert context["selection"]["selection_token"] == focus["selection_token"]
        assert call(
            "engine_get_part", {"workspace_id": wid, "revision_id": rev, "object_id": part}
        )["object"]["appearance"] == {"color": "#445566"}
        assert call("engine_list_projects", {})["result"][0]["name"] == "Aircraft frame"


def test_native_cad_instance_rotation_and_independent_detached_edit(tmp_path: Path) -> None:
    import math
    import os

    worker = Path(
        os.environ.get(
            "UGDE_OCC_PYTHON",
            str(
                Path(__file__).resolve().parents[1] / ".data/native-workers/opencascade/bin/python"
            ),
        )
    )
    if not worker.is_file():
        if os.environ.get("UGDE_REQUIRE_OCC") == "1":
            pytest.fail("Required OpenCASCADE worker is missing")
        pytest.skip("Qualified OpenCASCADE worker environment is not installed")
    engine = Engine(tmp_path)
    wid = engine.create_workspace("cad")["workspace_id"]
    original = output(
        run(
            engine,
            wid,
            "geometry.cad_box",
            {"size": {"value": [20, 10, 5], "unit": "mm"}},
            metadata={"name": "Arm"},
        )
    )
    clone = output(
        run(
            engine,
            wid,
            "document.create_instance",
            {
                "object_id": original,
                "name": "Rotated arm",
                "placement": {
                    "translation_mm": [40, 0, 0],
                    "quaternion_xyzw": [0, 0, math.sqrt(0.5), math.sqrt(0.5)],
                },
            },
        )
    )
    revision = engine.workspace(wid)["main_revision"]
    obj = engine.project_part(wid, revision, clone)["object"]
    for actual, expected in zip(
        obj["measurements"]["bounds_mm"], [[30, 0, 0], [40, 20, 5]], strict=True
    ):
        assert actual == pytest.approx(expected, abs=1e-6)
    with pytest.raises(EngineError, match="Detach linked instances"):
        run(
            engine,
            wid,
            "assembly.define",
            {
                "root_id": original,
                "unit": "mm",
                "parts": [
                    {"object_id": identity, "frames": [{"name": "mount", "origin": [0, 0, 0]}]}
                    for identity in (original, clone)
                ],
                "joints": [
                    {
                        "id": "fixed",
                        "parent_id": original,
                        "child_id": clone,
                        "parent_frame": "mount",
                        "child_frame": "mount",
                        "kind": "fixed",
                        "unit": "1",
                        "position": 0,
                    }
                ],
            },
        )
    run(engine, wid, "document.detach_instance", {"object_id": clone})
    run(
        engine,
        wid,
        "geometry.cad_translate",
        {"object_id": clone, "translation": {"value": [5, 0, 0], "unit": "mm"}},
    )
    revision = engine.workspace(wid)["main_revision"]
    assert engine.project_part(wid, revision, clone)["object"]["measurements"]["bounds_mm"][
        0
    ] == pytest.approx([35, 0, 0], abs=1e-6)
    assert engine.project_part(wid, revision, original)["object"]["measurements"]["bounds_mm"][
        0
    ] == pytest.approx([0, 0, 0], abs=1e-6)


def test_atomic_named_hierarchy_and_instance_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from design_engine.adapters import instances

    engine = Engine(tmp_path)
    wid = engine.create_workspace("atomic")["workspace_id"]
    rev = engine.workspace(wid)["main_revision"]
    result = engine.execute(
        ExecuteRequest.model_validate(
            {
                "workspace_id": wid,
                "source_revision": rev,
                "expected_revision": rev,
                "target_pointer": "main",
                "idempotency_key": "batch",
                "operations": [
                    {
                        "id": "assembly",
                        "name": "document.create_group",
                        "version": 1,
                        "arguments": {"name": "Airframe"},
                    },
                    {
                        "id": "arm",
                        "name": "geometry.box",
                        "version": 1,
                        "arguments": {"size": {"value": [20, 10, 5], "unit": "mm"}},
                        "object": {
                            "name": "Master arm",
                            "parent_id": {"result": "assembly", "output": "object"},
                            "color": "#223344",
                        },
                    },
                ],
            }
        )
    )
    arm = result["outputs"]["arm"]["object_id"]
    assert engine.project_part(wid, result["result_revision"], arm)["path"] == [
        "Airframe",
        "Master arm",
    ]
    copy = output(
        run(engine, wid, "document.create_instance", {"object_id": arm, "name": "Rear arm"})
    )
    saved = engine.workspace(wid)["main_revision"]

    def fail(*args: Any, **kwargs: Any) -> Any:
        raise ValueError("Native placement failed")

    with monkeypatch.context() as patch:
        patch.setattr(instances, "place", fail)
        with pytest.raises(EngineError, match="Native placement failed"):
            run(engine, wid, "document.set_width", {"object_id": arm, "width": 30, "unit": "mm"})
    assert engine.workspace(wid)["main_revision"] == saved
    assert engine.project_part(wid, saved, copy)["object"]["measurements"][
        "volume_mm3"
    ] == pytest.approx(1000)
    # Consuming a definition as a Boolean tool must not leave dangling linked instances.
    target = output(
        run(engine, wid, "geometry.box", {"size": {"value": [25, 10, 5], "unit": "mm"}})
    )
    with pytest.raises(EngineError, match="existing part definition"):
        run(
            engine,
            wid,
            "geometry.mesh_boolean",
            {"target_id": target, "tool_id": arm, "mode": "union"},
        )


def test_project_deliverables_keep_their_source_revision(tmp_path: Path) -> None:
    from design_engine.delivery_contracts import DeliveryRequest

    engine = Engine(tmp_path)
    wid = engine.create_workspace("delivery")["workspace_id"]
    arm = output(
        run(
            engine,
            wid,
            "geometry.box",
            {"size": {"value": [20, 10, 5], "unit": "mm"}},
            metadata={"name": "Arm", "color": "#223344"},
        )
    )
    source = engine.workspace(wid)["main_revision"]
    delivered = engine.deliver(
        DeliveryRequest.model_validate(
            {
                "workspace_id": wid,
                "source_revision": source,
                "idempotency_key": "manufacturing-package",
                "operation": {
                    "id": "arm-delivery",
                    "name": "artifact.export",
                    "arguments": {"object_ids": [arm], "unit": "mm", "format": "stl"},
                },
            }
        )
    )
    run(engine, wid, "appearance.set", {"object_ids": [arm], "color": "#445566"})
    context = engine.project_context(wid)
    artifacts = context["deliverables_and_evidence"]
    package_id = delivered["outputs"]["arm-delivery"]["package_artifact_id"]
    package = next(item for item in artifacts if item["artifact_id"] == package_id)
    assert package["source_revision"] == source
    assert package["label"] == "arm-delivery"
    assert context["revision_id"] != source
    assert context["parts_summary"] == [{"definition_id": arm, "name": "Arm", "quantity": 1}]
    # A focus from another project cannot authorize an edit here.
    other = engine.create_workspace("other")["workspace_id"]
    other_rev = engine.workspace(other)["main_revision"]
    foreign = engine.set_viewer_selection(
        ViewerSelection(workspace_id=other, revision_id=other_rev, object_ids=[])
    )
    with pytest.raises(EngineError, match="Selection token"):
        run(
            engine,
            wid,
            "document.configure_object",
            {"object_id": arm, "name": "Wrong focus"},
            selection={"token": foreign["selection_token"]},
        )
