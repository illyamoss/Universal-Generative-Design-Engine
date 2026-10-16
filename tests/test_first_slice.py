"""Behavioral fixtures for the first real Manifold-backed slice."""

from pathlib import Path

import pytest
import trimesh
from fastapi.testclient import TestClient

from design_engine.adapters.manifold import BackendFailure
from design_engine.api.server import build_app
from design_engine.application import Engine, EngineError
from design_engine.contracts import ExecuteRequest


def request(
    workspace_id: str, revision_id: str, key: str, operation: dict[str, object]
) -> ExecuteRequest:
    return ExecuteRequest.model_validate(
        {
            "workspace_id": workspace_id,
            "source_revision": revision_id,
            "target_pointer": "main",
            "expected_revision": revision_id,
            "idempotency_key": key,
            "operations": [operation],
        }
    )


def test_create_resize_reopen_and_retry(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    assert engine.create_workspace("start") == workspace
    workspace_id = workspace["workspace_id"]
    original_revision = workspace["result_revision"]
    first = request(
        workspace_id,
        original_revision,
        "box-1",
        {
            "id": "box",
            "name": "geometry.box",
            "version": 1,
            "arguments": {"size": {"value": [20, 10, 5], "unit": "mm"}},
        },
    )
    result = engine.execute(first)
    assert engine.execute(first) == result
    measured = result["outputs"]["box"]["measurements"]
    assert measured["volume_mm3"] == pytest.approx(1000)
    assert measured["bounds_mm"] == [[0, 0, 0], [20, 10, 5]]
    object_id = result["outputs"]["box"]["object_id"]
    artifact = engine.artifact(workspace_id, result["outputs"]["box"]["artifact_id"])
    assert artifact.read_bytes()[:4] == b"glTF"
    preview = trimesh.load(artifact, force="mesh")
    assert preview.extents == pytest.approx([0.02, 0.01, 0.005])

    next_request = request(
        workspace_id,
        result["result_revision"],
        "width-30",
        {
            "id": "widen",
            "name": "document.set_width",
            "version": 1,
            "arguments": {"object_id": object_id, "width": 30, "unit": "mm"},
        },
    )
    resized = engine.execute(next_request)
    assert resized["outputs"]["widen"]["measurements"]["volume_mm3"] == pytest.approx(1500)
    assert (
        engine.revision(workspace_id, result["result_revision"])["document"]["parameters"]["width"][
            "value"
        ]
        == 20
    )
    assert (
        engine.revision(workspace_id, resized["result_revision"])["document"]["parameters"][
            "width"
        ]["value"]
        == 30
    )
    assert engine.workspace(workspace_id)["main_revision"] == resized["result_revision"]
    reopened = Engine(tmp_path)
    assert reopened.workspace(workspace_id)["main_revision"] == resized["result_revision"]

    with pytest.raises(EngineError, match="different content"):
        engine.execute(next_request.model_copy(update={"operations": first.operations}))
    with pytest.raises(EngineError) as stale:
        engine.execute(
            request(
                workspace_id,
                result["result_revision"],
                "stale",
                next_request.operations[0].model_dump(),
            )
        )
    assert stale.value.code == "revision_conflict"


def test_invalid_input_does_not_advance_revision(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    workspace_id, revision_id = workspace["workspace_id"], workspace["result_revision"]
    invalid = request(
        workspace_id,
        revision_id,
        "bad",
        {
            "id": "box",
            "name": "geometry.box",
            "version": 1,
            "arguments": {"size": {"value": [-1, 10, 5], "unit": "mm"}},
        },
    )
    with pytest.raises(EngineError) as failure:
        engine.execute(invalid)
    assert failure.value.code == "invalid_input"
    assert engine.workspace(workspace_id)["main_revision"] == revision_id


def test_worker_failure_does_not_publish(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    workspace_id, revision_id = workspace["workspace_id"], workspace["result_revision"]

    def fail_worker(*_args: object) -> None:
        raise BackendFailure("worker crashed")

    monkeypatch.setattr("design_engine.application.create_box", fail_worker)
    attempt = request(
        workspace_id,
        revision_id,
        "failed-box",
        {
            "id": "box",
            "name": "geometry.box",
            "version": 1,
            "arguments": {"size": {"value": [20, 10, 5], "unit": "mm"}},
        },
    )
    with pytest.raises(EngineError) as failure:
        engine.execute(attempt)
    assert failure.value.code == "backend_failure"
    assert engine.workspace(workspace_id)["main_revision"] == revision_id
    assert not list((tmp_path / "artifacts").iterdir())


def test_http_preview_and_revision_identity(tmp_path: Path) -> None:
    with TestClient(build_app(tmp_path)) as client:
        workspace = client.post("/api/workspaces", json={"idempotency_key": "start"}).json()
        workspace_id, revision_id = workspace["workspace_id"], workspace["result_revision"]
        payload = request(
            workspace_id,
            revision_id,
            "box",
            {
                "id": "box",
                "name": "geometry.box",
                "version": 1,
                "arguments": {"size": {"value": [20, 10, 5], "unit": "mm"}},
            },
        ).model_dump(mode="json")
        result = client.post("/api/execute", json=payload).json()
        assert (
            client.get(f"/api/workspaces/{workspace_id}").json()["main_revision"]
            == result["result_revision"]
        )
        document = client.get(
            f"/api/workspaces/{workspace_id}/revisions/{result['result_revision']}"
        ).json()["document"]
        artifact_id = document["objects"][0]["preview_artifact_id"]
        preview = client.get(f"/api/workspaces/{workspace_id}/artifacts/{artifact_id}")
        assert preview.status_code == 200
        assert preview.content[:4] == b"glTF"
        assert client.get(f"/api/workspaces/wrong/artifacts/{artifact_id}").status_code == 404
