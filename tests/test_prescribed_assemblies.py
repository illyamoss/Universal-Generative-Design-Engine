"""Independent acceptance of native prescribed assembly frames and CAD placement."""

from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError
from test_cad_import import native_python  # noqa: F401
from test_mesh_fields import execute, start

from design_engine.adapters.assembly import poses
from design_engine.adapters.opencascade import BackendFailure
from design_engine.application import EngineError
from design_engine.assembly_contracts import DefineAssemblyArguments
from design_engine.inspection_contracts import InspectRequest


def definition(kind: str = "fixed") -> dict:
    joint = {
        "id": "joint",
        "parent_id": "parent",
        "child_id": "child",
        "parent_frame": "mount",
        "child_frame": "mount",
        "kind": kind,
        "unit": "1",
        "position": 0,
    }
    if kind in {"revolute", "slider"}:
        joint.update(
            unit="deg" if kind == "revolute" else "mm",
            position=90 if kind == "revolute" else 4,
            lower=-180 if kind == "revolute" else -10,
            upper=180 if kind == "revolute" else 10,
        )
    elif kind == "ball":
        joint.update(unit="deg", position=[90, 0, 0], lower=[-180] * 3, upper=[180] * 3)
    return {
        "root_id": "parent",
        "root_pose": {"origin": [10, 0, 0]},
        "unit": "mm",
        "parts": [
            {"object_id": "parent", "frames": [{"name": "mount", "origin": [5, 0, 0]}]},
            {"object_id": "child", "frames": [{"name": "mount", "origin": [1, 0, 0]}]},
        ],
        "joints": [joint],
    }


@pytest.mark.usefixtures("native_python")
@pytest.mark.parametrize(
    ("kind", "translation", "point", "expected"),
    [
        ("fixed", [14, 0, 0], [0, 1, 0, 1], [14, 1, 0]),
        ("revolute", [15, -1, 0], [1, 0, 0, 1], [15, 0, 0]),
        ("slider", [14, 0, 4], [0, 0, 1, 1], [14, 0, 5]),
        ("ball", [14, 0, 0], [0, 1, 0, 1], [14, 0, 1]),
    ],
)
def test_native_joint_frames(
    kind: str, translation: list[int], point: list[int], expected: list[int]
) -> None:
    arguments = DefineAssemblyArguments.model_validate(definition(kind)).model_dump(mode="json")
    result = poses(arguments)
    matrix = np.array(result["poses"]["child"])
    assert matrix[:, 3] == pytest.approx(translation, abs=1e-9)
    assert matrix @ np.array(point) == pytest.approx(expected, abs=1e-9)


@pytest.mark.usefixtures("native_python")
def test_ball_rotation_order_is_explicit() -> None:
    arguments = definition("ball")
    arguments["joints"][0]["position"] = [90, 90, 0]
    result = poses(DefineAssemblyArguments.model_validate(arguments).model_dump(mode="json"))
    matrix = np.array(result["poses"]["child"])
    assert matrix[:, 3] == pytest.approx([15, -1, 0], abs=1e-9)
    assert matrix @ np.array([0, 1, 0, 1]) == pytest.approx([15, -1, 1], abs=1e-9)


@pytest.mark.parametrize("failure", ["loop", "missing_frame", "limit", "unit", "duplicate"])
def test_invalid_assembly_definitions_fail_before_native_work(failure: str) -> None:
    arguments = definition("revolute")
    joint = arguments["joints"][0]
    if failure == "loop":
        joint.update(parent_id="child", child_id="parent")
    elif failure == "missing_frame":
        joint["child_frame"] = "missing"
    elif failure == "limit":
        joint["position"] = 181
    elif failure == "unit":
        joint["unit"] = "mm"
    else:
        arguments["parts"].append(arguments["parts"][0])
    with pytest.raises(ValidationError):
        DefineAssemblyArguments.model_validate(arguments)


def scene(tmp_path: Path, kind: str = "fixed") -> tuple:
    engine, workspace, revision = start(tmp_path)
    identities = []
    for name in ("parent", "child"):
        created = execute(
            engine,
            workspace,
            revision,
            name,
            {
                "id": name,
                "name": "geometry.cad_box",
                "version": 1,
                "arguments": {"size": {"value": [2, 1, 1], "unit": "mm"}},
            },
        )
        identities.append(created["outputs"][name]["object_id"])
        revision = created["result_revision"]
    arguments = definition(kind)
    arguments["root_id"] = identities[0]
    for index, part in enumerate(arguments["parts"]):
        part["object_id"] = identities[index]
    arguments["joints"][0].update(parent_id=identities[0], child_id=identities[1])
    return engine, workspace, revision, identities, arguments


def assembly_operation(name: str, arguments: dict, key: str) -> dict:
    return {"id": key, "name": name, "version": 1, "arguments": arguments}


@pytest.mark.usefixtures("native_python")
@pytest.mark.parametrize("kind", ["fixed", "revolute", "slider", "ball"])
def test_assembly_places_native_parts_and_preserves_sources(tmp_path: Path, kind: str) -> None:
    engine, workspace, revision, identities, arguments = scene(tmp_path, kind)
    source = engine.revision(workspace, revision)["document"]
    originals = {
        obj["id"]: engine.artifact(workspace, obj["native_artifact_id"]).read_bytes()
        for obj in source["objects"]
    }
    result = execute(
        engine,
        workspace,
        revision,
        "define",
        assembly_operation("assembly.define", arguments, "define"),
    )
    assert (
        execute(
            engine,
            workspace,
            revision,
            "define",
            assembly_operation("assembly.define", arguments, "define"),
        )
        == result
    )
    document = engine.revision(workspace, result["result_revision"])["document"]
    assert [obj["id"] for obj in document["objects"]] == identities
    assert document["objects"][0]["measurements"]["bounds_mm"][0] == pytest.approx(
        [10, 0, 0], abs=1e-6
    )
    expected = {
        "fixed": [[14, 0, 0], [16, 1, 1]],
        "revolute": [[14, -1, 0], [15, 1, 1]],
        "slider": [[14, 0, 4], [16, 1, 5]],
        "ball": [[14, -1, 0], [16, 0, 1]],
    }[kind]
    assert np.array(document["objects"][1]["measurements"]["bounds_mm"]) == pytest.approx(
        np.array(expected), abs=1e-6
    )
    for obj in document["objects"]:
        assert obj["measurements"]["volume_mm3"] == pytest.approx(2, abs=1e-6)
        assert (
            engine.artifact(
                workspace, document["assembly"]["reference_artifacts"][obj["id"]]
            ).read_bytes()
            == originals[obj["id"]]
        )


@pytest.mark.usefixtures("native_python")
def test_reconfiguration_is_absolute_and_checks_interference(tmp_path: Path) -> None:
    engine, workspace, revision, identities, arguments = scene(tmp_path, "slider")
    arguments["parts"][0]["frames"][0]["origin"] = [1, 0, 0]
    arguments["joints"][0]["position"] = 0
    defined = execute(
        engine,
        workspace,
        revision,
        "define",
        assembly_operation("assembly.define", arguments, "define"),
    )
    query = InspectRequest.model_validate(
        {
            "workspace_id": workspace,
            "source_revision": defined["result_revision"],
            "idempotency_key": "interference",
            "operation": {
                "id": "check",
                "name": "inspection.cad_clearance",
                "arguments": {"target_id": identities[0], "tool_id": identities[1], "unit": "mm"},
            },
        }
    )
    assert engine.inspect(query)["outputs"]["check"]["measurements"][
        "intersection_volume_mm3"
    ] == pytest.approx(2, abs=1e-6)
    assembly_query = InspectRequest.model_validate(
        {
            "workspace_id": workspace,
            "source_revision": defined["result_revision"],
            "idempotency_key": "all-pairs",
            "operation": {
                "id": "check",
                "name": "inspection.assembly_interference",
                "arguments": {"unit": "mm"},
            },
        }
    )
    all_pairs = engine.inspect(assembly_query)["outputs"]["check"]["measurements"]
    assert all_pairs["status"] == "fail"
    assert len(all_pairs["pairs"]) == 1
    assert all_pairs["continuous_motion_evaluated"] is False
    revision = defined["result_revision"]
    for index, position in enumerate((5, 2, 5)):
        result = execute(
            engine,
            workspace,
            revision,
            f"config-{index}",
            assembly_operation(
                "assembly.configure",
                {"positions": {"joint": {"value": position, "unit": "mm"}}, "unit": "mm"},
                f"config-{index}",
            ),
        )
        document = engine.revision(workspace, result["result_revision"])["document"]
        assert document["objects"][1]["measurements"]["bounds_mm"][0] == pytest.approx(
            [10, 0, position], abs=1e-6
        )
        revision = result["result_revision"]
    assembly_query = assembly_query.model_copy(
        update={"source_revision": revision, "idempotency_key": "separated"}
    )
    assert engine.inspect(assembly_query)["outputs"]["check"]["measurements"]["status"] == "pass"
    relocated = execute(
        engine,
        workspace,
        revision,
        "root",
        assembly_operation(
            "assembly.configure", {"root_pose": {"origin": [20, 0, 0]}, "unit": "mm"}, "root"
        ),
    )
    document = engine.revision(workspace, relocated["result_revision"])["document"]
    assert document["objects"][0]["measurements"]["bounds_mm"][0] == pytest.approx(
        [20, 0, 0], abs=1e-6
    )
    assert document["objects"][1]["measurements"]["bounds_mm"][0] == pytest.approx(
        [20, 0, 5], abs=1e-6
    )


@pytest.mark.usefixtures("native_python")
def test_configuration_rejects_stale_geometry_and_invalid_limits(tmp_path: Path) -> None:
    engine, workspace, revision, identities, arguments = scene(tmp_path, "revolute")
    defined = execute(
        engine,
        workspace,
        revision,
        "define",
        assembly_operation("assembly.define", arguments, "define"),
    )
    revision = defined["result_revision"]
    for value, unit in ((181, "deg"), (10, "mm")):
        with pytest.raises(EngineError) as failure:
            execute(
                engine,
                workspace,
                revision,
                f"bad-{unit}",
                assembly_operation(
                    "assembly.configure",
                    {"positions": {"joint": {"value": value, "unit": unit}}, "unit": "mm"},
                    "bad",
                ),
            )
        assert failure.value.code == "invalid_input"
        assert engine.workspace(workspace)["main_revision"] == revision
    moved = execute(
        engine,
        workspace,
        revision,
        "edit",
        {
            "id": "edit",
            "name": "geometry.cad_translate",
            "version": 1,
            "arguments": {
                "object_id": identities[1],
                "translation": {"value": [1, 0, 0], "unit": "mm"},
            },
        },
    )
    with pytest.raises(EngineError) as failure:
        execute(
            engine,
            workspace,
            moved["result_revision"],
            "stale",
            assembly_operation("assembly.configure", {"unit": "mm"}, "stale"),
        )
    assert failure.value.code == "dependency_error"


@pytest.mark.usefixtures("native_python")
def test_parameter_rebuild_replays_assembly_positions(tmp_path: Path) -> None:
    engine, workspace, revision, identities, arguments = scene(tmp_path, "revolute")
    arguments["joints"][0]["position"] = 0
    defined = execute(
        engine,
        workspace,
        revision,
        "define",
        assembly_operation("assembly.define", arguments, "define"),
    )
    parameter = execute(
        engine,
        workspace,
        defined["result_revision"],
        "parameter",
        {
            "id": "parameter",
            "name": "document.set_parameter",
            "version": 1,
            "arguments": {"name": "theta", "definition": {"value": 90, "unit": "deg"}},
        },
    )
    configured = execute(
        engine,
        workspace,
        parameter["result_revision"],
        "configure",
        assembly_operation(
            "assembly.configure",
            {
                "positions": {"joint": {"value": {"parameter": "theta"}, "unit": "deg"}},
                "unit": "mm",
            },
            "configure",
        ),
    )
    updated = execute(
        engine,
        workspace,
        configured["result_revision"],
        "parameter-update",
        {
            "id": "parameter-update",
            "name": "document.set_parameter",
            "version": 1,
            "arguments": {"name": "theta", "definition": {"value": 180, "unit": "deg"}},
        },
    )
    document = engine.revision(workspace, updated["result_revision"])["document"]
    assert document["objects"][1]["id"] == identities[1]
    assert np.array(document["objects"][1]["measurements"]["bounds_mm"]) == pytest.approx(
        np.array([[14, -1, 0], [16, 0, 1]]), abs=1e-6
    )
    assert document["assembly"]["definition"]["joints"][0]["position"] == 180


@pytest.mark.usefixtures("native_python")
def test_nested_joint_transform_composition(tmp_path: Path) -> None:
    engine, workspace, revision, identities, arguments = scene(tmp_path, "revolute")
    extra = execute(
        engine,
        workspace,
        revision,
        "extra",
        {
            "id": "extra",
            "name": "geometry.cad_box",
            "version": 1,
            "arguments": {"size": {"value": [2, 1, 1], "unit": "mm"}},
        },
    )
    extra_id = extra["outputs"]["extra"]["object_id"]
    arguments["parts"][1]["frames"].append({"name": "tip", "origin": [3, 0, 0]})
    arguments["parts"].append(
        {"object_id": extra_id, "frames": [{"name": "mount", "origin": [1, 0, 0]}]}
    )
    arguments["joints"].append(
        {
            "id": "nested",
            "parent_id": identities[1],
            "child_id": extra_id,
            "parent_frame": "tip",
            "child_frame": "mount",
            "kind": "slider",
            "unit": "mm",
            "position": 4,
            "lower": 0,
            "upper": 10,
        }
    )
    result = execute(
        engine,
        workspace,
        extra["result_revision"],
        "define",
        assembly_operation("assembly.define", arguments, "define"),
    )
    obj = engine.revision(workspace, result["result_revision"])["document"]["objects"][2]
    assert np.array(obj["measurements"]["bounds_mm"]) == pytest.approx(
        np.array([[14, 1, 4], [15, 3, 5]]), abs=1e-6
    )
    query = InspectRequest.model_validate(
        {
            "workspace_id": workspace,
            "source_revision": result["result_revision"],
            "idempotency_key": "all-pairs",
            "operation": {
                "id": "check",
                "name": "inspection.assembly_interference",
                "arguments": {"unit": "mm", "minimum_clearance": 10},
            },
        }
    )
    evidence = engine.inspect(query)["outputs"]["check"]["measurements"]
    assert len(evidence["pairs"]) == 3
    assert evidence["status"] == "fail"


@pytest.mark.usefixtures("native_python")
def test_failed_part_placement_never_publishes_partial_assembly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import design_engine.application as application

    engine, workspace, revision, _, arguments = scene(tmp_path)
    operation = assembly_operation("assembly.define", arguments, "define")
    before = sorted(path.name for path in (tmp_path / "artifacts").iterdir())
    actual = application.create_solid

    def failed_second(primitive: str, parameters: dict, step: Path, stl: Path) -> dict:
        if primitive == "cad_transform_matrix" and step.name == "1.step":
            raise BackendFailure("Second part failed")
        return actual(primitive, parameters, step, stl)

    with monkeypatch.context() as failing:
        failing.setattr(application, "create_solid", failed_second)
        with pytest.raises(EngineError) as error:
            execute(engine, workspace, revision, "retry", operation)
        assert error.value.code == "backend_failure"
    assert engine.workspace(workspace)["main_revision"] == revision
    assert sorted(path.name for path in (tmp_path / "artifacts").iterdir()) == before
    retried = execute(engine, workspace, revision, "retry", operation)
    assert retried["status"] == "succeeded"
