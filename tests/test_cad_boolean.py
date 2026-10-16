"""Analytic CAD Boolean fixtures, immutable operands, recovery, and MCP."""

import math
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import trimesh
from fastapi.testclient import TestClient
from mcp.types import LATEST_PROTOCOL_VERSION

from design_engine.api.server import build_app
from design_engine.application import Engine, EngineError
from design_engine.contracts import ExecuteRequest

Point = tuple[float, float, float]
Expected = tuple[float, Point, Point, int]
LOWER: Point = (0, 0, 0)
UPPER: Point = (20, 10, 5)


@dataclass(frozen=True)
class BooleanCase:
    name: str
    tool_size: Point
    translation: Point
    expected: dict[str, Expected | None]


CASES = [
    BooleanCase(
        "overlap",
        (20, 10, 5),
        (10, 0, 0),
        {
            "union": (1500, LOWER, (30, 10, 5), 1),
            "difference": (500, LOWER, (10, 10, 5), 1),
            "intersection": (500, (10, 0, 0), UPPER, 1),
        },
    ),
    BooleanCase(
        "disjoint",
        (20, 10, 5),
        (30, 0, 0),
        {
            "union": (2000, LOWER, (50, 10, 5), 2),
            "difference": (1000, LOWER, UPPER, 1),
            "intersection": None,
        },
    ),
    BooleanCase(
        "face-touching",
        (20, 10, 5),
        (20, 0, 0),
        {
            "union": (2000, LOWER, (40, 10, 5), 1),
            "difference": (1000, LOWER, UPPER, 1),
            "intersection": None,
        },
    ),
    BooleanCase(
        "contained",
        (10, 6, 3),
        (5, 2, 1),
        {
            "union": (1000, LOWER, UPPER, 1),
            "difference": (820, LOWER, UPPER, 1),
            "intersection": (180, (5, 2, 1), (15, 8, 4), 1),
        },
    ),
    BooleanCase(
        "coincident",
        (20, 10, 5),
        (0, 0, 0),
        {
            "union": (1000, LOWER, UPPER, 1),
            "difference": None,
            "intersection": (1000, LOWER, UPPER, 1),
        },
    ),
    BooleanCase(
        "split-result",
        (2, 10, 5),
        (9, 0, 0),
        {
            "union": (1000, LOWER, UPPER, 1),
            "difference": (900, LOWER, UPPER, 2),
            "intersection": (100, (9, 0, 0), (11, 10, 5), 1),
        },
    ),
]


@dataclass(frozen=True)
class SeedScene:
    root: Path
    workspace: str
    revision: str
    target: str
    tool: str


def mutation(
    workspace: str, revision: str, key: str, name: str, arguments: dict[str, object]
) -> ExecuteRequest:
    return ExecuteRequest.model_validate(
        {
            "workspace_id": workspace,
            "source_revision": revision,
            "expected_revision": revision,
            "target_pointer": "main",
            "idempotency_key": key,
            "operations": [{"id": key, "name": name, "version": 1, "arguments": arguments}],
        }
    )


def seed_scene(root: Path, case: BooleanCase) -> SeedScene:
    engine = Engine(root)
    workspace = engine.create_workspace("start")
    workspace_id = workspace["workspace_id"]
    target = engine.execute(
        mutation(
            workspace_id,
            workspace["result_revision"],
            "target",
            "geometry.cad_box",
            {"size": {"value": UPPER, "unit": "mm"}},
        )
    )
    tool = engine.execute(
        mutation(
            workspace_id,
            target["result_revision"],
            "tool",
            "geometry.cad_box",
            {"size": {"value": case.tool_size, "unit": "mm"}},
        )
    )
    target_id, tool_id = (
        target["outputs"]["target"]["object_id"],
        tool["outputs"]["tool"]["object_id"],
    )
    revision = tool["result_revision"]
    if case.translation != LOWER:
        moved = engine.execute(
            mutation(
                workspace_id,
                revision,
                "place",
                "geometry.cad_translate",
                {"object_id": tool_id, "translation": {"value": case.translation, "unit": "mm"}},
            )
        )
        revision = moved["result_revision"]
    return SeedScene(root, workspace_id, revision, target_id, tool_id)


@pytest.fixture(scope="module")
def occ_worker() -> None:
    repository = Path(__file__).resolve().parents[1]
    python = Path(
        os.environ.get(
            "UGDE_OCC_PYTHON", str(repository / ".data/native-workers/opencascade/bin/python")
        )
    )
    if not python.is_file():
        if os.environ.get("UGDE_REQUIRE_OCC") == "1":
            pytest.fail("required OpenCASCADE worker Python is missing")
        pytest.skip("qualified OpenCASCADE worker environment is not installed")


@pytest.fixture(scope="module", params=CASES, ids=lambda case: case.name)
def operands(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory, occ_worker: None
) -> tuple[SeedScene, BooleanCase]:
    case: BooleanCase = request.param
    return seed_scene(tmp_path_factory.mktemp(case.name), case), case


@pytest.fixture(scope="module")
def overlap_scene(tmp_path_factory: pytest.TempPathFactory, occ_worker: None) -> SeedScene:
    return seed_scene(tmp_path_factory.mktemp("overlap-source"), CASES[0])


@pytest.mark.parametrize("mode", ["union", "difference", "intersection"])
def test_boolean_truth_table(
    operands: tuple[SeedScene, BooleanCase], tmp_path: Path, mode: str
) -> None:
    seed, case = operands
    root = tmp_path / "engine"
    shutil.copytree(seed.root, root)
    engine = Engine(root)
    original = engine.revision(seed.workspace, seed.revision)["document"]
    source_bytes = {
        item["native_artifact_id"]: engine.artifact(
            seed.workspace, item["native_artifact_id"]
        ).read_bytes()
        for item in original["objects"]
    }
    before_files = set((root / "artifacts").iterdir())
    request = mutation(
        seed.workspace,
        seed.revision,
        "boolean",
        "geometry.cad_boolean",
        {"target_id": seed.target, "tool_id": seed.tool, "mode": mode},
    )
    expected = case.expected[mode]
    if expected is None:
        with pytest.raises(EngineError) as failure:
            engine.execute(request)
        assert failure.value.code == "empty_result"
        assert engine.workspace(seed.workspace)["main_revision"] == seed.revision
        assert engine.revision(seed.workspace, seed.revision)["document"] == original
        assert set((root / "artifacts").iterdir()) == before_files
        # An empty result does not reserve the key; a corrected retry may commit.
        result = engine.execute(
            mutation(
                seed.workspace,
                seed.revision,
                "boolean",
                "geometry.cad_boolean",
                {"target_id": seed.target, "tool_id": seed.tool, "mode": "union"},
            )
        )
        assert result["status"] == "succeeded"
        return
    volume, lower, upper, count = expected
    result = engine.execute(request)
    output = result["outputs"]["boolean"]
    assert output["object_id"] == seed.target
    assert output["removed_object_ids"] == [seed.tool]
    measurements = output["measurements"]
    assert measurements["volume_mm3"] == pytest.approx(volume, abs=1e-6)
    assert measurements["bounds_mm"][0] == pytest.approx(lower, abs=1e-6)
    assert measurements["bounds_mm"][1] == pytest.approx(upper, abs=1e-6)
    assert measurements["solid_count"] == count
    preview = trimesh.load(engine.artifact(seed.workspace, output["artifact_id"]), force="mesh")
    assert preview.is_watertight
    assert preview.volume == pytest.approx(volume * 1e-9, rel=2e-6, abs=1e-15)
    assert preview.bounds[0] == pytest.approx([value / 1000 for value in lower], abs=1e-8)
    assert preview.bounds[1] == pytest.approx([value / 1000 for value in upper], abs=1e-8)
    document = engine.revision(seed.workspace, result["result_revision"])["document"]
    assert len(document["objects"]) == 1
    assert document["objects"][0]["label"] == original["objects"][0]["label"]
    assert document["objects"][0]["primitive"] == "cad_boolean"
    assert document["operations"][:-1] == original["operations"]
    recorded = document["operations"][-1]["parameters"]
    assert recorded["target_native_artifact_id"] == original["objects"][0]["native_artifact_id"]
    assert recorded["tool_native_artifact_id"] == original["objects"][1]["native_artifact_id"]
    assert engine.revision(seed.workspace, seed.revision)["document"] == original
    for artifact_id, data in source_bytes.items():
        assert engine.artifact(seed.workspace, artifact_id).read_bytes() == data
    assert Engine(root).execute(request) == result


@pytest.mark.parametrize(
    "arguments,code",
    [
        ({"target_id": "same", "tool_id": "same", "mode": "union"}, "invalid_input"),
        ({"target_id": "a", "tool_id": "b", "mode": "xor"}, "invalid_input"),
        (
            {"target_id": "a", "tool_id": "b", "mode": "union", "backend": "manifold3d"},
            "invalid_input",
        ),
        (
            {
                "target_id": "a",
                "tool_id": "b",
                "mode": "union",
                "target_step_path": "/tmp/arbitrary.step",
            },
            "invalid_input",
        ),
        ({"target_id": "a", "tool_id": "b", "mode": "union"}, "not_found"),
    ],
)
def test_boolean_argument_rejection_is_atomic(
    tmp_path: Path, arguments: dict[str, object], code: str
) -> None:
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    with pytest.raises(EngineError) as failure:
        engine.execute(
            mutation(
                workspace["workspace_id"],
                workspace["result_revision"],
                "boolean",
                "geometry.cad_boolean",
                arguments,
            )
        )
    assert failure.value.code == code
    assert (
        engine.workspace(workspace["workspace_id"])["main_revision"] == workspace["result_revision"]
    )
    assert not list((tmp_path / "artifacts").iterdir())


def test_mesh_and_foreign_operands_are_rejected(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    other = engine.create_workspace("other")
    workspace_id = workspace["workspace_id"]
    first = engine.execute(
        mutation(
            workspace_id,
            workspace["result_revision"],
            "one",
            "geometry.box",
            {"size": {"value": UPPER, "unit": "mm"}},
        )
    )
    second = engine.execute(
        mutation(
            workspace_id,
            first["result_revision"],
            "two",
            "geometry.box",
            {"size": {"value": UPPER, "unit": "mm"}},
        )
    )
    target, tool = first["outputs"]["one"]["object_id"], second["outputs"]["two"]["object_id"]
    with pytest.raises(EngineError) as failure:
        engine.execute(
            mutation(
                workspace_id,
                second["result_revision"],
                "boolean",
                "geometry.cad_boolean",
                {"target_id": target, "tool_id": tool, "mode": "union"},
            )
        )
    assert failure.value.code == "unsupported_operation"
    with pytest.raises(EngineError) as failure:
        engine.execute(
            mutation(
                other["workspace_id"],
                other["result_revision"],
                "boolean",
                "geometry.cad_boolean",
                {"target_id": target, "tool_id": tool, "mode": "union"},
            )
        )
    assert failure.value.code == "not_found"
    assert engine.workspace(workspace_id)["main_revision"] == second["result_revision"]


@pytest.mark.parametrize("damage", ["missing", "corrupt", "worker-exit"])
def test_boolean_dependency_failure_retries_without_consuming_tool(
    overlap_scene: SeedScene, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    seed = overlap_scene
    root = tmp_path / "engine"
    shutil.copytree(seed.root, root)
    staging = tmp_path / "staging"
    staging.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(staging))
    engine = Engine(root)
    original = engine.revision(seed.workspace, seed.revision)["document"]
    source = engine.artifact(seed.workspace, original["objects"][1]["native_artifact_id"])
    data = source.read_bytes()
    request = mutation(
        seed.workspace,
        seed.revision,
        "boolean",
        "geometry.cad_boolean",
        {"target_id": seed.target, "tool_id": seed.tool, "mode": "union"},
    )
    with monkeypatch.context() as patch:
        if damage == "missing":
            source.unlink()
        elif damage == "corrupt":
            source.write_bytes(b"not a STEP file")
        else:
            worker = tmp_path / "failed-worker"
            worker.write_text(
                f"#!{sys.executable}\nimport json, sys\nfrom pathlib import Path\nr = json.load(sys.stdin)\nPath(r['step_path']).write_text('partial STEP')\nraise SystemExit(9)\n",
                encoding="utf-8",
            )
            worker.chmod(0o755)
            patch.setenv("UGDE_OCC_PYTHON", str(worker))
        before_files = set((root / "artifacts").iterdir())
        with pytest.raises(EngineError) as failure:
            engine.execute(request)
        assert failure.value.code == "backend_failure"
        assert "Traceback" not in str(failure.value)
        assert set((root / "artifacts").iterdir()) == before_files
    assert engine.workspace(seed.workspace)["main_revision"] == seed.revision
    assert engine.revision(seed.workspace, seed.revision)["document"] == original
    assert not list(staging.iterdir())
    source.write_bytes(data)
    result = Engine(root).execute(request)
    assert result["outputs"]["boolean"]["measurements"]["volume_mm3"] == pytest.approx(
        1500, abs=1e-6
    )
    assert engine.execute(request) == result


@pytest.mark.usefixtures("occ_worker")
def test_mcp_drills_a_plate_and_reuses_the_boolean_result(tmp_path: Path) -> None:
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
                    "clientInfo": {"name": "boolean-tests", "version": "1"},
                },
            },
        )
        assert initialized.status_code == 200
        headers["Mcp-Session-Id"] = initialized.headers["mcp-session-id"]
        headers["Mcp-Protocol-Version"] = initialized.json()["result"]["protocolVersion"]
        client.post(
            "/mcp/", headers=headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"}
        )

        def call(name: str, arguments: dict[str, object]) -> dict[str, Any]:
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

        capability = call("engine_get_capabilities", {})["geometry.cad_boolean"]
        assert capability["input_schema"]["properties"]["mode"]["enum"] == [
            "union",
            "difference",
            "intersection",
        ]
        workspace = call("engine_initialize_workspace", {"idempotency_key": "start"})
        workspace_id, revision = workspace["workspace_id"], workspace["result_revision"]

        def execute(key: str, name: str, arguments: dict[str, object]) -> dict[str, Any]:
            nonlocal revision
            request = mutation(workspace_id, revision, key, name, arguments)
            result = call("engine_execute", {"request": request.model_dump(mode="json")})
            assert result["status"] == "succeeded"
            revision = result["result_revision"]
            return result["outputs"][key]

        sibling = execute("sibling", "geometry.sphere", {"radius": 2, "unit": "mm"})
        plate = execute("plate", "geometry.cad_box", {"size": {"value": [40, 30, 5], "unit": "mm"}})
        cutter = execute(
            "cutter", "geometry.cad_cylinder", {"radius": 3, "height": 10, "unit": "mm"}
        )
        execute(
            "position",
            "geometry.cad_translate",
            {
                "object_id": cutter["object_id"],
                "translation": {"value": [10, 15, -2], "unit": "mm"},
            },
        )
        original_revision = revision
        original = call(
            "engine_get_revision", {"workspace_id": workspace_id, "revision_id": revision}
        )["document"]
        sources = {
            item["native_artifact_id"]: client.get(
                f"/api/workspaces/{workspace_id}/artifacts/{item['native_artifact_id']}"
            ).content
            for item in original["objects"]
            if "native_artifact_id" in item
        }
        result = execute(
            "drill",
            "geometry.cad_boolean",
            {"target_id": plate["object_id"], "tool_id": cutter["object_id"], "mode": "difference"},
        )
        expected_volume = 6000 - 45 * math.pi
        inspection = call(
            "engine_measure_geometry",
            {
                "workspace_id": workspace_id,
                "revision_id": revision,
                "object_id": plate["object_id"],
            },
        )
        assert inspection["measurements"]["volume_mm3"] == pytest.approx(expected_volume, abs=1e-6)
        assert inspection["measurements"]["solid_count"] == 1
        assert result["removed_object_ids"] == [cutter["object_id"]]
        document = call(
            "engine_get_revision", {"workspace_id": workspace_id, "revision_id": revision}
        )["document"]
        assert [item["id"] for item in document["objects"]] == [
            sibling["object_id"],
            plate["object_id"],
        ]
        assert document["objects"][0] == original["objects"][0]
        engine = Engine(tmp_path)
        preview = trimesh.load(engine.artifact(workspace_id, result["artifact_id"]), force="mesh")
        assert preview.is_watertight
        assert preview.euler_number == 0
        assert preview.volume == pytest.approx(expected_volume * 1e-9, rel=1e-3)
        assert preview.bounds[0] == pytest.approx([0, 0, 0], abs=1e-8)
        assert preview.bounds[1] == pytest.approx([0.04, 0.03, 0.005], abs=1e-8)
        step = client.get(
            f"/api/workspaces/{workspace_id}/artifacts/{result['native_artifact_id']}"
        )
        assert step.status_code == 200 and step.headers["content-type"] == "model/step"
        assert step.content.startswith(b"ISO-10303-21;")
        for artifact_id, data in sources.items():
            assert (
                client.get(f"/api/workspaces/{workspace_id}/artifacts/{artifact_id}").content
                == data
            )
        assert (
            call(
                "engine_get_revision",
                {"workspace_id": workspace_id, "revision_id": original_revision},
            )["document"]
            == original
        )
        moved = execute(
            "move-result",
            "geometry.cad_translate",
            {"object_id": plate["object_id"], "translation": {"value": [5, 0, 0], "unit": "mm"}},
        )
        assert moved["measurements"]["volume_mm3"] == pytest.approx(expected_volume, abs=1e-6)
        assert moved["measurements"]["bounds_mm"][0] == pytest.approx([5, 0, 0], abs=1e-6)
        # Reuse the accepted Boolean body as another operand without changing its identity.
        extra = execute("extra", "geometry.cad_box", {"size": {"value": [1, 1, 1], "unit": "mm"}})
        empty_request = mutation(
            workspace_id,
            revision,
            "reuse",
            "geometry.cad_boolean",
            {
                "target_id": plate["object_id"],
                "tool_id": extra["object_id"],
                "mode": "intersection",
            },
        )
        empty = call("engine_execute", {"request": empty_request.model_dump(mode="json")})
        assert empty["status"] == "failed"
        assert empty["error"]["code"] == "empty_result"
        assert (
            call("engine_get_workspace", {"workspace_id": workspace_id})["main_revision"]
            == revision
        )
        merged = execute(
            "reuse",
            "geometry.cad_boolean",
            {"target_id": plate["object_id"], "tool_id": extra["object_id"], "mode": "union"},
        )
        assert merged["object_id"] == plate["object_id"]
        assert merged["measurements"]["solid_count"] == 2
        assert merged["measurements"]["volume_mm3"] == pytest.approx(expected_volume + 1, abs=1e-6)

        rotation_capability = call("engine_get_capabilities", {})["geometry.cad_rotate"]
        assert "axis" in rotation_capability["input_schema"]["required"]
        rotated = execute(
            "rotate-compound",
            "geometry.cad_rotate",
            {
                "object_id": plate["object_id"],
                "axis": [0, 0, 1],
                "pivot": {"value": [0, 0, 0], "unit": "mm"},
                "angle": {"value": 90, "unit": "deg"},
            },
        )
        assert rotated["object_id"] == plate["object_id"]
        assert rotated["measurements"]["solid_count"] == 2
        assert rotated["measurements"]["volume_mm3"] == pytest.approx(expected_volume + 1, abs=1e-6)
        assert rotated["measurements"]["bounds_mm"][0] == pytest.approx([-30, 0, 0], abs=1e-6)
        assert rotated["measurements"]["bounds_mm"][1] == pytest.approx([0, 45, 5], abs=1e-6)
