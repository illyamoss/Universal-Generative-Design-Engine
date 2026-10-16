"""Closed-profile extrusion, native rejection, recovery, and MCP integration."""

import os
import sys
import tempfile
from pathlib import Path

import pytest
import trimesh
from fastapi.testclient import TestClient
from mcp.types import LATEST_PROTOCOL_VERSION

from design_engine.api.server import build_app
from design_engine.application import Engine, EngineError
from design_engine.contracts import ExecuteRequest

RECTANGLE = [[0, 0], [20, 0], [20, 10], [0, 10]]
L_PROFILE = [[0, 0], [20, 0], [20, 5], [5, 5], [5, 10], [0, 10]]


@pytest.fixture
def occ_worker() -> None:
    repository = Path(__file__).resolve().parents[1]
    python = Path(
        os.environ.get(
            "UGDE_OCC_PYTHON",
            str(repository / ".data/native-workers/opencascade/bin/python"),
        )
    )
    if not python.is_file():
        if os.environ.get("UGDE_REQUIRE_OCC") == "1":
            pytest.fail("required OpenCASCADE worker Python is missing")
        pytest.skip("qualified OpenCASCADE worker environment is not installed")


def extrusion_request(
    workspace_id: str, revision_id: str, arguments: dict[str, object]
) -> ExecuteRequest:
    return ExecuteRequest.model_validate(
        {
            "workspace_id": workspace_id,
            "source_revision": revision_id,
            "expected_revision": revision_id,
            "target_pointer": "main",
            "idempotency_key": "extrusion",
            "operations": [
                {
                    "id": "shape",
                    "name": "geometry.cad_extrude",
                    "version": 1,
                    "arguments": arguments,
                }
            ],
        }
    )


@pytest.mark.usefixtures("occ_worker")
@pytest.mark.parametrize(
    ("profile", "height", "volume", "lower", "upper"),
    [
        (RECTANGLE, 5, 1000, [0, 0, 0], [20, 10, 5]),
        (list(reversed(RECTANGLE)), 5, 1000, [0, 0, 0], [20, 10, 5]),
        (L_PROFILE, 5, 625, [0, 0, 0], [20, 10, 5]),
        ([[-10, -5], [10, -5], [-10, 5]], 3, 300, [-10, -5, 0], [10, 5, 3]),
    ],
    ids=["rectangle", "clockwise", "concave", "translated-triangle"],
)
def test_extrusions_match_analytic_geometry_and_reopen(
    tmp_path: Path,
    profile: list[list[float]],
    height: float,
    volume: float,
    lower: list[float],
    upper: list[float],
) -> None:
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    workspace_id, original = workspace["workspace_id"], workspace["result_revision"]
    request = extrusion_request(
        workspace_id, original, {"profile": profile, "height": height, "unit": "mm"}
    )
    result = engine.execute(request)
    output = result["outputs"]["shape"]
    measurements = output["measurements"]
    assert measurements["backend"] == "opencascade"
    assert measurements["volume_mm3"] == pytest.approx(volume, abs=1e-6)
    assert measurements["bounds_mm"][0] == pytest.approx(lower, abs=1e-6)
    assert measurements["bounds_mm"][1] == pytest.approx(upper, abs=1e-6)
    native = engine.artifact(workspace_id, output["native_artifact_id"])
    native_bytes = native.read_bytes()
    assert native_bytes.startswith(b"ISO-10303-21;")
    preview = trimesh.load(engine.artifact(workspace_id, output["artifact_id"]), force="mesh")
    assert preview.is_watertight
    # GLB stores float32 positions in metres, so its tolerance is less strict than B-Rep.
    assert preview.volume == pytest.approx(volume * 1e-9, rel=2e-6, abs=1e-15)
    assert preview.bounds[0] == pytest.approx([value / 1000 for value in lower], abs=1e-8)
    assert preview.bounds[1] == pytest.approx([value / 1000 for value in upper], abs=1e-8)
    document = engine.revision(workspace_id, result["result_revision"])["document"]
    assert document["objects"][0]["representation"] == "opencascade_brep"
    assert document["operations"][0]["parameters"]["profile"] == profile
    assert engine.revision(workspace_id, original)["document"]["objects"] == []
    reopened = Engine(tmp_path)
    assert reopened.execute(request) == result
    assert (
        reopened.artifact(workspace_id, output["native_artifact_id"]).read_bytes() == native_bytes
    )
    with TestClient(build_app(tmp_path)) as client:
        response = client.get(
            f"/api/workspaces/{workspace_id}/artifacts/{output['native_artifact_id']}"
        )
    assert response.status_code == 200
    assert response.headers["content-type"] == "model/step"
    assert response.content == native_bytes


@pytest.mark.parametrize(
    "changes",
    [
        {"profile": [[0, 0], [10, 0]]},
        {"profile": [[index, 0] for index in range(129)]},
        {"profile": [*RECTANGLE, [0, 0]]},
        {"profile": [[0, 0], [float("nan"), 0], [0, 10]]},
        {"profile": [[0, 0], [float("inf"), 0], [0, 10]]},
        {"profile": [[0, 0], [5001, 0], [0, 10]]},
        {"height": 0},
        {"height": 10001},
        {"height": float("nan")},
        {"unit": "m"},
        {"backend": "manifold3d"},
    ],
)
def test_extrusion_contract_errors_publish_nothing(
    tmp_path: Path, changes: dict[str, object]
) -> None:
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    arguments: dict[str, object] = {"profile": RECTANGLE, "height": 5, "unit": "mm"}
    arguments.update(changes)
    request = extrusion_request(workspace["workspace_id"], workspace["result_revision"], arguments)
    with pytest.raises(EngineError) as failure:
        engine.execute(request)
    assert failure.value.code == "invalid_input"
    assert (
        engine.workspace(workspace["workspace_id"])["main_revision"] == workspace["result_revision"]
    )
    assert not list((tmp_path / "artifacts").iterdir())


@pytest.mark.usefixtures("occ_worker")
@pytest.mark.parametrize(
    "profile",
    [
        [[0, 0], [20, 10], [0, 10], [20, 0]],
        [[0, 0], [10, 0], [20, 0]],
        [[0, 0], [0.0000001, 0], [20, 10], [0, 10]],
        [[0, 0], [20, 0], [0, 0.0000001]],
    ],
    ids=["self-intersection", "collinear", "short-edge", "short-closing-edge"],
)
def test_native_profile_rejection_preserves_revision_and_allows_corrected_retry(
    tmp_path: Path, profile: list[list[float]], monkeypatch: pytest.MonkeyPatch
) -> None:
    staging = tmp_path / "staging"
    staging.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(staging))
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    workspace_id, revision = workspace["workspace_id"], workspace["result_revision"]
    invalid = extrusion_request(
        workspace_id, revision, {"profile": profile, "height": 5, "unit": "mm"}
    )
    with pytest.raises(EngineError) as failure:
        engine.execute(invalid)
    assert failure.value.code == "invalid_input"
    assert engine.workspace(workspace_id)["main_revision"] == revision
    assert not list((tmp_path / "artifacts").iterdir())
    assert not list(staging.iterdir())
    corrected = extrusion_request(
        workspace_id, revision, {"profile": L_PROFILE, "height": 5, "unit": "mm"}
    )
    result = Engine(tmp_path).execute(corrected)
    assert result["outputs"]["shape"]["measurements"]["volume_mm3"] == pytest.approx(625, abs=1e-6)


@pytest.mark.usefixtures("occ_worker")
def test_extrusion_worker_failure_cleans_partial_step_and_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    staging = tmp_path / "staging"
    staging.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(staging))
    failed_worker = tmp_path / "failed-worker"
    failed_worker.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "request = json.load(sys.stdin)\n"
        "Path(request['step_path']).write_text('partial STEP')\n"
        "os._exit(9)\n",
        encoding="utf-8",
    )
    failed_worker.chmod(0o755)
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    workspace_id, revision = workspace["workspace_id"], workspace["result_revision"]
    request = extrusion_request(
        workspace_id, revision, {"profile": L_PROFILE, "height": 5, "unit": "mm"}
    )
    with monkeypatch.context() as patch:
        patch.setenv("UGDE_OCC_PYTHON", str(failed_worker))
        with pytest.raises(EngineError) as failure:
            engine.execute(request)
    assert failure.value.code == "backend_failure"
    assert engine.workspace(workspace_id)["main_revision"] == revision
    assert not list((tmp_path / "artifacts").iterdir())
    assert not list(staging.iterdir())
    restarted = Engine(tmp_path)
    result = restarted.execute(request)
    assert result["outputs"]["shape"]["measurements"]["volume_mm3"] == pytest.approx(625, abs=1e-6)
    assert restarted.execute(request) == result
    assert len(list((tmp_path / "artifacts").iterdir())) == 2
    assert not list(staging.iterdir())


@pytest.mark.usefixtures("occ_worker")
def test_mcp_discovers_executes_and_inspects_extrusion(tmp_path: Path) -> None:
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
                    "clientInfo": {"name": "extrusion-tests", "version": "1"},
                },
            },
        )
        assert initialized.status_code == 200
        headers["Mcp-Session-Id"] = initialized.headers["mcp-session-id"]
        headers["Mcp-Protocol-Version"] = initialized.json()["result"]["protocolVersion"]
        notified = client.post(
            "/mcp/", headers=headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"}
        )
        assert notified.status_code == 202

        def call_tool(name: str, arguments: dict[str, object]) -> dict[str, object]:
            response = client.post(
                "/mcp/",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": name,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": arguments},
                },
            )
            assert response.status_code == 200
            result = response.json()["result"]
            assert not result.get("isError", False)
            return result["structuredContent"]

        capabilities = call_tool("engine_get_capabilities", {})
        capability = capabilities["geometry.cad_extrude"]
        assert capability["status"] == "verified"
        schema = capability["input_schema"]["properties"]
        assert schema["profile"]["minItems"] == 3
        assert schema["profile"]["maxItems"] == 128
        assert schema["unit"]["const"] == "mm"
        workspace = call_tool("engine_initialize_workspace", {"idempotency_key": "start"})
        request = extrusion_request(
            workspace["workspace_id"],
            workspace["result_revision"],
            {"profile": L_PROFILE, "height": 5, "unit": "mm"},
        )
        result = call_tool("engine_execute", {"request": request.model_dump(mode="json")})
        assert result["status"] == "succeeded"
        output = result["outputs"]["shape"]
        revision = call_tool(
            "engine_get_revision",
            {"workspace_id": workspace["workspace_id"], "revision_id": result["result_revision"]},
        )
        assert (
            revision["document"]["objects"][0]["native_artifact_id"] == output["native_artifact_id"]
        )
        inspection = call_tool(
            "engine_measure_geometry",
            {
                "workspace_id": workspace["workspace_id"],
                "revision_id": result["result_revision"],
                "object_id": output["object_id"],
            },
        )
        assert inspection["revision_id"] == result["result_revision"]
        assert inspection["measurements"]["volume_mm3"] == pytest.approx(625, abs=1e-6)
        alias = call_tool("engine_generate_primitive", {"request": request.model_dump(mode="json")})
        assert alias["status"] == "failed"
        assert alias["error"]["code"] == "invalid_input"
