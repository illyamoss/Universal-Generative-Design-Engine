"""Alternative pointers preserve immutable designs and compare recorded evidence."""

import copy
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp.types import LATEST_PROTOCOL_VERSION
from pydantic import ValidationError
from test_composition import mutation, occ_worker  # noqa: F401
from test_parameters import counts, plate_design

import design_engine.application as application
from design_engine.api.server import build_app
from design_engine.application import Engine, EngineError
from design_engine.comparison import compare_documents
from design_engine.contracts import CompareRevisionsRequest, ExecuteRequest


def action(
    wid: str, revision: str, key: str, name: str, args: dict[str, Any], pointer: str = "main"
) -> ExecuteRequest:
    return mutation(wid, revision, key, name, args).model_copy(update={"target_pointer": pointer})


def box(engine: Engine) -> tuple[str, str, str]:
    ws = engine.create_workspace("start")
    result = engine.execute(
        action(
            ws["workspace_id"],
            ws["result_revision"],
            "box",
            "geometry.box",
            {"size": {"value": [20, 10, 5], "unit": "mm"}},
        )
    )
    return ws["workspace_id"], result["result_revision"], result["outputs"]["box"]["object_id"]


def test_fork_edit_compare_promote_restore_and_replay(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid, original, oid = box(engine)
    document = engine.revision(wid, original)["document"]
    assets = {path: path.read_bytes() for path in (tmp_path / "artifacts").iterdir()}
    before = counts(engine)
    fork = action(wid, original, "fork", "revision.fork", {"pointer": "wide"})
    created = engine.execute(fork)
    assert "result_revision" not in created
    assert created["outputs"]["fork"] == {"pointer": "wide", "revision_id": original}
    assert counts(engine) == (before[0], before[1], before[2] + 1)
    assert set((tmp_path / "artifacts").iterdir()) == set(assets)
    edited = engine.execute(
        action(
            wid,
            original,
            "widen",
            "document.set_width",
            {"object_id": oid, "width": 30, "unit": "mm"},
            "wide",
        )
    )
    wide = edited["result_revision"]
    assert engine.workspace(wid)["pointers"] == {"main": original, "wide": wide}
    assert engine.revision(wid, wide)["parent_id"] == original
    comparison = engine.compare_revisions(
        CompareRevisionsRequest(
            workspace_id=wid,
            left_revision=original,
            right_revision=wide,
            metrics=["volume_mm3", "bounds_mm", "solid_count"],
        )
    )
    metrics = comparison["objects"][0]["metrics"]
    assert metrics["volume_mm3"]["left"]["value"] == pytest.approx(1000)
    assert metrics["volume_mm3"]["right"]["value"] == pytest.approx(1500)
    assert metrics["volume_mm3"]["delta"] == pytest.approx(500)
    assert metrics["bounds_mm"]["delta"] == [[0, 0, 0], [10, 0, 0]]
    assert metrics["solid_count"]["status"] == "unavailable"
    assert "delta" not in metrics["solid_count"]
    promote = action(wid, original, "promote", "revision.promote", {"revision_id": wide})
    baseline = counts(engine)
    promoted = engine.execute(promote)
    assert engine.workspace(wid)["main_revision"] == wide
    assert counts(engine) == (baseline[0], baseline[1], baseline[2] + 1)
    restored = engine.execute(
        action(wid, wide, "restore", "revision.promote", {"revision_id": original})
    )
    assert restored["outputs"]["restore"]["revision_id"] == original
    reopened = Engine(tmp_path)
    assert reopened.execute(fork) == created
    assert reopened.execute(promote) == promoted
    assert reopened.workspace(wid)["pointers"] == {"main": original, "wide": wide}
    assert reopened.revision(wid, original)["document"] == document
    for path, data in assets.items():
        assert path.read_bytes() == data
    changed = promote.model_copy(
        update={
            "operations": [
                promote.operations[0].model_copy(update={"arguments": {"revision_id": original}})
            ]
        }
    )
    with pytest.raises(EngineError) as failure:
        reopened.execute(changed)
    assert failure.value.code == "idempotency_conflict"


def test_historical_fork_and_pointer_errors(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid, original, oid = box(engine)
    newer = engine.execute(
        action(
            wid,
            original,
            "width",
            "document.set_width",
            {"object_id": oid, "width": 30, "unit": "mm"},
        )
    )["result_revision"]
    historical = action(
        wid, original, "historical", "revision.fork", {"pointer": "old"}
    ).model_copy(update={"expected_revision": newer})
    engine.execute(historical)
    assert engine.workspace(wid)["pointers"]["old"] == original
    other = engine.create_workspace("other")
    saved = counts(engine)
    requests = [
        (action(wid, newer, "collision", "revision.fork", {"pointer": "old"}), "revision_conflict"),
        (
            action(wid, newer, "main-collision", "revision.fork", {"pointer": "main"}),
            "revision_conflict",
        ),
        (
            action(wid, original, "stale", "revision.promote", {"revision_id": original}),
            "revision_conflict",
        ),
        (
            action(
                wid, newer, "foreign", "revision.promote", {"revision_id": other["result_revision"]}
            ),
            "not_found",
        ),
        (
            action(wid, newer, "missing", "revision.promote", {"revision_id": "missing"}),
            "not_found",
        ),
        (
            action(
                wid,
                newer,
                "missing-pointer",
                "geometry.box",
                {"size": {"value": [1, 1, 1], "unit": "mm"}},
                "absent",
            ),
            "not_found",
        ),
        (action(wid, newer, "invalid", "revision.fork", {"pointer": "../escape"}), "invalid_input"),
        (
            action(wid, newer, "extra", "revision.promote", {"revision_id": original, "extra": 1}),
            "invalid_input",
        ),
        (
            historical.model_copy(
                update={
                    "idempotency_key": "mismatch",
                    "operations": [
                        historical.operations[0].model_copy(
                            update={
                                "name": "geometry.box",
                                "arguments": {"size": {"value": [1, 1, 1], "unit": "mm"}},
                            }
                        )
                    ],
                }
            ),
            "invalid_input",
        ),
        (
            historical.model_copy(
                update={
                    "source_revision": other["result_revision"],
                    "idempotency_key": "foreign-fork",
                }
            ),
            "not_found",
        ),
    ]
    for request, code in requests:
        with pytest.raises(EngineError) as failure:
            engine.execute(request)
        assert failure.value.code == code
        assert counts(engine) == saved
    for index in range(14):
        engine.execute(
            action(wid, newer, f"fork-{index}", "revision.fork", {"pointer": f"candidate-{index}"})
        )
    assert len(engine.workspace(wid)["pointers"]) == 16
    with pytest.raises(EngineError) as failure:
        engine.execute(action(wid, newer, "limit", "revision.fork", {"pointer": "overflow"}))
    assert failure.value.code == "resource_limit"


def test_migration_preserves_prior_installation(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid, revision, _ = box(engine)
    old = engine.revision(wid, revision)
    saved = counts(engine)
    # Remove exactly the new additive schema to reproduce the previous installation format.
    with sqlite3.connect(engine.database) as connection:
        connection.execute("DROP TABLE revision_pointers")
        connection.execute("PRAGMA user_version=0")
    reopened = Engine(tmp_path)
    assert reopened.revision(wid, revision) == old
    assert counts(reopened) == saved
    assert reopened.workspace(wid)["pointers"] == {"main": revision}
    with sqlite3.connect(engine.database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
    Engine(tmp_path)
    assert counts(reopened) == saved
    with sqlite3.connect(engine.database) as connection:
        connection.execute("PRAGMA user_version=2")
    with pytest.raises(RuntimeError, match="newer"):
        Engine(tmp_path)


@pytest.mark.usefixtures("occ_worker")
def test_native_parametric_alternative_rebuilds_only_selected_pointer(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    design = plate_design(engine)
    wid, original = design.workspace, design.revision
    old = engine.revision(wid, original)["document"]
    engine.execute(action(wid, original, "fork", "revision.fork", {"pointer": "wide"}))
    branch = engine.execute(
        action(
            wid,
            original,
            "widen",
            "document.set_parameter",
            {"name": "width", "definition": {"value": 60, "unit": "mm"}},
            "wide",
        )
    )["result_revision"]
    assert engine.workspace(wid)["pointers"] == {"main": original, "wide": branch}
    assert engine.revision(wid, original)["document"] == old
    doc = engine.revision(wid, branch)["document"]
    assert doc["parameters"]["center"]["value"] == 30
    assert doc["objects"][0] == old["objects"][0]
    assert [item["id"] for item in doc["objects"]] == [item["id"] for item in old["objects"]]
    comparison = engine.compare_revisions(
        CompareRevisionsRequest(
            workspace_id=wid,
            left_revision=original,
            right_revision=branch,
            object_ids=[old["objects"][1]["id"]],
            metrics=["volume_mm3", "bounds_mm", "solid_count"],
        )
    )
    metrics = comparison["objects"][0]["metrics"]
    assert metrics["volume_mm3"]["delta"] == pytest.approx(3000, abs=1e-6)
    assert metrics["solid_count"]["delta"] == 0
    assert metrics["bounds_mm"]["delta"][1] == pytest.approx([20, 0, 0], abs=1e-6)
    engine.execute(action(wid, original, "promote", "revision.promote", {"revision_id": branch}))
    assert Engine(tmp_path).workspace(wid)["main_revision"] == branch


def test_missing_and_incompatible_comparison_data() -> None:
    first = {
        "objects": [
            {
                "id": "part",
                "representation": "manifold_mesh",
                "measurements": {"volume_mm3": 1000, "bounds_mm": [[0, 0, 0], [20, 10, 5]]},
            },
            {"id": "removed", "representation": "manifold_mesh", "measurements": {"volume_mm3": 3}},
        ]
    }
    second = copy.deepcopy(first)
    second["objects"][0]["representation"] = "opencascade_brep"
    second["objects"][1]["id"] = "added"
    request = CompareRevisionsRequest(
        workspace_id="ws", left_revision="left", right_revision="right"
    )
    result = compare_documents(request, first, second)
    assert [item["status"] for item in result["objects"]] == [
        "incomparable",
        "only_left",
        "only_right",
    ]
    for obj in result["objects"]:
        assert "delta" not in obj["metrics"]["volume_mm3"]
    missing = compare_documents(
        request.model_copy(update={"object_ids": ["unknown"]}), first, second
    )
    assert missing["objects"][0]["status"] == "missing"
    assert missing["objects"][0]["metrics"]["volume_mm3"]["left"]["status"] == "unavailable"
    for metric in (float("nan"), float("inf"), True, "unknown"):
        invalid = {
            "objects": [
                {
                    "id": "part",
                    "representation": "manifold_mesh",
                    "measurements": {"volume_mm3": metric},
                }
            ]
        }
        assert (
            compare_documents(request, first, invalid)["objects"][0]["metrics"]["volume_mm3"][
                "status"
            ]
            == "unavailable"
        )


@pytest.mark.parametrize(
    "patch",
    [
        {"metrics": []},
        {"metrics": ["volume_mm3", "volume_mm3"]},
        {"metrics": ["stress"]},
        {"object_ids": []},
        {"object_ids": ["a", "a"]},
        {"object_ids": [""]},
        {"object_ids": [str(i) for i in range(129)]},
    ],
)
def test_comparison_selection_validation(patch: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        CompareRevisionsRequest.model_validate(
            {"workspace_id": "ws", "left_revision": "a", "right_revision": "b", **patch}
        )


@pytest.mark.parametrize("pointer", ["main", "wide"])
def test_native_publication_checks_only_the_selected_pointer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pointer: str
) -> None:
    engine = Engine(tmp_path)
    wid, original, oid = box(engine)
    engine.execute(action(wid, original, "fork", "revision.fork", {"pointer": "wide"}))
    newer = engine.execute(
        action(
            wid,
            original,
            "width",
            "document.set_width",
            {"object_id": oid, "width": 30, "unit": "mm"},
        )
    )["result_revision"]
    source = newer if pointer == "main" else original
    native = application.create_primitive
    saved = counts(engine)

    def race(*args: Any) -> dict[str, Any]:
        measurements = native(*args)
        Engine(tmp_path).execute(
            action(
                wid, newer, "concurrent-promotion", "revision.promote", {"revision_id": original}
            )
        )
        return measurements

    monkeypatch.setattr(application, "create_primitive", race)
    request = action(
        wid,
        source,
        "pending",
        "geometry.box",
        {"size": {"value": [2, 3, 4], "unit": "mm"}},
        pointer,
    )
    if pointer == "main":
        with pytest.raises(EngineError) as failure:
            engine.execute(request)
        assert failure.value.code == "revision_conflict"
        assert counts(engine) == (saved[0], saved[1], saved[2] + 1)
    else:
        result = engine.execute(request)
        assert engine.workspace(wid)["pointers"]["wide"] == result["result_revision"]
        assert engine.revision(wid, result["result_revision"])["parent_id"] == original
    assert engine.workspace(wid)["main_revision"] == original


def test_fork_rechecks_guard_at_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = Engine(tmp_path)
    wid, original, oid = box(engine)
    newer = engine.execute(
        action(
            wid,
            original,
            "width",
            "document.set_width",
            {"object_id": oid, "width": 30, "unit": "mm"},
        )
    )["result_revision"]
    native_action = engine._revision_action

    def race(request: ExecuteRequest, digest: str) -> dict[str, Any]:
        Engine(tmp_path).execute(
            action(
                wid, newer, "concurrent-promotion", "revision.promote", {"revision_id": original}
            )
        )
        return native_action(request, digest)

    monkeypatch.setattr(engine, "_revision_action", race)
    with pytest.raises(EngineError) as failure:
        engine.execute(action(wid, newer, "fork", "revision.fork", {"pointer": "wide"}))
    assert failure.value.code == "revision_conflict"
    assert engine.workspace(wid)["pointers"] == {"main": original}


def test_mcp_and_http_alternative_lifecycle(tmp_path: Path) -> None:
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
                    "clientInfo": {"name": "alternative-tests", "version": "1"},
                },
            },
        )
        assert initialized.status_code == 200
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
            result = response.json()["result"]
            assert not result.get("isError", False)
            return result["structuredContent"]

        caps = call("engine_get_capabilities", {})
        assert caps["revision.compare"]["effect"] == "read"
        assert caps["revision.fork"]["limits"]["workspace_pointers"] == 16
        ws = call("engine_initialize_workspace", {"idempotency_key": "start"})
        wid = ws["workspace_id"]
        created = call(
            "engine_execute",
            {
                "request": action(
                    wid,
                    ws["result_revision"],
                    "box",
                    "geometry.box",
                    {"size": {"value": [20, 10, 5], "unit": "mm"}},
                ).model_dump(mode="json")
            },
        )
        original, oid = created["result_revision"], created["outputs"]["box"]["object_id"]
        fork_request = action(
            wid, original, "fork", "revision.fork", {"pointer": "wide"}
        ).model_dump(mode="json")
        forked = call("engine_fork_revision", {"request": fork_request})
        assert forked["status"] == "succeeded"
        edited = call(
            "engine_execute",
            {
                "request": action(
                    wid,
                    original,
                    "width",
                    "document.set_width",
                    {"object_id": oid, "width": 30, "unit": "mm"},
                    "wide",
                ).model_dump(mode="json")
            },
        )
        alternative = edited["result_revision"]
        request = {"workspace_id": wid, "left_revision": original, "right_revision": alternative}
        compared = call("engine_compare_revisions", {"request": request})
        assert compared["objects"][0]["metrics"]["volume_mm3"]["delta"] == pytest.approx(500)
        http = client.post(f"/api/workspaces/{wid}/compare", json=request)
        assert http.status_code == 200 and http.json() == compared
        assert client.post("/api/workspaces/foreign/compare", json=request).status_code == 400
        assert (
            client.post(
                f"/api/workspaces/{wid}/compare", json=request | {"right_revision": "missing"}
            ).status_code
            == 404
        )
        foreign = call("engine_initialize_workspace", {"idempotency_key": "other"})
        assert (
            call(
                "engine_compare_revisions",
                {"request": request | {"right_revision": foreign["result_revision"]}},
            )["error"]["code"]
            == "not_found"
        )
        promote_request = action(
            wid, original, "promote", "revision.promote", {"revision_id": alternative}
        ).model_dump(mode="json")
        wrong = call("engine_fork_revision", {"request": promote_request})
        assert wrong["error"]["code"] == "invalid_input"
        assert (
            call("engine_promote_revision", {"request": fork_request})["error"]["code"]
            == "invalid_input"
        )
        promoted = call("engine_promote_revision", {"request": promote_request})
        assert promoted["status"] == "succeeded"
        assert call("engine_get_workspace", {"workspace_id": wid})["pointers"] == {
            "main": alternative,
            "wide": alternative,
        }
        assert call("engine_execute", {"request": fork_request}) == forked
        assert call("engine_execute", {"request": promote_request}) == promoted
        old = call("engine_get_revision", {"workspace_id": wid, "revision_id": original})
        assert old["document"]["objects"][0]["measurements"]["volume_mm3"] == pytest.approx(1000)
        artifact = client.get(
            f"/api/workspaces/{wid}/artifacts/{edited['outputs']['width']['artifact_id']}"
        )
        assert artifact.status_code == 200
