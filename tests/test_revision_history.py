"""The viewer's revision tree lists retained snapshots and all pointer heads."""

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from design_engine.api.server import build_app
from design_engine.application import Engine
from design_engine.contracts import ExecuteRequest


def execute(
    engine: Engine,
    workspace_id: str,
    source_revision: str,
    key: str,
    operation: str,
    arguments: dict[str, Any],
    *,
    pointer: str = "main",
) -> dict[str, Any]:
    return engine.execute(
        ExecuteRequest.model_validate(
            {
                "workspace_id": workspace_id,
                "source_revision": source_revision,
                "target_pointer": pointer,
                "expected_revision": source_revision,
                "idempotency_key": key,
                "operations": [
                    {
                        "id": key,
                        "name": operation,
                        "version": 1,
                        "arguments": arguments,
                    }
                ],
            }
        )
    )


def test_history_endpoint_includes_retained_orphan_revisions_and_pointer_heads(
    tmp_path: Path,
) -> None:
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    workspace_id = str(workspace["workspace_id"])
    initial = str(workspace["result_revision"])
    first = execute(
        engine,
        workspace_id,
        initial,
        "first",
        "document.set_parameter",
        {"name": "width", "definition": {"value": 10, "unit": "mm"}},
    )["result_revision"]
    execute(
        engine,
        workspace_id,
        first,
        "fork-alternative",
        "revision.fork",
        {"pointer": "alternate"},
    )
    main_branch = execute(
        engine,
        workspace_id,
        first,
        "main-width",
        "document.set_parameter",
        {"name": "width", "definition": {"value": 20, "unit": "mm"}},
    )["result_revision"]
    alternate = execute(
        engine,
        workspace_id,
        first,
        "alternate-width",
        "document.set_parameter",
        {"name": "width", "definition": {"value": 30, "unit": "mm"}},
        pointer="alternate",
    )["result_revision"]
    execute(
        engine,
        workspace_id,
        main_branch,
        "restore-main",
        "revision.promote",
        {"revision_id": first},
    )

    with TestClient(build_app(tmp_path)) as client:
        response = client.get(f"/api/workspaces/{workspace_id}/revisions")

    assert response.status_code == 200
    history = response.json()
    assert history["workspace_id"] == workspace_id
    assert history["pointers"] == {"main": first, "alternate": alternate}
    assert [item["revision_id"] for item in history["revisions"]] == [
        initial,
        first,
        main_branch,
        alternate,
    ]
    assert [item["sequence"] for item in history["revisions"]] == sorted(
        item["sequence"] for item in history["revisions"]
    )
    assert [item["parent_id"] for item in history["revisions"]] == [
        None,
        initial,
        first,
        first,
    ]


def test_history_endpoint_scopes_missing_workspace(tmp_path: Path) -> None:
    with TestClient(build_app(tmp_path)) as client:
        response = client.get("/api/workspaces/missing/revisions")

    assert response.status_code == 404
