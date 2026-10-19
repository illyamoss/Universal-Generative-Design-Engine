"""Atomic composition uses real native geometry and publishes only a complete result."""

import math
import os
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh
from fastapi.testclient import TestClient
from mcp.types import LATEST_PROTOCOL_VERSION
from pydantic import ValidationError
from test_composition import occ_worker  # noqa: F401
from test_parameters import counts

import design_engine.application as application
from design_engine.api.server import build_app
from design_engine.application import Engine, EngineError
from design_engine.contracts import ExecuteRequest


def op(key: str, operation_name: str, **arguments: Any) -> dict[str, Any]:
    return {"id": key, "name": operation_name, "version": 1, "arguments": arguments}


def obj(key: str) -> dict[str, str]:
    return {"result": key, "output": "object"}


def batch(
    wid: str, revision: str, key: str, operations: list[dict[str, Any]], pointer: str = "main"
) -> ExecuteRequest:
    return ExecuteRequest.model_validate(
        {
            "workspace_id": wid,
            "source_revision": revision,
            "expected_revision": revision,
            "target_pointer": pointer,
            "idempotency_key": key,
            "operations": operations,
        }
    )


def plate_steps(radius: float = 3) -> list[dict[str, Any]]:
    return [
        op("plate", "geometry.cad_box", size={"value": [40, 30, 5], "unit": "mm"}),
        op("cutter", "geometry.cad_cylinder", radius=radius, height=9, unit="mm"),
        op(
            "position",
            "geometry.cad_translate",
            object_id=obj("cutter"),
            translation={"value": [20, 15, -2], "unit": "mm"},
        ),
        op(
            "cut",
            "geometry.cad_boolean",
            target_id=obj("plate"),
            tool_id=obj("position"),
            mode="difference",
        ),
    ]


def workspace(engine: Engine) -> tuple[str, str]:
    ws = engine.create_workspace("start")
    return ws["workspace_id"], ws["result_revision"]


@pytest.mark.usefixtures("occ_worker")
def test_native_batch_one_revision_intermediate_assets_and_replay(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    saved = counts(engine)
    request = batch(wid, initial, "drill", plate_steps())
    result = engine.execute(request)
    assert counts(engine) == (saved[0] + 1, saved[1] + 8, saved[2] + 1)
    snapshot = engine.revision(wid, result["result_revision"])
    assert snapshot["parent_id"] == initial
    doc = snapshot["document"]
    assert len(doc["objects"]) == 1
    assert [item["id"] for item in doc["operations"]] == ["plate", "cutter", "position", "cut"]
    output = result["outputs"]["cut"]
    assert output["object_id"] == result["outputs"]["plate"]["object_id"]
    assert result["outputs"]["position"]["object_id"] == result["outputs"]["cutter"]["object_id"]
    assert output["measurements"]["volume_mm3"] == pytest.approx(6000 - 45 * math.pi, abs=1e-6)
    np.testing.assert_allclose(
        output["measurements"]["bounds_mm"], [[0, 0, 0], [40, 30, 5]], atol=1e-6
    )
    mesh = trimesh.load(engine.artifact(wid, output["artifact_id"]), force="mesh")
    assert mesh.is_watertight and mesh.euler_number == 0
    assert mesh.volume == pytest.approx((6000 - 45 * math.pi) * 1e-9, rel=1e-3)
    for item in result["outputs"].values():
        assert (
            engine.artifact(wid, item["native_artifact_id"])
            .read_bytes()
            .startswith(b"ISO-10303-21;")
        )
        assert engine.artifact(wid, item["artifact_id"]).stat().st_size > 0
    assert doc["operations"][-1]["arguments"]["tool_id"] == result["outputs"]["cutter"]["object_id"]
    assert Engine(tmp_path).execute(request) == result
    assert engine.revision(wid, initial)["document"]["objects"] == []
    moved = engine.execute(
        batch(
            wid,
            result["result_revision"],
            "later",
            [
                op(
                    "move",
                    "geometry.cad_translate",
                    object_id=output["object_id"],
                    translation={"value": [1, 0, 0], "unit": "mm"},
                )
            ],
        )
    )
    assert Engine(tmp_path).execute(request) == result
    assert engine.workspace(wid)["main_revision"] == moved["result_revision"]


@pytest.mark.usefixtures("occ_worker")
def test_nested_parameter_rebuild_uses_public_assets_and_public_replay_base(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    source = engine.execute(
        batch(
            wid,
            initial,
            "source",
            [op("existing-tool", "geometry.cad_cylinder", radius=3, height=9, unit="mm")],
        )
    )
    original = source["result_revision"]
    tool = source["outputs"]["existing-tool"]["object_id"]
    path = engine.artifact(wid, source["outputs"]["existing-tool"]["native_artifact_id"])
    old_bytes = path.read_bytes()
    steps = [
        op("literal-prefix", "geometry.box", size={"value": [2, 3, 4], "unit": "mm"}),
        op("width", "document.set_parameter", name="width", definition={"value": 40, "unit": "mm"}),
        op(
            "center",
            "document.set_parameter",
            name="center",
            definition={"expression": "width / 2", "unit": "mm"},
        ),
        op(
            "plate",
            "geometry.cad_box",
            size={"value": [{"parameter": "width"}, 30, 5], "unit": "mm"},
        ),
        op(
            "position",
            "geometry.cad_translate",
            object_id=tool,
            translation={"value": [{"parameter": "center"}, 15, -2], "unit": "mm"},
        ),
        op(
            "cut",
            "geometry.cad_boolean",
            target_id=obj("plate"),
            tool_id=obj("position"),
            mode="difference",
        ),
        op("widen", "document.set_parameter", name="width", definition={"value": 60, "unit": "mm"}),
    ]
    saved = counts(engine)
    result = engine.execute(batch(wid, original, "design", steps))
    assert counts(engine)[0] == saved[0] + 1
    doc = engine.revision(wid, result["result_revision"])["document"]
    assert doc["rebuild_base_revision"] == original
    assert doc["parameters"]["center"]["value"] == 30
    assert len(doc["objects"]) == 2
    plate = doc["objects"][1]
    assert plate["measurements"]["volume_mm3"] == pytest.approx(9000 - 45 * math.pi, abs=1e-6)
    assert result["outputs"]["plate"]["measurements"]["volume_mm3"] == pytest.approx(6000)
    assert engine.artifact(wid, result["outputs"]["plate"]["native_artifact_id"]).is_file()
    assert path.read_bytes() == old_bytes
    reopened = Engine(tmp_path)
    updated = reopened.execute(
        batch(
            wid,
            result["result_revision"],
            "wider",
            [
                op(
                    "width-again",
                    "document.set_parameter",
                    name="width",
                    definition={"value": 80, "unit": "mm"},
                )
            ],
        )
    )
    final = reopened.revision(wid, updated["result_revision"])["document"]
    assert final["objects"][1]["id"] == plate["id"]
    assert final["objects"][1]["measurements"]["volume_mm3"] == pytest.approx(
        12000 - 45 * math.pi, abs=1e-6
    )
    assert final["objects"][0]["id"] == doc["objects"][0]["id"]
    assert final["rebuild_base_revision"] == original


@pytest.mark.usefixtures("occ_worker")
def test_late_empty_geometry_and_child_crash_publish_nothing_then_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = Engine(tmp_path)
    wid, revision = workspace(engine)
    saved = counts(engine)
    request = batch(wid, revision, "drill", plate_steps(100))
    with pytest.raises(EngineError) as failure:
        engine.execute(request)
    assert (failure.value.code, failure.value.operation_id) == ("empty_result", "cut")
    assert counts(engine) == saved
    assert not list((tmp_path / "artifacts").iterdir())
    native = os.environ.get(
        "UGDE_OCC_PYTHON",
        str(Path(__file__).resolve().parents[1] / ".data/native-workers/opencascade/bin/python"),
    )
    worker = tmp_path / "crash-cut"
    worker.write_text(
        f'#!{sys.executable}\nimport json,sys,subprocess\nfrom pathlib import Path\npayload=sys.stdin.read()\nr=json.loads(payload)\nif r["primitive"] == "cad_boolean":\n Path(r["step_path"]).write_text("partial")\n sys.exit(9)\nsys.exit(subprocess.run([{native!r}, *sys.argv[1:]], input=payload, text=True).returncode)\n'
    )
    worker.chmod(0o755)
    corrected = batch(wid, revision, "drill", plate_steps())
    with monkeypatch.context() as patch:
        patch.setenv("UGDE_OCC_PYTHON", str(worker))
        with pytest.raises(EngineError) as failure:
            engine.execute(corrected)
    assert (failure.value.code, failure.value.operation_id) == ("backend_failure", "cut")
    assert counts(engine) == saved
    assert engine.workspace(wid)["main_revision"] == revision
    assert not list((tmp_path / "artifacts").iterdir())
    assert engine.execute(corrected)["status"] == "succeeded"


@pytest.mark.parametrize(
    "second",
    [
        op("part", "geometry.sphere", radius=1, unit="mm"),
        op("second", "geometry.sphere", radius=-1, unit="mm"),
        op(
            "second",
            "geometry.cad_translate",
            object_id=obj("future"),
            translation={"value": [0, 0, 0], "unit": "mm"},
        ),
        op(
            "second",
            "geometry.cad_translate",
            object_id=obj("second"),
            translation={"value": [0, 0, 0], "unit": "mm"},
        ),
        op(
            "second",
            "geometry.cad_translate",
            object_id={"result": "part", "output": "artifact"},
            translation={"value": [0, 0, 0], "unit": "mm"},
        ),
        op(
            "second",
            "geometry.cad_translate",
            object_id={"result": "part", "output": "object", "extra": 1},
            translation={"value": [0, 0, 0], "unit": "mm"},
        ),
        op("second", "geometry.sphere", radius=obj("part"), unit="mm"),
        op("second", "revision.fork", pointer="wide"),
        op(
            "second",
            "document.set_parameter",
            name="center",
            definition={"expression": "missing / 2", "unit": "mm"},
        ),
    ],
)
def test_preflight_rejects_entire_request_before_workers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, second: dict[str, Any]
) -> None:
    engine = Engine(tmp_path)
    wid, revision = workspace(engine)
    saved = counts(engine)

    def forbidden(*args: Any) -> None:
        pytest.fail("Preflight started a native worker")

    monkeypatch.setattr(application, "create_primitive", forbidden)
    monkeypatch.setattr(application, "create_solid", forbidden)
    with pytest.raises(EngineError) as failure:
        engine.execute(
            batch(
                wid,
                revision,
                "invalid",
                [op("part", "geometry.box", size={"value": [2, 3, 4], "unit": "mm"}), second],
            )
        )
    assert failure.value.code == "invalid_input"
    assert failure.value.operation_id == second["id"]
    assert counts(engine) == saved
    assert not list((tmp_path / "artifacts").iterdir())


def test_batch_limits_and_reference_to_consumed_or_parameter_output(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid, revision = workspace(engine)
    operations = [
        op(f"part{i}", "geometry.box", size={"value": [1, 1, 1], "unit": "mm"}) for i in range(17)
    ]
    with pytest.raises(ValidationError):
        batch(wid, revision, "too-many", operations)
    steps = [
        op(
            "parameter",
            "document.set_parameter",
            name="width",
            definition={"value": 5, "unit": "mm"},
        ),
        op("edit", "document.set_width", object_id=obj("parameter"), width=3, unit="mm"),
    ]
    with pytest.raises(EngineError) as failure:
        engine.execute(batch(wid, revision, "bad-output", steps))
    assert (failure.value.code, failure.value.operation_id) == ("invalid_input", "edit")
    result = engine.execute(batch(wid, revision, "limit", operations[:16]))
    assert len(engine.revision(wid, result["result_revision"])["document"]["objects"]) == 16
    assert counts(engine)[0] == 2


@pytest.mark.parametrize("pointer", ["main", "wide"])
def test_batch_publication_checks_selected_pointer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pointer: str
) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    seed = engine.execute(
        batch(
            wid,
            initial,
            "seed",
            [op("seed", "geometry.box", size={"value": [1, 2, 3], "unit": "mm"})],
        )
    )["result_revision"]
    engine.execute(batch(wid, seed, "fork", [op("fork", "revision.fork", pointer="wide")]))
    saved = counts(engine)
    commit = Engine._commit

    def race(self: Engine, request: ExecuteRequest, *args: Any) -> dict[str, Any]:
        if self.root == tmp_path and len(request.operations) > 1:
            Engine(tmp_path).execute(
                batch(
                    wid,
                    seed,
                    "concurrent",
                    [op("restore", "revision.promote", revision_id=initial)],
                )
            )
        return commit(self, request, *args)

    monkeypatch.setattr(Engine, "_commit", race)
    request = batch(
        wid,
        seed,
        "parts",
        [
            op("a", "geometry.box", size={"value": [2, 3, 4], "unit": "mm"}),
            op("b", "geometry.sphere", radius=2, unit="mm"),
        ],
        pointer,
    )
    if pointer == "main":
        with pytest.raises(EngineError) as failure:
            engine.execute(request)
        assert failure.value.code == "revision_conflict"
        assert counts(engine) == (saved[0], saved[1], saved[2] + 1)
        assert engine.workspace(wid)["pointers"]["wide"] == seed
    else:
        result = engine.execute(request)
        assert engine.workspace(wid)["pointers"]["wide"] == result["result_revision"]
        assert engine.revision(wid, result["result_revision"])["parent_id"] == seed
        assert len(engine.revision(wid, result["result_revision"])["document"]["objects"]) == 3
    assert engine.workspace(wid)["main_revision"] == initial


@pytest.mark.usefixtures("occ_worker")
def test_consumed_object_reference_fails_atomically(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid, revision = workspace(engine)
    saved = counts(engine)
    steps = [
        *plate_steps(),
        op(
            "reuse-consumed",
            "geometry.cad_translate",
            object_id=obj("cutter"),
            translation={"value": [0, 0, 0], "unit": "mm"},
        ),
    ]
    with pytest.raises(EngineError) as failure:
        engine.execute(batch(wid, revision, "invalid", steps))
    assert (failure.value.code, failure.value.operation_id) == ("not_found", "reuse-consumed")
    assert counts(engine) == saved
    assert not list((tmp_path / "artifacts").iterdir())


def test_runtime_representation_error_is_atomic(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid, revision = workspace(engine)
    saved = counts(engine)
    request = batch(
        wid,
        revision,
        "invalid",
        [
            op("mesh", "geometry.box", size={"value": [2, 3, 4], "unit": "mm"}),
            op(
                "cad",
                "geometry.cad_translate",
                object_id=obj("mesh"),
                translation={"value": [1, 0, 0], "unit": "mm"},
            ),
        ],
    )
    with pytest.raises(EngineError) as failure:
        engine.execute(request)
    assert (failure.value.code, failure.value.operation_id) == ("unsupported_operation", "cad")
    assert counts(engine) == saved
    assert not list((tmp_path / "artifacts").iterdir())


@pytest.mark.usefixtures("occ_worker")
def test_mcp_and_http_batch_contracts_and_alias_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UGDE_VIEWER_URL", "https://viewer.example.test/studio/")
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
                    "clientInfo": {"name": "batch-tests", "version": "1"},
                },
            },
        )
        assert initialized.status_code == 200
        instructions = initialized.json()["result"]["instructions"]
        assert "no computer use" in instructions
        assert "engine_snapshot" in instructions
        assert "Small edit:" in instructions
        assert "expected revision" in instructions
        assert "engine_initialize_workspace first" in instructions
        assert "immediately send its viewer_url" in instructions

        headers["Mcp-Session-Id"] = initialized.headers["mcp-session-id"]
        headers["Mcp-Protocol-Version"] = initialized.json()["result"]["protocolVersion"]
        assert (
            client.post(
                "/mcp/",
                headers=headers,
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            ).status_code
            == 202
        )

        def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
            response = client.post(
                "/mcp/",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": name,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": args},
                },
            )
            assert response.status_code == 200
            payload = response.json()["result"]
            assert not payload.get("isError", False)
            return payload["structuredContent"]

        ws = call("engine_initialize_workspace", {"idempotency_key": "start"})
        wid, revision = ws["workspace_id"], ws["result_revision"]
        assert ws["viewer_url"] == f"https://viewer.example.test/studio/#{wid}"
        assert call("engine_initialize_workspace", {"idempotency_key": "start"}) == ws
        request = batch(wid, revision, "drill", plate_steps()).model_dump(mode="json")
        caps = call("engine_get_capabilities", {})
        assert caps["geometry.cad_box"]["limits"]["batch_operations"] == 16
        from jsonschema import validate

        validate(plate_steps()[2]["arguments"], caps["geometry.cad_translate"]["input_schema"])
        for name in (
            "engine_generate_primitive",
            "engine_update_feature",
            "engine_fork_revision",
            "engine_promote_revision",
        ):
            rejected = call(name, {"request": request})
            assert rejected["error"]["code"] == "invalid_input"
        assert call("engine_get_workspace", {"workspace_id": wid})["main_revision"] == revision
        result = call("engine_execute", {"request": request})
        assert result["status"] == "succeeded", result
        assert client.post("/api/execute", json=request).json() == result
        current = result["result_revision"]
        doc = call("engine_get_revision", {"workspace_id": wid, "revision_id": current})
        assert doc["parent_id"] == revision
        assert len(doc["document"]["objects"]) == 1
        assert doc["document"]["objects"][0]["measurements"]["volume_mm3"] == pytest.approx(
            6000 - 45 * math.pi, abs=1e-6
        )
        for output in result["outputs"].values():
            assert (
                client.get(
                    f"/api/workspaces/{wid}/artifacts/{output['native_artifact_id']}"
                ).status_code
                == 200
            )
        bad = batch(
            wid,
            current,
            "invalid",
            [
                op("first", "geometry.box", size={"value": [1, 1, 1], "unit": "mm"}),
                op("bad", "geometry.sphere", radius=-1, unit="mm"),
            ],
        ).model_dump(mode="json")
        error = call("engine_execute", {"request": bad})
        assert (error["error"]["code"], error["error"]["operation_id"]) == ("invalid_input", "bad")
        response = client.post("/api/execute", json=bad)
        assert response.status_code == 400
        assert response.json()["detail"]["operation_id"] == "bad"
        assert call("engine_get_workspace", {"workspace_id": wid})["main_revision"] == current
