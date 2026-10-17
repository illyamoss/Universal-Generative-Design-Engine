"""Durable publication races and real Redis/Celery analysis lifecycle qualification."""

import importlib.util
import os
import sqlite3
import subprocess
import sys
import time
import uuid

import pytest
import test_analysis
from test_analysis import arguments, request, structural
from test_cad_import import native_python  # noqa: F401
from test_inspection import box
from test_mesh_fields import start

from design_engine.adapters import queue
from design_engine.adapters.job_store import JobBusy, JobStore, JobStoreError
from design_engine.application import EngineError
from design_engine.jobs import AnalysisJobs

qualified_analysis = test_analysis.qualified_analysis


def refinement_arguments(identity):
    return {
        **structural(identity),
        "verification": {
            "mesh_sizes_mm": [5, 3.5, 2.5],
            "quantities": [{"name": "stress", "field": "STRESS", "unit": "Pa"}],
        },
    }


def stored_job(tmp_path):
    engine, workspace, revision = start(tmp_path)
    payload = request(workspace, revision, "mesh.generate", arguments("placeholder")).model_dump(
        mode="json"
    )
    store = JobStore(engine.database)
    job, created = store.create(payload, "digest")
    assert created
    return engine, store, workspace, revision, job


def expire(store, identity):
    with store.connect() as connection:
        connection.execute(
            "UPDATE analysis_jobs SET updated_at=updated_at-241 WHERE id=?", (identity,)
        )


def test_cancel_wins_publication_race_and_leaves_no_artifacts(tmp_path):
    engine, store, workspace, revision, job = stored_job(tmp_path)
    token, _ = store.claim(workspace, job["job_id"])
    assert store.cancel(workspace, job["job_id"])["state"] == "cancelled"
    file = tmp_path / "result.json"
    file.write_text('{"fixture":"evidence"}')
    result = {"status": "succeeded", "outputs": {"result": {}}}
    with pytest.raises(EngineError, match="no longer owns"):
        engine._commit_evidence(
            workspace,
            revision,
            "publication",
            "digest",
            "result",
            result,
            [("artifact_id", file, "application/json")],
            job=(job["job_id"], token),
        )
    with store.connect() as connection:
        assert connection.execute("SELECT count(*) FROM artifacts").fetchone()[0] == 0
    assert store.claim(workspace, job["job_id"]) is None


def test_stale_attempt_cannot_publish_after_reclaim(tmp_path):
    engine, store, workspace, revision, job = stored_job(tmp_path)
    old, _ = store.claim(workspace, job["job_id"])
    with pytest.raises(JobBusy):
        store.claim(workspace, job["job_id"])
    expire(store, job["job_id"])
    new, _ = store.claim(workspace, job["job_id"])
    assert new != old
    result = {"status": "succeeded", "outputs": {"result": {}}}
    with pytest.raises(EngineError, match="no longer owns"):
        engine._commit_evidence(
            workspace,
            revision,
            "publication",
            "digest",
            "result",
            result,
            [],
            job=(job["job_id"], old),
        )
    engine._commit_evidence(
        workspace, revision, "publication", "digest", "result", result, [], job=(job["job_id"], new)
    )
    terminal = store.get(workspace, job["job_id"])
    assert terminal["state"] == "succeeded" and terminal["attempts"] == 2
    assert terminal["result"] == result
    assert store.cancel(workspace, job["job_id"])["state"] == "succeeded"


def test_job_budget_submission_conflicts_and_workspace_scope(tmp_path):
    _, store, workspace, revision, job = stored_job(tmp_path)
    payload = request(workspace, revision, "mesh.generate", arguments("placeholder")).model_dump(
        mode="json"
    )
    assert store.create(payload, "digest")[0]["job_id"] == job["job_id"]
    with pytest.raises(JobStoreError, match="different request"):
        store.create(payload, "changed")
    with pytest.raises(JobStoreError):
        store.get("other", job["job_id"])
    for _ in range(3):
        assert store.claim(workspace, job["job_id"])
        expire(store, job["job_id"])
    assert store.claim(workspace, job["job_id"]) is None
    assert store.get(workspace, job["job_id"])["state"] == "failed"
    with pytest.raises(JobStoreError, match="retry budget"):
        store.retry(workspace, job["job_id"])


@pytest.fixture(scope="session")
def redis_broker(qualified_analysis):
    if importlib.util.find_spec("redis") is None:
        if os.environ.get("UGDE_REQUIRE_JOBS") == "1":
            pytest.fail("Required Celery/Redis environment is missing")
        pytest.skip("Install the engineering environment to qualify queued jobs")
    import redis

    name = "ugde-redis-test-" + uuid.uuid4().hex
    image = "redis:7.2@sha256:46f15cf64fdef63e483dcda99e74e3d51c017b1175547b6bb874152ee2391aad"
    process = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "-d",
            "--pull",
            "never",
            "--name",
            name,
            "-p",
            "127.0.0.1::6379",
            image,
            "redis-server",
            "--save",
            "",
            "--appendonly",
            "no",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if process.returncode:
        if os.environ.get("UGDE_REQUIRE_JOBS") == "1":
            pytest.fail(process.stderr)
        pytest.skip("Pinned Redis server is unavailable")
    try:
        address = subprocess.check_output(
            ["docker", "port", name, "6379/tcp"], text=True, timeout=10
        ).strip()
        url = "redis://" + address + "/0"
        client = redis.Redis.from_url(url)
        deadline = time.monotonic() + 10
        while True:
            try:
                if client.ping():
                    break
            except redis.ConnectionError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.1)
        yield url
        client.close()
    finally:
        subprocess.run(
            ["docker", "rm", "--force", name], capture_output=True, timeout=15, check=False
        )


@pytest.fixture
def celery_worker(tmp_path, redis_broker):
    import redis

    client = redis.Redis.from_url(redis_broker)
    client.flushdb()  # The session-owned test broker is isolated from user data.
    client.close()
    root = tmp_path / "workspace"
    engine, workspace, revision = start(root)
    hostname = "ugde-test-" + uuid.uuid4().hex + "@qualification"
    environment = {**os.environ, "UGDE_DATA_DIR": str(root), "UGDE_BROKER_URL": redis_broker}
    log = tmp_path / "celery.log"
    with log.open("w") as output:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "celery",
                "-A",
                "design_engine.workers.analysis_tasks:app",
                "worker",
                "--pool=solo",
                "--concurrency=1",
                "--loglevel=WARNING",
                "--without-gossip",
                "--without-mingle",
                "--without-heartbeat",
                "--hostname",
                hostname,
            ],
            env=environment,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        app = queue.build_queue(redis_broker)
        try:
            deadline = time.monotonic() + 20
            while not app.control.ping(destination=[hostname], timeout=0.5):
                assert process.poll() is None, log.read_text()
                assert time.monotonic() < deadline, log.read_text()
            yield engine, workspace, revision, AnalysisJobs(engine, redis_broker), process, log
        finally:
            app.close()
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def terminal(jobs, workspace, identity, timeout=40):
    deadline = time.monotonic() + timeout
    while True:
        job = jobs.store.get(workspace, identity)
        if job["state"] in {"succeeded", "failed", "cancelled"}:
            return job
        assert time.monotonic() < deadline, job
        time.sleep(0.05)


@pytest.mark.usefixtures("native_python")
def test_real_broker_worker_replay_and_duplicate_delivery(celery_worker):
    engine, workspace, revision, jobs, _, log = celery_worker
    made = box(engine, workspace, revision, "bar", [100, 10, 10])
    identity = made["outputs"]["bar"]["object_id"]
    req = request(
        workspace, made["result_revision"], "analysis.structural", refinement_arguments(identity)
    )
    job = jobs.submit(req)
    assert jobs.submit(req)["job_id"] == job["job_id"]
    done = terminal(jobs, workspace, job["job_id"])
    assert done["state"] == "succeeded", (done, log.read_text())
    assert done["result"]["source_revision"] == made["result_revision"]
    assert done["result"]["outputs"]["result"]["measurements"]["solution_adequacy"] == "pass"
    queue.publish(jobs.broker_url, workspace, job["job_id"])
    time.sleep(0.5)
    assert jobs.store.get(workspace, job["job_id"])["attempts"] == 1
    with sqlite3.connect(engine.database) as connection:
        assert (
            connection.execute(
                "SELECT count(*) FROM executions WHERE idempotency_key LIKE 'analysis:%'"
            ).fetchone()[0]
            == 1
        )


@pytest.mark.usefixtures("native_python")
def test_running_cancellation_stops_native_container(celery_worker):
    engine, workspace, revision, jobs, _, log = celery_worker
    made = box(engine, workspace, revision, "bar", [100, 10, 10])
    identity = made["outputs"]["bar"]["object_id"]
    job = jobs.submit(
        request(
            workspace, made["result_revision"], "analysis.structural", structural(identity, 0.5)
        )
    )
    deadline = time.monotonic() + 15
    container = ""
    while not container:
        container = subprocess.check_output(
            ["docker", "ps", "-q", "--filter", "label=ugde.job_id=" + job["job_id"]],
            text=True,
            timeout=5,
        ).strip()
        assert time.monotonic() < deadline, (
            jobs.store.get(workspace, job["job_id"]),
            log.read_text(),
        )
        time.sleep(0.05)
    assert jobs.store.cancel(workspace, job["job_id"])["state"] == "cancelled"
    deadline = time.monotonic() + 10
    while subprocess.check_output(
        ["docker", "ps", "-q", "--filter", "label=ugde.job_id=" + job["job_id"]],
        text=True,
        timeout=5,
    ).strip():
        assert time.monotonic() < deadline, log.read_text()
        time.sleep(0.1)
    assert jobs.store.get(workspace, job["job_id"])["state"] == "cancelled"
    with sqlite3.connect(engine.database) as connection:
        assert (
            connection.execute(
                "SELECT count(*) FROM executions WHERE idempotency_key LIKE 'analysis:%'"
            ).fetchone()[0]
            == 0
        )


@pytest.mark.usefixtures("native_python")
def test_real_broker_failure_can_be_retried(celery_worker):
    engine, workspace, revision, jobs, _, log = celery_worker
    made = box(engine, workspace, revision, "bar", [100, 10, 10])
    identity = made["outputs"]["bar"]["object_id"]
    req = request(workspace, made["result_revision"], "mesh.generate", arguments(identity))
    broken = AnalysisJobs(engine, "redis://127.0.0.1:1/0")
    failed = broken.submit(req)
    assert failed["state"] == "failed", failed
    assert failed["attempts"] == 0
    assert failed["result"]["error"]["code"] == "broker_failure"
    jobs.retry(workspace, failed["job_id"])
    recovered = terminal(jobs, workspace, failed["job_id"])
    assert recovered["state"] == "succeeded", (recovered, log.read_text())
    assert recovered["attempts"] == 1


@pytest.mark.usefixtures("native_python")
def test_queued_cancellation_never_starts_native_work(tmp_path, redis_broker):
    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "bar", [100, 10, 10])
    jobs = AnalysisJobs(engine, redis_broker)
    req = request(
        workspace,
        made["result_revision"],
        "mesh.generate",
        arguments(made["outputs"]["bar"]["object_id"]),
    )
    job = jobs.submit(req)
    assert jobs.store.cancel(workspace, job["job_id"])["state"] == "cancelled"
    assert jobs.run(workspace, job["job_id"])["state"] == "cancelled"
    assert jobs.store.get(workspace, job["job_id"])["attempts"] == 0


@pytest.mark.usefixtures("native_python")
def test_worker_restart_reclaims_only_expired_attempt(celery_worker):
    engine, workspace, revision, jobs, process, log = celery_worker
    made = box(engine, workspace, revision, "bar", [100, 10, 10])
    job = jobs.submit(
        request(
            workspace,
            made["result_revision"],
            "mesh.generate",
            arguments(made["outputs"]["bar"]["object_id"], size=1),
        )
    )
    deadline = time.monotonic() + 15
    container = ""
    while not container:
        container = subprocess.check_output(
            ["docker", "ps", "-q", "--filter", "label=ugde.job_id=" + job["job_id"]],
            text=True,
            timeout=5,
        ).strip()
        assert time.monotonic() < deadline, log.read_text()
        time.sleep(0.05)
    process.kill()  # Abruptly lose the real worker while native meshing is active.
    process.wait(timeout=5)
    assert jobs.store.get(workspace, job["job_id"])["state"] == "running"
    # Advance the bounded recovery lease, then replay delivery through the actual broker.
    expire(jobs.store, job["job_id"])
    queue.publish(jobs.broker_url, workspace, job["job_id"])
    hostname = "ugde-restarted-" + uuid.uuid4().hex + "@qualification"
    environment = {
        **os.environ,
        "UGDE_DATA_DIR": str(engine.root),
        "UGDE_BROKER_URL": jobs.broker_url,
    }
    with log.open("a") as output:
        restarted = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "celery",
                "-A",
                "design_engine.workers.analysis_tasks:app",
                "worker",
                "--pool=solo",
                "--concurrency=1",
                "--loglevel=WARNING",
                "--without-gossip",
                "--without-mingle",
                "--without-heartbeat",
                "--hostname",
                hostname,
            ],
            env=environment,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            recovered = terminal(jobs, workspace, job["job_id"])
            assert recovered["state"] == "succeeded", (recovered, log.read_text())
            assert recovered["attempts"] == 2
            assert not jobs.store.get(workspace, job["job_id"])["lease_expired"]
        finally:
            restarted.terminate()
            try:
                restarted.wait(timeout=10)
            except subprocess.TimeoutExpired:
                restarted.kill()
                restarted.wait(timeout=5)


@pytest.mark.usefixtures("native_python")
def test_job_http_submission_status_and_scope(celery_worker, monkeypatch):
    from fastapi.testclient import TestClient

    from design_engine.api.server import build_app

    engine, workspace, revision, jobs, _, _ = celery_worker
    made = box(engine, workspace, revision, "bar", [100, 10, 10])
    req = request(
        workspace,
        made["result_revision"],
        "mesh.generate",
        arguments(made["outputs"]["bar"]["object_id"]),
    )
    monkeypatch.setenv("UGDE_BROKER_URL", jobs.broker_url)
    with TestClient(build_app(engine.root)) as client:
        posted = client.post("/api/jobs", json=req.model_dump(mode="json"))
        assert posted.status_code == 200, posted.text
        identity = posted.json()["job_id"]
        assert (
            client.get(f"/api/jobs/{identity}", params={"workspace_id": workspace}).status_code
            == 200
        )
        assert (
            client.get(f"/api/jobs/{identity}", params={"workspace_id": "other"}).status_code == 404
        )
        assert (
            client.post("/api/jobs", json=req.model_dump(mode="json")).json()["job_id"] == identity
        )
    assert terminal(jobs, workspace, identity)["state"] == "succeeded"


@pytest.mark.usefixtures("native_python")
def test_original_async_simulation_alias_uses_real_mcp_and_queue(celery_worker, monkeypatch):
    from fastapi.testclient import TestClient
    from mcp.types import LATEST_PROTOCOL_VERSION

    from design_engine.api.server import build_app

    engine, workspace, revision, jobs, _, log = celery_worker
    made = box(engine, workspace, revision, "bar", [100, 10, 10])
    req = request(
        workspace,
        made["result_revision"],
        "analysis.structural",
        refinement_arguments(made["outputs"]["bar"]["object_id"]),
    )
    monkeypatch.setenv("UGDE_BROKER_URL", jobs.broker_url)
    with TestClient(build_app(engine.root), base_url="http://127.0.0.1:8000") as client:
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
                    "clientInfo": {"name": "queued-analysis-test", "version": "1"},
                },
            },
        )
        headers["Mcp-Session-Id"] = handshake.headers["mcp-session-id"]
        headers["Mcp-Protocol-Version"] = handshake.json()["result"]["protocolVersion"]
        client.post(
            "/mcp/", headers=headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"}
        )
        posted = client.post(
            "/mcp/",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "engine_run_async_simulation",
                    "arguments": {"request": req.model_dump(mode="json")},
                },
            },
        )
        job = posted.json()["result"]["structuredContent"]
        done = terminal(jobs, workspace, job["job_id"])
        assert done["state"] == "succeeded", (done, log.read_text())
        assert done["result"]["outputs"]["result"]["measurements"]["mesh_adequacy"] == "pass"
        status = client.post(
            "/mcp/",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "engine_get_job",
                    "arguments": {"workspace_id": workspace, "job_id": job["job_id"]},
                },
            },
        )
        assert status.json()["result"]["structuredContent"]["result"] == done["result"]


def test_live_refinement_polling_renews_lease_but_stale_and_cancelled_attempts_do_not(tmp_path):
    _, store, workspace, _, job = stored_job(tmp_path)
    identity = job["job_id"]
    token, _ = store.claim(workspace, identity)
    expire(store, identity)
    assert store.get(workspace, identity)["lease_expired"]
    assert not store.stopped(workspace, identity, token)
    assert not store.get(workspace, identity)["lease_expired"]
    expire(store, identity)
    new, _ = store.claim(workspace, identity)
    before = store.get(workspace, identity)["updated_at"]
    assert store.stopped(workspace, identity, token)
    assert store.get(workspace, identity)["updated_at"] == before
    store.cancel(workspace, identity)
    before = store.get(workspace, identity)["updated_at"]
    assert store.stopped(workspace, identity, new)
    assert store.get(workspace, identity)["updated_at"] == before
