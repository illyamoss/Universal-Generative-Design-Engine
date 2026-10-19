"""Parameter dimensions, immutable rebuilds and independent native geometry evidence."""

import json
import math
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh
from fastapi.testclient import TestClient
from mcp.types import LATEST_PROTOCOL_VERSION
from test_composition import mutation, occ_worker  # noqa: F401

from design_engine.adapters.parameter_expressions import evaluate
from design_engine.api.server import build_app
from design_engine.application import Engine, EngineError
from design_engine.registry import OPERATIONS


def literal(value: float, unit: str = "mm") -> dict[str, Any]:
    return {"value": value, "unit": unit}


def test_long_parameter_history_rebuilds_without_a_32_feature_ceiling(tmp_path: Path):
    engine = Engine(tmp_path)
    design = Design(engine)
    design.parameter("width", "width", literal(20))
    made = design.execute(
        "box", "geometry.box", {"size": {"value": [ref("width"), 10, 5], "unit": "mm"}}
    )
    for index in range(40):
        design.execute(
            f"edit-{index}",
            "document.set_width",
            {"object_id": made["object_id"], "width": ref("width"), "unit": "mm"},
        )
    result = design.parameter("change", "width", literal(25))
    assert len(result["rebuilt_operation_ids"]) == 41
    doc = engine.revision(design.workspace, design.revision)["document"]
    assert doc["objects"][0]["measurements"]["volume_mm3"] == pytest.approx(1250)


def test_rebuild_timeout_preserves_the_accepted_revision(tmp_path: Path, monkeypatch):
    engine = Engine(tmp_path)
    design = Design(engine)
    design.parameter("width", "width", literal(20))
    design.execute("box", "geometry.box", {"size": {"value": [ref("width"), 10, 5], "unit": "mm"}})
    before = counts(engine)
    revision = design.revision
    monkeypatch.setattr("design_engine.application.PARAMETRIC_REBUILD_TIMEOUT_SECONDS", 0)
    with pytest.raises(EngineError, match="rebuild exceeded"):
        design.parameter("change", "width", literal(25))
    assert counts(engine) == before
    assert engine.workspace(design.workspace)["main_revision"] == revision


def ref(name: str) -> dict[str, str]:
    return {"parameter": name}


@pytest.mark.parametrize(
    "definitions",
    [
        {"x": {"expression": "missing / 2", "unit": "mm"}},
        {"x": {"expression": "x / 2", "unit": "mm"}},
        {"x": {"expression": "y", "unit": "mm"}, "y": {"expression": "x", "unit": "mm"}},
        {"x": literal(4), "y": {"expression": "x + 2", "unit": "mm"}},
        {"x": literal(4), "y": {"expression": "x / 0", "unit": "mm"}},
        {"x": literal(4, "deg"), "y": {"expression": "x", "unit": "1"}},
        {"x": {"expression": "__import__('os').getcwd()", "unit": "1"}},
        {"x": {"expression": "2 ** 999999", "unit": "1"}},
        {"x": {"expression": "[1, 2]", "unit": "1"}},
        {"x": {"expression": "True", "unit": "1"}},
        {"x": {"expression": "1e309", "unit": "1"}},
        {"x": {"expression": "1 /", "unit": "1"}},
        {"x": {"expression": "1 " * 129, "unit": "1"}},
        {"x": {"expression": "+" * 130 + "1", "unit": "1"}},
        {"x": literal(1e9), "y": {"expression": "x * x", "unit": "mm"}},
        {f"p{i}": literal(i) for i in range(65)},
    ],
)
def test_invalid_expressions(definitions: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        evaluate(definitions)


def test_quantity_arithmetic() -> None:
    assert evaluate(
        {
            "width": literal(40),
            "half": {"expression": "width / 2", "unit": "mm"},
            "ratio": {"expression": "half / width", "unit": "1"},
            "angle": literal(90, "deg"),
            "turn": {"expression": "-angle / 2", "unit": "deg"},
        }
    ) == {
        "width": literal(40),
        "half": literal(20),
        "ratio": literal(0.5, "1"),
        "angle": literal(90, "deg"),
        "turn": literal(-45, "deg"),
    }


def counts(engine: Engine) -> tuple[int, ...]:
    with sqlite3.connect(engine.database) as connection:
        return tuple(
            connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in ("revisions", "artifacts", "executions")
        )


class Design:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        ws = engine.create_workspace("start")
        self.workspace, self.revision = ws["workspace_id"], ws["result_revision"]

    def execute(self, key: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
        result = self.engine.execute(mutation(self.workspace, self.revision, key, name, args))
        self.revision = result["result_revision"]
        return result["outputs"][key]

    def parameter(self, key: str, name: str, definition: dict[str, Any]) -> dict[str, Any]:
        return self.execute(key, "document.set_parameter", {"name": name, "definition": definition})


def plate_design(engine: Engine) -> Design:
    design = Design(engine)
    design.execute("sibling", "geometry.sphere", {"radius": 2, "unit": "mm"})
    design.parameter("width-param", "width", literal(40))
    design.parameter("center-param", "center", {"expression": "width / 2", "unit": "mm"})
    design.parameter("radius-param", "hole_radius", literal(3))
    plate = design.execute(
        "plate", "geometry.cad_box", {"size": {"value": [ref("width"), 30, 5], "unit": "mm"}}
    )
    cutter = design.execute(
        "cutter", "geometry.cad_cylinder", {"radius": ref("hole_radius"), "height": 9, "unit": "mm"}
    )
    design.execute(
        "position",
        "geometry.cad_translate",
        {
            "object_id": cutter["object_id"],
            "translation": {"value": [ref("center"), 15, -2], "unit": "mm"},
        },
    )
    design.execute(
        "cut",
        "geometry.cad_boolean",
        {"target_id": plate["object_id"], "tool_id": cutter["object_id"], "mode": "difference"},
    )
    return design


def check_plate(engine: Engine, design: Design, width: float, radius: float = 3) -> None:
    doc = engine.revision(design.workspace, design.revision)["document"]
    plate = doc["objects"][1]
    assert plate["measurements"]["volume_mm3"] == pytest.approx(
        width * 30 * 5 - math.pi * radius**2 * 5, abs=1e-6
    )
    np.testing.assert_allclose(
        plate["measurements"]["bounds_mm"], [[0, 0, 0], [width, 30, 5]], atol=1e-6
    )
    mesh = trimesh.load(
        engine.artifact(design.workspace, plate["preview_artifact_id"]), force="mesh"
    )
    assert mesh.is_watertight and mesh.euler_number == 0
    assert mesh.volume == pytest.approx((width * 30 * 5 - math.pi * radius**2 * 5) * 1e-9, rel=1e-3)
    # Exclude the outer rectangular boundary; remaining vertices lie on the drilled wall.
    inner = mesh.vertices[
        (mesh.vertices[:, 0] > 1e-7)
        & (mesh.vertices[:, 0] < width / 1000 - 1e-7)
        & (mesh.vertices[:, 1] > 1e-7)
        & (mesh.vertices[:, 1] < 0.03 - 1e-7)
    ]
    assert len(inner) > 8
    assert (inner[:, 0].min() + inner[:, 0].max()) / 2 == pytest.approx(width / 2000, abs=2e-5)
    assert inner[:, 0].max() - inner[:, 0].min() == pytest.approx(2 * radius / 1000, abs=2e-5)


@pytest.mark.usefixtures("occ_worker")
def test_plate_rebuild_history_and_second_edit(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    design = plate_design(engine)
    check_plate(engine, design, 40)
    old_revision = design.revision
    old = engine.revision(design.workspace, old_revision)["document"]
    sources = {path: path.read_bytes() for path in (tmp_path / "artifacts").iterdir()}
    request = mutation(
        design.workspace,
        old_revision,
        "widen",
        "document.set_parameter",
        {"name": "width", "definition": literal(60)},
    )
    result = engine.execute(request)
    design.revision = result["result_revision"]
    assert result["outputs"]["widen"]["rebuilt_operation_ids"] == [
        "plate",
        "cutter",
        "position",
        "cut",
    ]
    check_plate(engine, design, 60)
    doc = engine.revision(design.workspace, design.revision)["document"]
    assert doc["objects"][0] == old["objects"][0]
    assert [item["id"] for item in doc["objects"]] == [item["id"] for item in old["objects"]]
    assert doc["parameters"]["center"] == literal(30)
    assert doc["rebuild_base_revision"] == old["rebuild_base_revision"]
    assert [item["id"] for item in doc["operations"][:-1]] == [
        item["id"] for item in old["operations"]
    ]
    position = next(item for item in doc["operations"] if item["id"] == "position")
    assert position["arguments"]["translation"]["value"][0] == ref("center")
    assert position["parameters"]["translation_mm"][0] == 30
    assert position["parameter_dependencies"] == ["center"]
    for path, data in sources.items():
        assert path.read_bytes() == data
    assert engine.revision(design.workspace, old_revision)["document"] == old
    assert Engine(tmp_path).execute(request) == result
    design.engine = Engine(tmp_path)
    design.parameter("widen-again", "width", literal(80))
    check_plate(design.engine, design, 80)
    design.execute(
        "rotate",
        "geometry.cad_rotate",
        {
            "object_id": doc["objects"][1]["id"],
            "axis": [0, 0, 1],
            "pivot": {"value": [0, 0, 0], "unit": "mm"},
            "angle": {"value": 90, "unit": "deg"},
        },
    )
    design.parameter("narrow", "width", literal(50))
    final = engine.revision(design.workspace, design.revision)["document"]["objects"][1]
    np.testing.assert_allclose(
        final["measurements"]["bounds_mm"], [[-30, 0, 0], [0, 50, 5]], atol=1e-6
    )


@pytest.mark.usefixtures("occ_worker")
def test_late_native_failure_and_invalid_result_are_atomic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = Engine(tmp_path)
    design = plate_design(engine)
    saved = counts(engine)
    files = set((tmp_path / "artifacts").iterdir())
    worker = tmp_path / "fail-cut"
    native = os.environ.get(
        "UGDE_OCC_PYTHON",
        str(Path(__file__).resolve().parents[1] / ".data/native-workers/opencascade/bin/python"),
    )
    # Earlier replay steps execute the real worker; only the final cut crashes after a partial write.
    worker.write_text(
        f'#!{sys.executable}\nimport json,sys,subprocess\nfrom pathlib import Path\npayload=sys.stdin.read()\nr=json.loads(payload)\nif r["primitive"] == "cad_boolean":\n Path(r["step_path"]).write_text("partial")\n sys.exit(9)\nsys.exit(subprocess.run([{native!r}, *sys.argv[1:]], input=payload, text=True).returncode)\n'
    )
    worker.chmod(0o755)
    request = mutation(
        design.workspace,
        design.revision,
        "widen",
        "document.set_parameter",
        {"name": "width", "definition": literal(60)},
    )
    with monkeypatch.context() as patch:
        patch.setenv("UGDE_OCC_PYTHON", str(worker))
        with pytest.raises(EngineError) as failure:
            engine.execute(request)
    assert failure.value.code == "backend_failure"
    assert counts(engine) == saved
    assert set((tmp_path / "artifacts").iterdir()) == files
    assert engine.workspace(design.workspace)["main_revision"] == design.revision
    with pytest.raises(EngineError) as failure:
        design.parameter("erase", "hole_radius", literal(100))
    assert failure.value.code == "empty_result"
    assert counts(engine) == saved
    assert set((tmp_path / "artifacts").iterdir()) == files
    result = engine.execute(request)
    design.revision = result["result_revision"]
    check_plate(engine, design, 60)


def test_parameter_names_do_not_collide_with_parser_options() -> None:
    assert evaluate(
        {
            "input_string": literal(20),
            "case_sensitive": {"expression": "input_string / 2", "unit": "mm"},
        }
    )["case_sensitive"] == literal(10)


def test_legacy_objects_bindings_and_validation(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    design = Design(engine)
    old = design.execute("legacy", "geometry.box", {"size": {"value": [7, 8, 9], "unit": "mm"}})
    # Reproduce an older persisted snapshot with only applied-operation metadata.
    with engine._connect() as connection:
        row = connection.execute(
            "SELECT document FROM revisions WHERE id=?", (design.revision,)
        ).fetchone()
        legacy_document = json.loads(row["document"])
        for record in legacy_document["operations"]:
            record.pop("arguments", None)
            record.pop("parameter_dependencies", None)
        connection.execute(
            "UPDATE revisions SET document=? WHERE id=?",
            (json.dumps(legacy_document), design.revision),
        )
    # A declared parameter supersedes the historical generated alias without modifying the object.
    design.parameter("declare", "width", literal(20))
    box = design.execute(
        "bound", "geometry.box", {"size": {"value": [ref("width"), 10, 5], "unit": "mm"}}
    )
    design.parameter("change", "width", literal(30))
    doc = engine.revision(design.workspace, design.revision)["document"]
    assert doc["parameters"]["width"] == literal(30)
    assert doc["objects"][0]["preview_artifact_id"] == old["artifact_id"]
    assert doc["objects"][1]["id"] == box["object_id"]
    assert doc["objects"][1]["measurements"]["volume_mm3"] == pytest.approx(1500)
    saved = counts(engine)
    for index, args in enumerate(
        [
            {"name": "width", "definition": {"expression": "width / 2", "unit": "mm"}},
            {"name": "width", "definition": literal(20, "deg")},
            {"name": "bad.name", "definition": literal(20)},
            {"name": "new", "definition": {"value": 2, "expression": "width", "unit": "mm"}},
            {"name": "width", "definition": literal(-5)},
        ]
    ):
        with pytest.raises(EngineError) as failure:
            design.execute(f"invalid-{index}", "document.set_parameter", args)
        assert failure.value.code == "invalid_input"
        assert counts(engine) == saved
    for index, args in enumerate(
        [
            {"radius": ref("missing"), "unit": "mm"},
            {"radius": ref("width"), "unit": "deg"},
            {"radius": {"parameter": "width", "extra": 1}, "unit": "mm"},
            {"radius": 3, "unit": ref("width")},
        ]
    ):
        with pytest.raises(EngineError) as failure:
            design.execute(f"bad-binding-{index}", "geometry.sphere", args)
        assert failure.value.code == "invalid_input"
        assert counts(engine) == saved
    # The public schema accepts the exact numeric reference accepted at execution.
    from jsonschema import validate

    validate(
        {"size": {"value": [ref("width"), 10, 5], "unit": "mm"}},
        OPERATIONS[("geometry.box", 1)].capability()["input_schema"],
    )
    with pytest.raises(EngineError) as failure:
        design.execute(
            "bad-id", "document.set_width", {"object_id": ref("width"), "width": 3, "unit": "mm"}
        )
    assert failure.value.code == "invalid_input"


@pytest.mark.usefixtures("occ_worker")
def test_rebuild_rejects_concurrent_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = Engine(tmp_path)
    design = plate_design(engine)
    old_revision = design.revision
    original_commit = Engine._commit
    concurrent: dict[str, Any] = {}

    def race(self: Engine, request: Any, *args: Any) -> dict[str, Any]:
        if self.root == engine.root and request.operations[0].id == "widen":
            other = Engine(engine.root)
            concurrent.update(
                other.execute(
                    mutation(
                        design.workspace,
                        old_revision,
                        "concurrent",
                        "geometry.sphere",
                        {"radius": 1, "unit": "mm"},
                    )
                )
            )
        return original_commit(self, request, *args)

    monkeypatch.setattr(Engine, "_commit", race)
    with pytest.raises(EngineError) as failure:
        design.parameter("widen", "width", literal(60))
    assert failure.value.code == "revision_conflict"
    assert engine.workspace(design.workspace)["main_revision"] == concurrent["result_revision"]
    doc = engine.revision(design.workspace, concurrent["result_revision"])["document"]
    assert doc["parameters"]["width"] == literal(40)
    assert len(doc["objects"]) == 3


@pytest.mark.usefixtures("occ_worker")
def test_mcp_parameterized_plate(tmp_path: Path) -> None:
    with TestClient(build_app(tmp_path), base_url="http://127.0.0.1:8000") as client:
        headers = {"Accept": "application/json, text/event-stream"}
        response = client.post(
            "/mcp/",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": LATEST_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "parameter-tests", "version": "1"},
                },
            },
        )
        assert response.status_code == 200
        headers["Mcp-Session-Id"] = response.headers["mcp-session-id"]
        headers["Mcp-Protocol-Version"] = response.json()["result"]["protocolVersion"]
        assert (
            client.post(
                "/mcp/",
                headers=headers,
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            ).status_code
            == 202
        )

        def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
            result = client.post(
                "/mcp/",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": name,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": args},
                },
            )
            assert result.status_code == 200
            payload = result.json()["result"]
            assert not payload.get("isError", False)
            return payload["structuredContent"]

        ws = call("engine_initialize_workspace", {"idempotency_key": "start"})
        revision = ws["result_revision"]
        wid = ws["workspace_id"]

        def execute(key: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
            nonlocal revision
            result = call(
                "engine_execute",
                {"request": mutation(wid, revision, key, name, args).model_dump(mode="json")},
            )
            assert result["status"] == "succeeded", result
            revision = result["result_revision"]
            return result["outputs"][key]

        capabilities = call("engine_get_capabilities", {})
        assert capabilities["document.set_parameter"]["status"] == "verified"
        assert capabilities["geometry.cad_box"]["input_schema"]["$defs"]["LengthVector"][
            "properties"
        ]["value"]["prefixItems"][0]["anyOf"][1]["required"] == ["parameter"]
        execute("width", "document.set_parameter", {"name": "width", "definition": literal(40)})
        execute(
            "center",
            "document.set_parameter",
            {"name": "center", "definition": {"expression": "width / 2", "unit": "mm"}},
        )
        plate = execute(
            "plate", "geometry.cad_box", {"size": {"value": [ref("width"), 30, 5], "unit": "mm"}}
        )
        cutter = execute(
            "cutter", "geometry.cad_cylinder", {"radius": 3, "height": 9, "unit": "mm"}
        )
        execute(
            "position",
            "geometry.cad_translate",
            {
                "object_id": cutter["object_id"],
                "translation": {"value": [ref("center"), 15, -2], "unit": "mm"},
            },
        )
        execute(
            "cut",
            "geometry.cad_boolean",
            {"target_id": plate["object_id"], "tool_id": cutter["object_id"], "mode": "difference"},
        )
        prior = revision
        execute("widen", "document.set_parameter", {"name": "width", "definition": literal(60)})
        document = call("engine_get_revision", {"workspace_id": wid, "revision_id": revision})[
            "document"
        ]
        assert document["parameters"]["center"] == literal(30)
        assert document["objects"][0]["id"] == plate["object_id"]
        measurement = call(
            "engine_measure_geometry",
            {"workspace_id": wid, "revision_id": revision, "object_id": plate["object_id"]},
        )
        assert measurement["measurements"]["volume_mm3"] == pytest.approx(
            9000 - 45 * math.pi, abs=1e-6
        )
        assert call("engine_get_revision", {"workspace_id": wid, "revision_id": prior})["document"][
            "parameters"
        ]["width"] == literal(40)
        for field in ("native_artifact_id", "preview_artifact_id"):
            assert (
                client.get(
                    f"/api/workspaces/{wid}/artifacts/{document['objects'][0][field]}"
                ).status_code
                == 200
            )


def test_parameterized_many_part_document_rebuilds_beyond_old_feature_limit(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    design = Design(engine)
    design.parameter("declare", "width", literal(20))
    design.execute("bound", "geometry.box", {"size": {"value": [ref("width"), 2, 3], "unit": "mm"}})
    for index in range(40):
        design.execute(
            f"literal-{index}", "geometry.box", {"size": {"value": [1, 1, 1], "unit": "mm"}}
        )
    output = design.parameter("resize", "width", literal(42))
    assert len(output["rebuilt_operation_ids"]) == 41
    doc = engine.revision(design.workspace, design.revision)["document"]
    assert len(doc["objects"]) == 41
    assert doc["objects"][0]["measurements"]["volume_mm3"] == pytest.approx(252)
