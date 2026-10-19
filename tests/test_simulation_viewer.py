"""Native VTK presentation, retained time identity and revision safety."""

import json
import os
import zipfile

import numpy as np
import pytest
from fastapi.testclient import TestClient
from test_inspection import vtk_available  # noqa: F401

from design_engine.adapters import result_view
from design_engine.api.server import build_app
from design_engine.application import Engine, EngineError

pytestmark = pytest.mark.usefixtures("vtk_available")


def field_file(path, temperature=310):
    pv = pytest.importorskip("pyvista")
    grid = pv.UnstructuredGrid(
        np.array([4, 0, 1, 2, 3]),
        np.array([10], dtype=np.uint8),
        np.array([[0, 0, 0], [0.01, 0, 0], [0, 0.02, 0], [0, 0, 0.03]]),
    )
    grid.point_data["NDTEMP"] = np.full(4, temperature, dtype=float)
    grid.point_data["DISP"] = np.tile([0.001, 0, 0], (4, 1))
    grid.save(path)
    return path


def publish(engine, workspace, revision, artifacts, measurements=None):
    result = {
        "status": "succeeded",
        "workspace_id": workspace,
        "source_revision": revision,
        "execution_id": "exec_testfields",
        "outputs": {
            "solve": {
                "object_id": "part",
                "measurements": measurements
                or {"fields": {"NDTEMP": {"unit": "K", "components": 1}}},
            }
        },
    }
    return engine._commit_evidence(
        workspace, revision, "view-test", "digest", "solve", result, artifacts
    )


def test_native_surface_field_units_topology_and_revision_routes(tmp_path):
    engine = Engine(tmp_path / "data")
    created = engine.create_workspace("test")
    workspace, revision = created["workspace_id"], created["result_revision"]
    path = field_file(tmp_path / "results.vtu")
    publish(engine, workspace, revision, [("result_artifact_id", path, "application/vnd.vtk.vtu")])
    with TestClient(build_app(engine.root)) as client:
        base = f"/api/workspaces/{workspace}/revisions/{revision}/simulations"
        studies = client.get(base).json()
        assert studies["studies"][0]["fields"]["NDTEMP"]["unit"] == "K"
        response = client.get(base + "/exec_testfields/solve")
        assert response.status_code == 200
        surface = response.json()
        assert surface["coordinate_unit"] == "m"
        assert surface["source_revision"] == revision
        assert len(surface["triangles"]) == 12  # Four analytic tetrahedron faces.
        assert max(surface["positions"]) == pytest.approx(0.03)
        assert surface["fields"]["NDTEMP"]["values"] == [310] * 4
        assert surface["fields"]["DISP"]["components"] == 3
        assert client.get(base + "/exec_testfields/solve?frame=-1").status_code == 422
    other = engine.create_workspace("other")
    assert (
        engine.simulation_results(other["workspace_id"], other["result_revision"])["studies"] == []
    )
    with pytest.raises(EngineError, match="not found"):
        engine.simulation_frame(
            other["workspace_id"], other["result_revision"], "exec_testfields", "solve"
        )


def test_retained_increment_frames_use_native_times_and_archive_members(tmp_path):
    engine = Engine(tmp_path / "data")
    created = engine.create_workspace("test")
    wid, rev = created["workspace_id"], created["result_revision"]
    first = field_file(tmp_path / "first.vtu", 300)
    final = field_file(tmp_path / "final.vtu", 320)
    package = tmp_path / "package.zip"
    with zipfile.ZipFile(package, "w") as archive:
        archive.write(first, "increments/frame_00000.vtu")
        archive.write(final, "refinement/level_000/increments/frame_00000.vtu")
        archive.write(final, "increments/frame_00001.vtu")
    publish(
        engine,
        wid,
        rev,
        [
            ("result_artifact_id", final, "application/vnd.vtk.vtu"),
            ("package_artifact_id", package, "application/zip"),
        ],
        {
            "increment_field_history": [
                {"time": 0.1, "artifact": "increments/frame_00000.vtu"},
                {"time": 0.2, "artifact": "increments/frame_00001.vtu"},
            ]
        },
    )
    assert engine.simulation_results(wid, rev)["studies"][0]["frames"] == [
        {"time": 0.1},
        {"time": 0.2},
    ]
    frame = engine.simulation_frame(wid, rev, "exec_testfields", "solve", 0)
    assert frame["time"] == 0.1
    assert frame["fields"]["NDTEMP"]["values"] == [300] * 4
    with pytest.raises(ValueError, match="missing"):
        result_view.archive_surface(package, "../outside.vtu")


def test_live_native_frames_are_provisional_and_removed_when_session_ends(tmp_path):
    engine = Engine(tmp_path / "data")
    created = engine.create_workspace("test")
    wid, rev = created["workspace_id"], created["result_revision"]
    field_file(tmp_path / "live.vtu", 315)
    (tmp_path / "live.json").write_text(
        json.dumps({"time": 0.2, "version": 123, "fields": {"NDTEMP": {"unit": "K"}}})
    )
    root = engine.root / "simulation-live"
    root.mkdir()
    import time

    session = root / "exec_live.json"
    session.write_text(
        json.dumps(
            {
                "workspace_id": wid,
                "source_revision": rev,
                "execution_id": "exec_live",
                "operation_id": "solve",
                "object_id": "part",
                "directory": str(tmp_path),
                "pid": os.getpid(),
                "created": time.time(),
            }
        )
    )
    listed = engine.simulation_results(wid, rev)["studies"][0]
    assert listed["measurements"]["provisional"] is True
    assert listed["measurements"]["preview_version"] == 123
    value = engine.simulation_frame(wid, rev, "exec_live", "solve")
    assert value["provisional"] is True
    assert value["fields"]["NDTEMP"]["values"] == [315] * 4
    session.unlink()
    assert engine.simulation_results(wid, rev)["studies"] == []
    with pytest.raises(EngineError):
        engine.simulation_frame(wid, rev, "exec_live", "solve")


def test_cancelled_or_superseded_attempt_cannot_publish_a_live_preview(tmp_path):
    import time

    from design_engine.adapters.job_store import JobStore

    engine = Engine(tmp_path / "data")
    created = engine.create_workspace("test")
    wid, rev = created["workspace_id"], created["result_revision"]
    store = JobStore(engine.database)
    job, _ = store.create(
        {"workspace_id": wid, "source_revision": rev, "idempotency_key": "live-job"}, "digest"
    )
    token, _ = store.claim(wid, job["job_id"])
    root = engine.root / "simulation-live"
    root.mkdir()
    session = root / "exec_live.json"
    session.write_text(
        json.dumps(
            {
                "workspace_id": wid,
                "source_revision": rev,
                "execution_id": "exec_live",
                "operation_id": "solve",
                "object_id": "part",
                "directory": str(tmp_path),
                "pid": os.getpid(),
                "created": time.time(),
                "job": [job["job_id"], token],
            }
        )
    )
    assert engine.simulation_results(wid, rev)["studies"]
    with store.connect() as connection:
        connection.execute(
            "UPDATE analysis_jobs SET updated_at=updated_at-241 WHERE id=?", (job["job_id"],)
        )
    assert engine.simulation_results(wid, rev)["studies"] == []
    with store.connect() as connection:
        connection.execute(
            "UPDATE analysis_jobs SET updated_at=? WHERE id=?", (time.time(), job["job_id"])
        )
    store.cancel(wid, job["job_id"])
    assert engine.simulation_results(wid, rev)["studies"] == []
