"""Multi-object revision ownership and native CAD placement acceptance."""

import copy
import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest
import trimesh

from design_engine.application import Engine, EngineError
from design_engine.contracts import ExecuteRequest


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


def test_adding_and_editing_keeps_siblings_parameters_history_and_retries(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    workspace_id, initial = workspace["workspace_id"], workspace["result_revision"]
    first = engine.execute(
        mutation(
            workspace_id,
            initial,
            "first",
            "geometry.box",
            {"size": {"value": [20, 10, 5], "unit": "mm"}},
        )
    )
    second = engine.execute(
        mutation(
            workspace_id,
            first["result_revision"],
            "second",
            "geometry.box",
            {"size": {"value": [8, 4, 3], "unit": "mm"}},
        )
    )
    third = engine.execute(
        mutation(
            workspace_id,
            second["result_revision"],
            "sphere",
            "geometry.sphere",
            {"radius": 2, "unit": "mm"},
        )
    )
    before = engine.revision(workspace_id, third["result_revision"])["document"]
    preserved = {
        item["id"]: engine.artifact(workspace_id, item["preview_artifact_id"]).read_bytes()
        for item in before["objects"]
    }
    target_id = second["outputs"]["second"]["object_id"]
    request = mutation(
        workspace_id,
        third["result_revision"],
        "widen",
        "document.set_width",
        {"object_id": target_id, "width": 12, "unit": "mm"},
    )
    result = engine.execute(request)
    document = engine.revision(workspace_id, result["result_revision"])["document"]
    assert len(document["objects"]) == 3
    assert document["objects"][0] == before["objects"][0]
    assert document["objects"][2] == before["objects"][2]
    assert document["objects"][1]["id"] == target_id
    assert document["objects"][1]["measurements"]["volume_mm3"] == pytest.approx(144)
    assert before["objects"][1]["measurements"]["volume_mm3"] == pytest.approx(96)
    assert document["parameters"]["width"]["value"] == 20
    assert document["parameters"][f"{target_id}.width"]["value"] == 12
    assert [item["id"] for item in document["operations"]] == ["first", "second", "sphere", "widen"]
    assert document["operations"][-1]["object_id"] == target_id
    for index in (0, 2):
        item = document["objects"][index]
        assert (
            engine.artifact(workspace_id, item["preview_artifact_id"]).read_bytes()
            == preserved[item["id"]]
        )
    reopened = Engine(tmp_path)
    assert reopened.execute(request) == result
    assert (
        len(reopened.revision(workspace_id, result["result_revision"])["document"]["objects"]) == 3
    )
    assert reopened.revision(workspace_id, initial)["document"]["objects"] == []
    count = len(list((tmp_path / "artifacts").iterdir()))
    duplicate = mutation(
        workspace_id,
        result["result_revision"],
        "first",
        "geometry.sphere",
        {"radius": 1, "unit": "mm"},
    )
    with pytest.raises(EngineError) as failure:
        engine.execute(duplicate.model_copy(update={"idempotency_key": "different-key"}))
    assert failure.value.code == "invalid_input"
    assert len(list((tmp_path / "artifacts").iterdir())) == count
    assert engine.workspace(workspace_id)["main_revision"] == result["result_revision"]


def test_object_budget_rejects_creation_without_publishing(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    workspace_id = workspace["workspace_id"]
    first = engine.execute(
        mutation(
            workspace_id,
            workspace["result_revision"],
            "first",
            "geometry.box",
            {"size": {"value": [1, 1, 1], "unit": "mm"}},
        )
    )
    document = engine.revision(workspace_id, first["result_revision"])["document"]
    # A persistence fixture shares one real immutable mesh among 64 distinct object records.
    template = document["objects"][0]
    document["objects"] = [
        {**copy.deepcopy(template), "id": f"obj_fixture_{index}"} for index in range(64)
    ]
    with sqlite3.connect(engine.database) as connection:
        connection.execute(
            "UPDATE revisions SET document=? WHERE id=?",
            (json.dumps(document), first["result_revision"]),
        )
    with pytest.raises(EngineError) as failure:
        engine.execute(
            mutation(
                workspace_id,
                first["result_revision"],
                "extra",
                "geometry.box",
                {"size": {"value": [2, 2, 2], "unit": "mm"}},
            )
        )
    assert failure.value.code == "invalid_input"
    assert "64" in str(failure.value)
    assert engine.workspace(workspace_id)["main_revision"] == first["result_revision"]
    artifacts = list((tmp_path / "artifacts").iterdir())
    assert len(artifacts) == 2
    assert {path.suffix for path in artifacts} == {".glb", ".obj"}


def test_legacy_snapshot_can_add_a_sibling_and_edit_its_first_object(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    workspace_id = workspace["workspace_id"]
    first = engine.execute(
        mutation(
            workspace_id,
            workspace["result_revision"],
            "first",
            "geometry.box",
            {"size": {"value": [20, 10, 5], "unit": "mm"}},
        )
    )
    legacy = engine.revision(workspace_id, first["result_revision"])["document"]
    legacy["parameters"] = {"width": {"value": 20, "unit": "mm"}}
    legacy["operations"][0].pop("object_id")
    with sqlite3.connect(engine.database) as connection:
        connection.execute(
            "UPDATE revisions SET document=? WHERE id=?",
            (json.dumps(legacy), first["result_revision"]),
        )
    second = engine.execute(
        mutation(
            workspace_id,
            first["result_revision"],
            "second",
            "geometry.sphere",
            {"radius": 2, "unit": "mm"},
        )
    )
    target = first["outputs"]["first"]["object_id"]
    edited = engine.execute(
        mutation(
            workspace_id,
            second["result_revision"],
            "widen",
            "document.set_width",
            {"object_id": target, "width": 30, "unit": "mm"},
        )
    )
    document = engine.revision(workspace_id, edited["result_revision"])["document"]
    assert len(document["objects"]) == 2
    assert document["parameters"]["width"]["value"] == 30
    assert document["parameters"][f"{target}.width"]["value"] == 30
    assert document["objects"][0]["measurements"]["volume_mm3"] == pytest.approx(1500)
    assert engine.revision(workspace_id, first["result_revision"])["document"] == legacy


@pytest.mark.parametrize(
    "value,unit",
    [
        ([1, 2], "mm"),
        ([float("nan"), 0, 0], "mm"),
        ([float("inf"), 0, 0], "mm"),
        ([10001, 0, 0], "mm"),
        ([1, 0, 0], "m"),
    ],
)
def test_translation_quantities_fail_before_native_work(
    tmp_path: Path, value: list[float], unit: str
) -> None:
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    with pytest.raises(EngineError) as failure:
        engine.execute(
            mutation(
                workspace["workspace_id"],
                workspace["result_revision"],
                "move",
                "geometry.cad_translate",
                {"object_id": "unknown", "translation": {"value": value, "unit": unit}},
            )
        )
    assert failure.value.code == "invalid_input"
    assert (
        engine.workspace(workspace["workspace_id"])["main_revision"] == workspace["result_revision"]
    )
    assert not list((tmp_path / "artifacts").iterdir())


def test_missing_foreign_and_mesh_targets_do_not_change_scene(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    other = engine.create_workspace("other")
    workspace_id = workspace["workspace_id"]
    created = engine.execute(
        mutation(
            workspace_id,
            workspace["result_revision"],
            "box",
            "geometry.box",
            {"size": {"value": [20, 10, 5], "unit": "mm"}},
        )
    )
    target = created["outputs"]["box"]["object_id"]
    for active, revision, target_id, expected in [
        (workspace_id, created["result_revision"], target, "unsupported_operation"),
        (workspace_id, created["result_revision"], "missing", "not_found"),
        (other["workspace_id"], other["result_revision"], target, "not_found"),
    ]:
        with pytest.raises(EngineError) as failure:
            engine.execute(
                mutation(
                    active,
                    revision,
                    "move",
                    "geometry.cad_translate",
                    {"object_id": target_id, "translation": {"value": [10, 0, 0], "unit": "mm"}},
                )
            )
        assert failure.value.code == expected
        assert engine.workspace(active)["main_revision"] == revision


@pytest.fixture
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


@pytest.mark.usefixtures("occ_worker")
def test_native_translation_retains_identity_siblings_and_source_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    workspace_id = workspace["workspace_id"]
    mesh = engine.execute(
        mutation(
            workspace_id,
            workspace["result_revision"],
            "mesh",
            "geometry.sphere",
            {"radius": 2, "unit": "mm"},
        )
    )
    cad = engine.execute(
        mutation(
            workspace_id,
            mesh["result_revision"],
            "cad",
            "geometry.cad_box",
            {"size": {"value": [20, 10, 5], "unit": "mm"}},
        )
    )
    source = engine.revision(workspace_id, cad["result_revision"])["document"]
    target_id = cad["outputs"]["cad"]["object_id"]
    source_path = engine.artifact(workspace_id, cad["outputs"]["cad"]["native_artifact_id"])
    source_bytes = source_path.read_bytes()
    first = engine.execute(
        mutation(
            workspace_id,
            cad["result_revision"],
            "move-one",
            "geometry.cad_translate",
            {"object_id": target_id, "translation": {"value": [30, -10, 5], "unit": "mm"}},
        )
    )
    second_request = mutation(
        workspace_id,
        first["result_revision"],
        "move-two",
        "geometry.cad_translate",
        {"object_id": target_id, "translation": {"value": [-5, 0, 0], "unit": "mm"}},
    )
    failed_worker = tmp_path / "failed-placement"
    failed_worker.write_text(
        f"#!{sys.executable}\nimport json, sys\nfrom pathlib import Path\nr = json.load(sys.stdin)\nPath(r['step_path']).write_text('partial STEP')\nraise SystemExit(9)\n",
        encoding="utf-8",
    )
    failed_worker.chmod(0o755)
    before_failure = set((tmp_path / "artifacts").iterdir())
    with monkeypatch.context() as patch:
        patch.setenv("UGDE_OCC_PYTHON", str(failed_worker))
        with pytest.raises(EngineError) as failure:
            engine.execute(second_request)
    assert failure.value.code == "backend_failure"
    assert engine.workspace(workspace_id)["main_revision"] == first["result_revision"]
    assert set((tmp_path / "artifacts").iterdir()) == before_failure
    second = Engine(tmp_path).execute(second_request)
    output = second["outputs"]["move-two"]
    assert output["object_id"] == target_id
    measured = output["measurements"]
    assert measured["volume_mm3"] == pytest.approx(1000, abs=1e-6)
    assert measured["bounds_mm"][0] == pytest.approx([25, -10, 5], abs=1e-6)
    assert measured["bounds_mm"][1] == pytest.approx([45, 0, 10], abs=1e-6)
    preview = trimesh.load(engine.artifact(workspace_id, output["artifact_id"]), force="mesh")
    assert preview.bounds[0] == pytest.approx([0.025, -0.01, 0.005], abs=1e-8)
    assert preview.bounds[1] == pytest.approx([0.045, 0, 0.01], abs=1e-8)
    document = engine.revision(workspace_id, second["result_revision"])["document"]
    assert document["objects"][0] == source["objects"][0]
    assert document["objects"][1]["primitive"] == "cad_box"
    assert document["objects"][1]["label"] == source["objects"][1]["label"]
    assert source_path.read_bytes() == source_bytes
    assert engine.execute(second_request) == second
    with pytest.raises(EngineError) as failure:
        engine.execute(
            mutation(
                workspace_id,
                second["result_revision"],
                "too-far",
                "geometry.cad_translate",
                {"object_id": target_id, "translation": {"value": [10000, 0, 0], "unit": "mm"}},
            )
        )
    assert failure.value.code == "invalid_input"
    assert engine.workspace(workspace_id)["main_revision"] == second["result_revision"]
    assert engine.revision(workspace_id, cad["result_revision"])["document"] == source
