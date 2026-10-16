"""Real OpenCASCADE application integration; mandatory in the native CI job."""

import os
import sys
from pathlib import Path

import pytest
import trimesh
from fastapi.testclient import TestClient

from design_engine.api.server import build_app
from design_engine.application import Engine, EngineError
from design_engine.contracts import ExecuteRequest


def test_cad_box_step_and_viewer_preview(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    worker_python = Path(
        os.environ.get(
            "UGDE_OCC_PYTHON",
            str(repository / ".data" / "native-workers" / "opencascade" / "bin" / "python"),
        )
    )
    if not worker_python.is_file():
        if os.environ.get("UGDE_REQUIRE_OCC") == "1":
            pytest.fail("required OpenCASCADE worker Python is missing")
        pytest.skip("qualified OpenCASCADE worker environment is not installed")

    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    request = ExecuteRequest.model_validate(
        {
            "workspace_id": workspace["workspace_id"],
            "source_revision": workspace["result_revision"],
            "target_pointer": "main",
            "expected_revision": workspace["result_revision"],
            "idempotency_key": "cad-box",
            "operations": [
                {
                    "id": "box",
                    "name": "geometry.cad_box",
                    "version": 1,
                    "arguments": {"size": {"value": [20, 10, 5], "unit": "mm"}},
                }
            ],
        }
    )
    result = engine.execute(request)
    output = result["outputs"]["box"]
    measurements = output["measurements"]
    assert measurements["volume_mm3"] == pytest.approx(1000, abs=1e-6)
    assert measurements["bounds_mm"][0] == pytest.approx([0, 0, 0], abs=1e-6)
    assert measurements["bounds_mm"][1] == pytest.approx([20, 10, 5], abs=1e-6)
    assert measurements["backend"] == "opencascade"

    workspace_id = workspace["workspace_id"]
    native = engine.artifact(workspace_id, output["native_artifact_id"])
    assert native.suffix == ".step"
    assert native.stat().st_size > 0
    assert engine.artifact_media_type(workspace_id, output["native_artifact_id"]) == "model/step"
    with TestClient(build_app(tmp_path)) as client:
        capabilities = client.get("/api/capabilities").json()
        assert capabilities["geometry.cad_box"]["status"] == "verified"
        assert capabilities["geometry.cad_box"]["backend"] == "opencascade"
        downloaded_step = client.get(
            f"/api/workspaces/{workspace_id}/artifacts/{output['native_artifact_id']}"
        )
        assert downloaded_step.status_code == 200
        assert downloaded_step.headers["content-type"] == "model/step"
        assert downloaded_step.content == native.read_bytes()
    preview_path = engine.artifact(workspace_id, output["artifact_id"])
    preview = trimesh.load(preview_path, force="mesh")
    assert preview.extents == pytest.approx([0.02, 0.01, 0.005], abs=1e-6)

    document = engine.revision(workspace_id, result["result_revision"])["document"]
    object_record = document["objects"][0]
    assert object_record["representation"] == "opencascade_brep"
    assert object_record["native_artifact_id"] == output["native_artifact_id"]
    assert engine.execute(request) == result


def test_cad_box_rejects_invalid_dimensions_without_publishing(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    request = ExecuteRequest.model_validate(
        {
            "workspace_id": workspace["workspace_id"],
            "source_revision": workspace["result_revision"],
            "target_pointer": "main",
            "expected_revision": workspace["result_revision"],
            "idempotency_key": "invalid-cad-box",
            "operations": [
                {
                    "id": "box",
                    "name": "geometry.cad_box",
                    "version": 1,
                    "arguments": {"size": {"value": [20, 0, 5], "unit": "mm"}},
                }
            ],
        }
    )
    with pytest.raises(EngineError) as failure:
        engine.execute(request)
    assert failure.value.code == "invalid_input"
    assert (
        engine.workspace(workspace["workspace_id"])["main_revision"] == workspace["result_revision"]
    )
    assert not list((tmp_path / "artifacts").iterdir())


def test_cad_box_worker_failure_does_not_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    failed_worker = tmp_path / "failed-occ-worker"
    failed_worker.write_text(f"#!{sys.executable}\nraise SystemExit(9)\n", encoding="utf-8")
    failed_worker.chmod(0o755)
    monkeypatch.setenv("UGDE_OCC_PYTHON", str(failed_worker))
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    request = ExecuteRequest.model_validate(
        {
            "workspace_id": workspace["workspace_id"],
            "source_revision": workspace["result_revision"],
            "target_pointer": "main",
            "expected_revision": workspace["result_revision"],
            "idempotency_key": "failed-cad-box",
            "operations": [
                {
                    "id": "box",
                    "name": "geometry.cad_box",
                    "version": 1,
                    "arguments": {"size": {"value": [20, 10, 5], "unit": "mm"}},
                }
            ],
        }
    )
    with pytest.raises(EngineError) as failure:
        engine.execute(request)
    assert failure.value.code == "backend_failure"
    assert (
        engine.workspace(workspace["workspace_id"])["main_revision"] == workspace["result_revision"]
    )
    assert not list((tmp_path / "artifacts").iterdir())


@pytest.mark.parametrize(
    ("operation_name", "arguments", "volume_mm3", "bounds_mm"),
    [
        (
            "geometry.cad_sphere",
            {"radius": 10, "unit": "mm"},
            4 * 3.141592653589793 * 10**3 / 3,
            [[-10, -10, -10], [10, 10, 10]],
        ),
        (
            "geometry.cad_cylinder",
            {"radius": 10, "height": 20, "unit": "mm"},
            3.141592653589793 * 10**2 * 20,
            [[-10, -10, 0], [10, 10, 20]],
        ),
    ],
)
def test_cad_round_primitives_have_analytic_native_measurements(
    tmp_path: Path,
    operation_name: str,
    arguments: dict[str, object],
    volume_mm3: float,
    bounds_mm: list[list[float]],
) -> None:
    repository = Path(__file__).resolve().parents[1]
    worker_python = Path(
        os.environ.get(
            "UGDE_OCC_PYTHON",
            str(repository / ".data" / "native-workers" / "opencascade" / "bin" / "python"),
        )
    )
    if not worker_python.is_file():
        if os.environ.get("UGDE_REQUIRE_OCC") == "1":
            pytest.fail("required OpenCASCADE worker Python is missing")
        pytest.skip("qualified OpenCASCADE worker environment is not installed")

    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    request = ExecuteRequest.model_validate(
        {
            "workspace_id": workspace["workspace_id"],
            "source_revision": workspace["result_revision"],
            "target_pointer": "main",
            "expected_revision": workspace["result_revision"],
            "idempotency_key": "cad-round-primitive",
            "operations": [
                {
                    "id": "shape",
                    "name": operation_name,
                    "version": 1,
                    "arguments": arguments,
                }
            ],
        }
    )
    result = engine.execute(request)
    output = result["outputs"]["shape"]
    measurements = output["measurements"]
    assert measurements["volume_mm3"] == pytest.approx(volume_mm3, rel=1e-9, abs=1e-6)
    assert measurements["bounds_mm"][0] == pytest.approx(bounds_mm[0], abs=1e-6)
    assert measurements["bounds_mm"][1] == pytest.approx(bounds_mm[1], abs=1e-6)
    assert (
        engine.artifact(workspace["workspace_id"], output["native_artifact_id"]).stat().st_size > 0
    )
    preview = trimesh.load(
        engine.artifact(workspace["workspace_id"], output["artifact_id"]), force="mesh"
    )
    assert preview.extents == pytest.approx([0.02, 0.02, 0.02], abs=1e-6)
    with TestClient(build_app(tmp_path)) as client:
        capabilities = client.get("/api/capabilities").json()
    assert capabilities[operation_name]["status"] == "verified"
    assert capabilities[operation_name]["backend"] == "opencascade"
