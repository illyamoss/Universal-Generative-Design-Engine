"""Independent geometric expectations for native world-frame rotation."""

import copy
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh
from test_composition import mutation, occ_worker  # noqa: F401

from design_engine.application import Engine, EngineError
from design_engine.registry import OPERATIONS


def arguments(target: str) -> dict[str, Any]:
    return {
        "object_id": target,
        "axis": [0, 0, 0.5],
        "pivot": {"value": [0, 0, 0], "unit": "mm"},
        "angle": {"value": 90, "unit": "deg"},
    }


@pytest.mark.usefixtures("occ_worker")
@pytest.mark.parametrize(
    ("axis", "pivot", "angle", "bounds"),
    [
        ([0, 0, 0.5], [0, 0, 0], 90, [[-10, 0, 0], [0, 20, 5]]),
        ([0, 0, 1], [0, 0, 0], -90, [[0, -20, 0], [10, 0, 5]]),
        ([0, 0, -1], [0, 0, 0], 90, [[0, -20, 0], [10, 0, 5]]),
        ([1, 1, 0], [0, 0, 0], 180, [[0, 0, -5], [10, 20, 0]]),
        ([0, 0, 1], [10, 5, 0], 90, [[5, -5, 0], [15, 15, 5]]),
        ([1, 0, 0], [0, 0, 0], 0, [[0, 0, 0], [20, 10, 5]]),
    ],
)
def test_rotation_geometry_and_order(
    tmp_path: Path, axis: list[int], pivot: list[int], angle: int, bounds: list[list[int]]
) -> None:
    engine = Engine(tmp_path)
    ws = engine.create_workspace("start")
    wid = ws["workspace_id"]
    mesh = engine.execute(
        mutation(
            wid, ws["result_revision"], "sibling", "geometry.sphere", {"radius": 1, "unit": "mm"}
        )
    )
    cad = engine.execute(
        mutation(
            wid,
            mesh["result_revision"],
            "box",
            "geometry.cad_box",
            {"size": {"value": [20, 10, 5], "unit": "mm"}},
        )
    )
    before = engine.revision(wid, cad["result_revision"])["document"]
    target = cad["outputs"]["box"]["object_id"]
    source = engine.artifact(wid, cad["outputs"]["box"]["native_artifact_id"])
    source_bytes = source.read_bytes()
    args = arguments(target)
    args.update(
        axis=axis, pivot={"value": pivot, "unit": "mm"}, angle={"value": angle, "unit": "deg"}
    )
    request = mutation(wid, cad["result_revision"], "rotate", "geometry.cad_rotate", args)
    result = engine.execute(request)
    output = result["outputs"]["rotate"]
    assert output["measurements"]["volume_mm3"] == pytest.approx(1000)
    assert output["measurements"]["solid_count"] == 1
    np.testing.assert_allclose(output["measurements"]["bounds_mm"], bounds, atol=1e-6)
    preview = trimesh.load(engine.artifact(wid, output["artifact_id"]), force="mesh")
    assert preview.is_watertight
    assert preview.volume == pytest.approx(1e-6)
    np.testing.assert_allclose(preview.bounds, np.array(bounds) / 1000, atol=1e-8)
    after = engine.revision(wid, result["result_revision"])["document"]
    assert after["objects"][0] == before["objects"][0]
    assert after["objects"][1]["id"] == target
    assert after["objects"][1]["primitive"] == "cad_box"
    assert after["operations"][-1]["parameters"]["angle"] == args["angle"]
    assert source.read_bytes() == source_bytes
    assert Engine(tmp_path).execute(request) == result
    moved = engine.execute(
        mutation(
            wid,
            result["result_revision"],
            "move",
            "geometry.cad_translate",
            {"object_id": target, "translation": {"value": [3, 4, 5], "unit": "mm"}},
        )
    )
    np.testing.assert_allclose(
        moved["outputs"]["move"]["measurements"]["bounds_mm"],
        np.array(bounds) + [3, 4, 5],
        atol=1e-6,
    )


@pytest.mark.parametrize(
    "patch",
    [
        {"axis": [0, 0, 0]},
        {"axis": [1e-10, 0, 0]},
        {"axis": [2, 0, 0]},
        {"axis": [0, float("nan"), 1]},
        {"axis": [0, 1]},
        {"angle": {"value": 361, "unit": "deg"}},
        {"angle": {"value": 1, "unit": "rad"}},
        {"pivot": {"value": [0, 0, 0], "unit": "m"}},
    ],
)
def test_invalid_contract_is_atomic(tmp_path: Path, patch: dict[str, Any]) -> None:
    engine = Engine(tmp_path)
    ws = engine.create_workspace("start")
    args = arguments("missing") | patch
    with pytest.raises(EngineError) as failure:
        engine.execute(
            mutation(
                ws["workspace_id"], ws["result_revision"], "rotate", "geometry.cad_rotate", args
            )
        )
    assert failure.value.code == "invalid_input"
    assert engine.workspace(ws["workspace_id"])["main_revision"] == ws["result_revision"]
    assert not list((tmp_path / "artifacts").iterdir())


@pytest.mark.usefixtures("occ_worker")
def test_failure_recovery_and_budget(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    engine = Engine(tmp_path)
    ws = engine.create_workspace("start")
    wid = ws["workspace_id"]
    cad = engine.execute(
        mutation(
            wid,
            ws["result_revision"],
            "box",
            "geometry.cad_box",
            {"size": {"value": [20, 10, 5], "unit": "mm"}},
        )
    )
    revision = cad["result_revision"]
    args = arguments(cad["outputs"]["box"]["object_id"])
    request = mutation(wid, revision, "rotate", "geometry.cad_rotate", args)
    worker = tmp_path / "failed-worker"
    worker.write_text(
        f'#!{sys.executable}\nimport json,sys\nfrom pathlib import Path\nr=json.load(sys.stdin)\nPath(r["step_path"]).write_text("partial")\nsys.exit(9)\n'
    )
    worker.chmod(0o755)
    saved = set((tmp_path / "artifacts").iterdir())
    with monkeypatch.context() as patch:
        patch.setenv("UGDE_OCC_PYTHON", str(worker))
        with pytest.raises(EngineError) as failure:
            engine.execute(request)
    assert failure.value.code == "backend_failure"
    assert set((tmp_path / "artifacts").iterdir()) == saved
    assert engine.workspace(wid)["main_revision"] == revision
    excessive = copy.deepcopy(args)
    excessive["pivot"]["value"] = [10000, 10000, 0]
    excessive["angle"]["value"] = 180
    with pytest.raises(EngineError) as failure:
        engine.execute(mutation(wid, revision, "budget", "geometry.cad_rotate", excessive))
    assert failure.value.code == "invalid_input"
    assert engine.workspace(wid)["main_revision"] == revision
    assert set((tmp_path / "artifacts").iterdir()) == saved
    assert engine.execute(request)["result_revision"] != revision


def test_registry_and_target_boundaries(tmp_path: Path) -> None:
    schema = OPERATIONS[("geometry.cad_rotate", 1)].capability()["input_schema"]
    assert set(schema["required"]) == {"object_id", "axis", "pivot", "angle"}
    engine = Engine(tmp_path)
    ws = engine.create_workspace("start")
    mesh = engine.execute(
        mutation(
            ws["workspace_id"],
            ws["result_revision"],
            "mesh",
            "geometry.box",
            {"size": {"value": [2, 3, 4], "unit": "mm"}},
        )
    )
    for target, code in [
        ("missing", "not_found"),
        (mesh["outputs"]["mesh"]["object_id"], "unsupported_operation"),
    ]:
        with pytest.raises(EngineError) as failure:
            engine.execute(
                mutation(
                    ws["workspace_id"],
                    mesh["result_revision"],
                    "rotate",
                    "geometry.cad_rotate",
                    arguments(target),
                )
            )
        assert failure.value.code == code
        assert engine.workspace(ws["workspace_id"])["main_revision"] == mesh["result_revision"]
