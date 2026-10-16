"""Behavioral fixtures for the first real Manifold-backed slice."""

import sys
import tempfile
from pathlib import Path

import pytest
import trimesh
from fastapi.testclient import TestClient

from design_engine.adapters import manifold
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


@pytest.mark.parametrize(
    ("operation", "analytic_volume", "expected_extents", "relative_tolerance"),
    [
        (
            {
                "id": "sphere",
                "name": "geometry.sphere",
                "version": 1,
                "arguments": {"radius": 10, "unit": "mm"},
            },
            4 * 3.141592653589793 * 10**3 / 3,
            [0.02, 0.02, 0.02],
            0.02,
        ),
        (
            {
                "id": "cylinder",
                "name": "geometry.cylinder",
                "version": 1,
                "arguments": {"radius": 10, "height": 20, "unit": "mm"},
            },
            3.141592653589793 * 10**2 * 20,
            [0.02, 0.02, 0.02],
            0.01,
        ),
    ],
)
def test_native_sphere_and_cylinder(
    tmp_path: Path,
    operation: dict[str, object],
    analytic_volume: float,
    expected_extents: list[float],
    relative_tolerance: float,
) -> None:
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    workspace_id, revision_id = workspace["workspace_id"], workspace["result_revision"]
    result = engine.execute(request(workspace_id, revision_id, "primitive", operation))
    measurements = result["outputs"][operation["id"]]["measurements"]
    assert measurements["volume_mm3"] == pytest.approx(analytic_volume, rel=relative_tolerance)
    assert measurements["backend"] == "manifold3d"
    document = engine.revision(workspace_id, result["result_revision"])["document"]
    artifact_id = document["objects"][0]["preview_artifact_id"]
    artifact = engine.artifact(workspace_id, artifact_id)
    preview = trimesh.load(artifact, force="mesh")
    assert preview.extents == pytest.approx(expected_extents)
    with TestClient(build_app(tmp_path / "capability")) as client:
        capability = client.get("/api/capabilities").json()[operation["name"]]
    assert capability["status"] == "verified"
    assert "unit" in capability["input_schema"]["properties"]


def test_invalid_sphere_does_not_publish(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    workspace_id, revision_id = workspace["workspace_id"], workspace["result_revision"]
    invalid = request(
        workspace_id,
        revision_id,
        "bad-sphere",
        {
            "id": "sphere",
            "name": "geometry.sphere",
            "version": 1,
            "arguments": {"radius": 0, "unit": "mm"},
        },
    )
    with pytest.raises(EngineError) as failure:
        engine.execute(invalid)
    assert failure.value.code == "invalid_input"
    assert engine.workspace(workspace_id)["main_revision"] == revision_id
    assert not list((tmp_path / "artifacts").iterdir())


def test_killed_worker_cleans_staging_and_retries_after_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    workspace_id, revision_id = workspace["workspace_id"], workspace["result_revision"]
    attempt = request(
        workspace_id,
        revision_id,
        "recover-after-kill",
        {
            "id": "box",
            "name": "geometry.box",
            "version": 1,
            "arguments": {"size": {"value": [20, 10, 5], "unit": "mm"}},
        },
    )

    actual_python = sys.executable
    staging_root = tmp_path / "staging"
    staging_root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(staging_root))
    crash_worker = tmp_path / "crash-worker"
    crash_worker.write_text(
        f"#!{actual_python}\n"
        "import json, os, signal, sys\n"
        "request = json.load(sys.stdin)\n"
        "with open(request['output_path'], 'wb') as preview:\n"
        "    preview.write(b'partial preview')\n"
        "os.kill(os.getpid(), signal.SIGKILL)\n",
        encoding="utf-8",
    )
    crash_worker.chmod(0o755)
    monkeypatch.setattr(manifold.sys, "executable", str(crash_worker))
    with pytest.raises(EngineError) as failure:
        engine.execute(attempt)
    assert failure.value.code == "backend_failure"
    assert "exited with code -9" in str(failure.value)
    assert engine.workspace(workspace_id)["main_revision"] == revision_id
    assert not list((tmp_path / "artifacts").iterdir())
    assert not list(staging_root.iterdir())

    monkeypatch.setattr(manifold.sys, "executable", actual_python)
    restarted = Engine(tmp_path)
    result = restarted.execute(attempt)
    assert result["status"] == "succeeded"
    assert restarted.workspace(workspace_id)["main_revision"] == result["result_revision"]
    artifact_id = result["outputs"]["box"]["artifact_id"]
    assert restarted.artifact(workspace_id, artifact_id).read_bytes()[:4] == b"glTF"
    assert len(list((tmp_path / "artifacts").glob("*.glb"))) == 1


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
