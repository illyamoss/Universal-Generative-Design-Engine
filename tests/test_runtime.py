"""Readiness failures must not be confused with numerical qualification."""

from fastapi.testclient import TestClient
from kombu.exceptions import OperationalError

from design_engine.adapters import runtime
from design_engine.api.server import build_app


def test_broker_disappearing_during_worker_probe_reports_unready(monkeypatch):
    monkeypatch.setattr(runtime, "analysis_runtime", lambda: {"ready": True})
    monkeypatch.setattr(runtime, "broker_ready", lambda: True)

    def unavailable(_url):
        raise OperationalError("broker stopped after ping")

    monkeypatch.setattr("design_engine.adapters.queue.build_queue", unavailable)
    result = runtime.status()
    assert result["analysis_workers"] == []
    assert result["queued_analysis_ready"] is False


def test_explicit_missing_docker_is_reported_without_falling_back(monkeypatch):
    monkeypatch.setenv("UGDE_DOCKER", "/missing/ugde-docker")
    report = runtime.analysis_runtime()
    assert report["ready"] is False
    assert report["docker_executable"] is None
    assert "Docker CLI unavailable" in report["reason"]


def test_docker_discovery_does_not_depend_on_gui_process_path(monkeypatch):
    monkeypatch.delenv("UGDE_DOCKER", raising=False)
    original = runtime.docker_executable()
    monkeypatch.setenv("PATH", "")
    if original in (
        "/usr/local/bin/docker",
        "/opt/homebrew/bin/docker",
        "/Applications/Docker.app/Contents/Resources/bin/docker",
    ):
        assert runtime.docker_executable() is not None


def test_runtime_http_reports_readiness_separately_from_qualification(tmp_path, monkeypatch):
    expected = {
        "analysis": {"ready": False, "reason": "missing solver image"},
        "broker_ready": False,
        "analysis_workers": [],
        "queued_analysis_ready": False,
    }
    monkeypatch.setattr("design_engine.api.server.runtime_status", lambda: expected)
    with TestClient(build_app(tmp_path)) as client:
        assert client.get("/api/runtime").json() == expected
        capabilities = client.get("/api/capabilities").json()
        assert capabilities["analysis.fluid_internal"]["status"] == "verified"
        assert capabilities["analysis.fluid_internal"]["runtime_readiness"] == expected
