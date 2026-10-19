"""Independent analytic and recovery acceptance for native solid features."""

import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import trimesh
from fastapi.testclient import TestClient
from mcp.types import LATEST_PROTOCOL_VERSION
from test_batches import batch, obj, op, workspace
from test_composition import occ_worker  # noqa: F401
from test_parameters import counts

from design_engine.api.server import build_app
from design_engine.application import Engine, EngineError
from design_engine.registry import ADVANCED_CAD_MODELS


@pytest.mark.usefixtures("occ_worker")
def test_circular_sweep_matches_exact_quarter_torus_and_roundtrips(tmp_path: Path):
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    result = engine.execute(
        batch(
            wid,
            initial,
            "round-passage",
            [
                op(
                    "passage",
                    "geometry.cad_sweep",
                    profile_radius=2,
                    path=[[10, 0, 0], [math.sqrt(50), math.sqrt(50), 0], [0, 10, 0]],
                    curve="arc",
                    profile_x=[0, 0, 1],
                    trihedron="frenet",
                    transition="round",
                    unit="mm",
                )
            ],
        )
    )
    inspect_output(
        engine, wid, result, "passage", 20 * math.pi**2, [[0, 0, -2], [12, 12, 2]], mesh_error=0.01
    )


@pytest.mark.parametrize(
    "profiles", [{}, {"profile_radius": 2, "profile": [[0, 0], [1, 0], [0, 1]]}]
)
def test_sweep_requires_one_explicit_profile_kind(profiles):
    from design_engine.cad_contracts import CadSweepArguments

    with pytest.raises(ValueError, match="exactly one"):
        CadSweepArguments.model_validate(
            {
                **profiles,
                "path": [[0, 0, 0], [0, 0, 10]],
                "curve": "polyline",
                "profile_x": [1, 0, 0],
                "trihedron": "frenet",
                "transition": "round",
                "unit": "mm",
            }
        )


def query(center: list[float] | None, count: int = 1) -> list[dict[str, Any]]:
    return [{"center": center, "expected_count": count, "unit": "mm"}]


def plane(x: float = 7, normal: list[float] | None = None) -> dict[str, Any]:
    return {"origin": {"value": [x, 0, 0], "unit": "mm"}, "normal": normal or [1, 0, 0]}


def box_step() -> dict[str, Any]:
    return op("box", "geometry.cad_box", size={"value": [20, 20, 10], "unit": "mm"})


def inspect_output(
    engine: Engine,
    wid: str,
    result: dict[str, Any],
    key: str,
    volume: float,
    bounds: list[list[float]],
    solids: int = 1,
    mesh_error: float = 3e-3,
) -> dict[str, Any]:
    output = result["outputs"][key]
    measurements = output["measurements"]
    assert measurements["volume_mm3"] == pytest.approx(volume, rel=1e-7, abs=1e-6)
    assert measurements["solid_count"] == solids
    np.testing.assert_allclose(measurements["bounds_mm"], bounds, atol=1e-6)
    assert (
        engine.artifact(wid, output["native_artifact_id"]).read_bytes().startswith(b"ISO-10303-21;")
    )
    scene = trimesh.load(engine.artifact(wid, output["artifact_id"]), force="scene")
    assert len(scene.geometry) == solids
    for mesh in scene.geometry.values():
        assert mesh.is_watertight and mesh.volume > 0
    assert sum(mesh.volume for mesh in scene.geometry.values()) == pytest.approx(
        volume * 1e-9, rel=mesh_error
    )
    np.testing.assert_allclose(scene.bounds, np.array(bounds) / 1000, atol=2e-5)
    return output


@pytest.mark.usefixtures("occ_worker")
@pytest.mark.parametrize(
    ("name", "arguments", "volume", "bounds", "solids"),
    [
        (
            "fillet",
            {"edges": query([0, 0, 5]), "radius": 2, "unit": "mm"},
            4000 - 10 * (4 - math.pi),
            [[0, 0, 0], [20, 20, 10]],
            1,
        ),
        (
            "chamfer",
            {"edges": query([0, 0, 5]), "distance": 2, "unit": "mm"},
            3980,
            [[0, 0, 0], [20, 20, 10]],
            1,
        ),
        (
            "shell",
            {"faces": query([10, 10, 10]), "thickness": -2, "unit": "mm"},
            4000 - 16 * 16 * 8,
            [[0, 0, 0], [20, 20, 10]],
            1,
        ),
        (
            "shell",
            {"faces": query([10, 10, 10]), "thickness": 2, "unit": "mm"},
            24 * 24 * 12 - 4000,
            [[-2, -2, -2], [22, 22, 10]],
            1,
        ),
        (
            "offset",
            {"distance": 2, "join": "intersection", "unit": "mm"},
            24 * 24 * 14,
            [[-2, -2, -2], [22, 22, 12]],
            1,
        ),
        (
            "offset",
            {"distance": -2, "join": "intersection", "unit": "mm"},
            16 * 16 * 6,
            [[2, 2, 2], [18, 18, 8]],
            1,
        ),
        (
            "offset",
            {"distance": 2, "join": "arc", "unit": "mm"},
            4000 + 1600 * 2 + math.pi * 50 * 4 + 4 / 3 * math.pi * 8,
            [[-2, -2, -2], [22, 22, 12]],
            1,
        ),
        (
            "linear_array",
            {"step": {"value": [25, 0, 0], "unit": "mm"}, "count": 3},
            12000,
            [[0, 0, 0], [70, 20, 10]],
            3,
        ),
        ("mirror", {"plane": plane(0)}, 4000, [[-20, 0, 0], [0, 20, 10]], 1),
        ("mirror", {"plane": plane(5)}, 4000, [[-10, 0, 0], [10, 20, 10]], 1),
        ("split", {"plane": plane()}, 4000, [[0, 0, 0], [20, 20, 10]], 2),
        ("trim", {"plane": plane(), "side": "positive"}, 2600, [[7, 0, 0], [20, 20, 10]], 1),
        ("trim", {"plane": plane(), "side": "negative"}, 1400, [[0, 0, 0], [7, 20, 10]], 1),
        ("sew", {}, 4000, [[0, 0, 0], [20, 20, 10]], 1),
    ],
)
def test_solid_feature_analytic_geometry_and_interchange(
    tmp_path: Path,
    name: str,
    arguments: dict[str, Any],
    volume: float,
    bounds: list[list[float]],
    solids: int,
) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    request = batch(
        wid,
        initial,
        "feature",
        [box_step(), op("feature", f"geometry.cad_{name}", object_id=obj("box"), **arguments)],
    )
    result = engine.execute(request)
    output = inspect_output(engine, wid, result, "feature", volume, bounds, solids)
    assert output["object_id"] == result["outputs"]["box"]["object_id"]
    assert engine.revision(wid, initial)["document"]["objects"] == []
    assert len(engine.revision(wid, result["result_revision"])["document"]["objects"]) == 1
    assert Engine(tmp_path).execute(request) == result


@pytest.mark.usefixtures("occ_worker")
@pytest.mark.parametrize(
    ("name", "arguments", "volume", "bounds"),
    [
        (
            "cone",
            {"bottom_radius": 4, "top_radius": 2, "height": 10},
            280 * math.pi / 3,
            [[-4, -4, 0], [4, 4, 10]],
        ),
        (
            "cone",
            {"bottom_radius": 4, "top_radius": 0, "height": 9},
            48 * math.pi,
            [[-4, -4, 0], [4, 4, 9]],
        ),
        (
            "cone",
            {"bottom_radius": 0, "top_radius": 4, "height": 9},
            48 * math.pi,
            [[-4, -4, 0], [4, 4, 9]],
        ),
        (
            "torus",
            {"major_radius": 10, "minor_radius": 2},
            80 * math.pi**2,
            [[-12, -12, -2], [12, 12, 2]],
        ),
    ],
)
def test_new_analytic_primitives(
    tmp_path: Path, name: str, arguments: dict[str, Any], volume: float, bounds: list[list[float]]
) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    request = batch(
        wid, initial, "primitive", [op("body", f"geometry.cad_{name}", unit="mm", **arguments)]
    )
    result = engine.execute(request)
    inspect_output(engine, wid, result, "body", volume, bounds)
    assert Engine(tmp_path).execute(request) == result


def sweep_arguments(
    curve: str = "polyline",
    path: list[list[float]] | None = None,
    transition: str = "right",
    trihedron: str = "corrected_frenet",
) -> dict[str, Any]:
    return {
        "profile": [[-1, -1], [1, -1], [1, 1], [-1, 1]],
        "path": path or [[0, 0, 0], [0, 0, 10]],
        "curve": curve,
        "profile_x": [1, 0, 0],
        "transition": transition,
        "trihedron": trihedron,
        "unit": "mm",
    }


@pytest.mark.usefixtures("occ_worker")
@pytest.mark.parametrize("trihedron", ["frenet", "corrected_frenet"])
@pytest.mark.parametrize("transition", ["right", "round"])
@pytest.mark.parametrize("curve", ["polyline", "spline", "arc"])
def test_sweep_native_frames_and_paths(
    tmp_path: Path, trihedron: str, transition: str, curve: str
) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    if curve == "arc":
        path = [[0, 0, 0], [0, 10 - 10 / math.sqrt(2), 10 / math.sqrt(2)], [0, 10, 10]]
        volume, bounds = 20 * math.pi, [[-1, -1, 0], [1, 10, 11]]
    else:
        path = [[0, 0, 0], [0, 0, 10]]
        volume, bounds = 40, [[-1, -1, 0], [1, 1, 10]]
    result = engine.execute(
        batch(
            wid,
            initial,
            "sweep",
            [
                op(
                    "sweep",
                    "geometry.cad_sweep",
                    **sweep_arguments(curve, path, transition, trihedron),
                )
            ],
        )
    )
    inspect_output(engine, wid, result, "sweep", volume, bounds)


@pytest.mark.usefixtures("occ_worker")
@pytest.mark.parametrize("transition", ["right", "round"])
def test_bent_polyline_sweep(tmp_path: Path, transition: str) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    result = engine.execute(
        batch(
            wid,
            initial,
            "bent",
            [
                op(
                    "sweep",
                    "geometry.cad_sweep",
                    **sweep_arguments(
                        path=[[0, 0, 0], [0, 0, 10], [0, 10, 10]], transition=transition
                    ),
                )
            ],
        )
    )
    # The round outer corner removes a unit square less its quarter disk, over width 2.
    volume = 80 if transition == "right" else 80 - 2 * (1 - math.pi / 4)
    inspect_output(engine, wid, result, "sweep", volume, [[-1, -1, 0], [1, 10, 11]])


@pytest.mark.usefixtures("occ_worker")
@pytest.mark.parametrize("angle", [90, -90])
def test_circular_array_and_downstream_placement(tmp_path: Path, angle: float) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    result = engine.execute(
        batch(
            wid,
            initial,
            "circle",
            [
                op("body", "geometry.cad_box", size={"value": [2, 2, 2], "unit": "mm"}),
                op(
                    "move",
                    "geometry.cad_translate",
                    object_id=obj("body"),
                    translation={"value": [10, 0, 0], "unit": "mm"},
                ),
                op(
                    "array",
                    "geometry.cad_circular_array",
                    object_id=obj("move"),
                    axis=[0, 0, 1],
                    pivot={"value": [0, 0, 0], "unit": "mm"},
                    count=4,
                    step_angle={"value": angle, "unit": "deg"},
                ),
                op(
                    "moveall",
                    "geometry.cad_translate",
                    object_id=obj("array"),
                    translation={"value": [3, 4, 5], "unit": "mm"},
                ),
            ],
        )
    )
    inspect_output(engine, wid, result, "array", 32, [[-12, -12, 0], [12, 12, 2]], 4)
    inspect_output(engine, wid, result, "moveall", 32, [[-9, -8, 5], [15, 16, 7]], 4)


@pytest.mark.usefixtures("occ_worker")
@pytest.mark.parametrize(
    ("name", "arguments", "code"),
    [
        (
            "fillet",
            {"edges": query([99, 99, 99]), "radius": 2, "unit": "mm"},
            "selection_not_found",
        ),
        ("fillet", {"edges": query(None, 1), "radius": 2, "unit": "mm"}, "selection_ambiguous"),
        (
            "chamfer",
            {"edges": query([0, 0, 5]) * 2, "distance": 2, "unit": "mm"},
            "selection_ambiguous",
        ),
        (
            "shell",
            {"faces": query([10, 10, 10], 2), "thickness": -2, "unit": "mm"},
            "selection_ambiguous",
        ),
        (
            "shell",
            {"faces": query([99, 99, 99]), "thickness": -2, "unit": "mm"},
            "selection_not_found",
        ),
        ("fillet", {"edges": query([0, 0, 5]), "radius": 100, "unit": "mm"}, "invalid_input"),
        ("chamfer", {"edges": query([0, 0, 5]), "distance": 100, "unit": "mm"}, "invalid_input"),
        ("offset", {"distance": -100, "join": "intersection", "unit": "mm"}, "invalid_input"),
        (
            "linear_array",
            {"step": {"value": [10, 0, 0], "unit": "mm"}, "count": 3},
            "invalid_input",
        ),
        (
            "linear_array",
            {"step": {"value": [20, 0, 0], "unit": "mm"}, "count": 2},
            "invalid_input",
        ),
        (
            "linear_array",
            {"step": {"value": [10000, 0, 0], "unit": "mm"}, "count": 2},
            "invalid_input",
        ),
        (
            "circular_array",
            {
                "axis": [0, 0, 1],
                "pivot": {"value": [0, 0, 0], "unit": "mm"},
                "step_angle": {"value": 360, "unit": "deg"},
                "count": 2,
            },
            "invalid_input",
        ),
        ("split", {"plane": plane(50)}, "invalid_input"),
        ("trim", {"plane": plane(50), "side": "positive"}, "empty_result"),
    ],
)
def test_native_failure_and_selection_errors_are_atomic(
    tmp_path: Path, name: str, arguments: dict[str, Any], code: str
) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    saved = counts(engine)
    request = batch(
        wid,
        initial,
        "attempt",
        [box_step(), op("bad", f"geometry.cad_{name}", object_id=obj("box"), **arguments)],
    )
    with pytest.raises(EngineError) as failure:
        engine.execute(request)
    assert failure.value.code == code
    assert failure.value.operation_id == "bad"
    assert "Traceback" not in str(failure.value)
    assert counts(engine) == saved
    assert engine.workspace(wid)["main_revision"] == initial
    assert not list((tmp_path / "artifacts").iterdir())
    corrected = batch(
        wid,
        initial,
        "attempt",
        [
            box_step(),
            op(
                "good",
                "geometry.cad_chamfer",
                object_id=obj("box"),
                edges=query([0, 0, 5]),
                distance=2,
                unit="mm",
            ),
        ],
    )
    result = engine.execute(corrected)
    inspect_output(engine, wid, result, "good", 3980, [[0, 0, 0], [20, 20, 10]])
    assert Engine(tmp_path).execute(corrected) == result


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("cone", {"bottom_radius": 0, "top_radius": 0, "height": 5, "unit": "mm"}),
        ("cone", {"bottom_radius": 4, "top_radius": 4, "height": 5, "unit": "mm"}),
        ("torus", {"major_radius": 2, "minor_radius": 4, "unit": "mm"}),
        ("torus", {"major_radius": math.inf, "minor_radius": 1, "unit": "mm"}),
        ("fillet", {"object_id": "x", "edges": query(None, 12), "radius": 0, "unit": "mm"}),
        ("chamfer", {"object_id": "x", "edges": query(None, 12), "distance": 1, "unit": "m"}),
        ("shell", {"object_id": "x", "faces": query(None, 1), "thickness": 0, "unit": "mm"}),
        ("offset", {"object_id": "x", "distance": 0, "join": "arc", "unit": "mm"}),
        (
            "linear_array",
            {"object_id": "x", "step": {"value": [0, 0, 0], "unit": "mm"}, "count": 3},
        ),
        (
            "linear_array",
            {"object_id": "x", "step": {"value": [1, 0, 0], "unit": "mm"}, "count": 33},
        ),
        (
            "linear_array",
            {"object_id": "x", "step": {"value": [1, 0, 0], "unit": "mm"}, "count": 2.5},
        ),
        (
            "circular_array",
            {
                "object_id": "x",
                "axis": [0, 0, 0],
                "pivot": {"value": [0, 0, 0], "unit": "mm"},
                "step_angle": {"value": 90, "unit": "deg"},
                "count": 4,
            },
        ),
        ("mirror", {"object_id": "x", "plane": plane(normal=[0, 0, 0])}),
        ("trim", {"object_id": "x", "plane": plane(), "side": "auto"}),
        ("sweep", sweep_arguments() | {"profile_x": [0, 0, 0]}),
        ("sweep", sweep_arguments() | {"path": [[0, 0, 0], [0, 0, 0]]}),
        ("sweep", sweep_arguments() | {"curve": "arc"}),
        ("sew", {"object_id": "x", "repair": True}),
    ],
)
def test_invalid_advanced_contracts_publish_nothing(
    tmp_path: Path, name: str, arguments: dict[str, Any]
) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    saved = counts(engine)
    with pytest.raises(EngineError) as failure:
        engine.execute(
            batch(wid, initial, "invalid", [op("bad", f"geometry.cad_{name}", **arguments)])
        )
    assert failure.value.code == "invalid_input"
    assert counts(engine) == saved
    assert not list((tmp_path / "artifacts").iterdir())


@pytest.mark.usefixtures("occ_worker")
@pytest.mark.parametrize(
    "patch",
    [
        {"profile_x": [0, 0, 1]},
        {"profile": [[0, 0], [1, 0], [2, 0]]},
        {"path": [[0, 0, 0], [0, 0, 1e-7]]},
        {"curve": "arc", "path": [[0, 0, 0], [0, 0, 5], [0, 0, 10]]},
    ],
)
def test_invalid_native_sweeps_can_retry(tmp_path: Path, patch: dict[str, Any]) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    saved = counts(engine)
    with pytest.raises(EngineError) as failure:
        engine.execute(
            batch(
                wid,
                initial,
                "sweep",
                [op("bad", "geometry.cad_sweep", **(sweep_arguments() | patch))],
            )
        )
    assert failure.value.code == "invalid_input"
    assert counts(engine) == saved
    assert not list((tmp_path / "artifacts").iterdir())
    result = engine.execute(
        batch(wid, initial, "sweep", [op("good", "geometry.cad_sweep", **sweep_arguments())])
    )
    inspect_output(engine, wid, result, "good", 40, [[-1, -1, 0], [1, 1, 10]])


@pytest.mark.usefixtures("occ_worker")
def test_advanced_features_reject_mesh_sources(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    mesh = engine.execute(
        batch(
            wid,
            initial,
            "mesh",
            [op("mesh", "geometry.box", size={"value": [20, 20, 10], "unit": "mm"})],
        )
    )
    revision, oid = mesh["result_revision"], mesh["outputs"]["mesh"]["object_id"]
    with pytest.raises(EngineError) as failure:
        engine.execute(
            batch(
                wid,
                revision,
                "mixed",
                [
                    op(
                        "feature",
                        "geometry.cad_fillet",
                        object_id=oid,
                        edges=query([0, 0, 5]),
                        radius=2,
                        unit="mm",
                    )
                ],
            )
        )
    assert failure.value.code == "unsupported_operation"
    with pytest.raises(EngineError) as failure:
        engine.execute(
            batch(
                wid, revision, "missing", [op("feature", "geometry.cad_sew", object_id="unknown")]
            )
        )
    assert failure.value.code == "not_found"
    assert engine.workspace(wid)["main_revision"] == revision


@pytest.mark.usefixtures("occ_worker")
def test_parametric_dressup_selection_and_dimensionless_array_count(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    result = engine.execute(
        batch(
            wid,
            initial,
            "parametric",
            [
                op(
                    "width",
                    "document.set_parameter",
                    name="width",
                    definition={"value": 20, "unit": "mm"},
                ),
                op(
                    "edge_x",
                    "document.set_parameter",
                    name="edge_x",
                    definition={"expression": "width / 2", "unit": "mm"},
                ),
                op(
                    "radius",
                    "document.set_parameter",
                    name="radius",
                    definition={"value": 2, "unit": "mm"},
                ),
                op(
                    "copies",
                    "document.set_parameter",
                    name="copies",
                    definition={"value": 3, "unit": "1"},
                ),
                op(
                    "edge_count",
                    "document.set_parameter",
                    name="edge_count",
                    definition={"value": 1, "unit": "1"},
                ),
                op(
                    "box",
                    "geometry.cad_box",
                    size={"value": [{"parameter": "width"}, 20, 10], "unit": "mm"},
                ),
                op(
                    "fillet",
                    "geometry.cad_fillet",
                    object_id=obj("box"),
                    edges=[
                        {
                            "center": [{"parameter": "edge_x"}, 0, 0],
                            "expected_count": {"parameter": "edge_count"},
                        }
                    ],
                    radius={"parameter": "radius"},
                    unit="mm",
                ),
                op(
                    "array",
                    "geometry.cad_linear_array",
                    object_id=obj("fillet"),
                    step={"value": [40, 0, 0], "unit": "mm"},
                    count={"parameter": "copies"},
                ),
            ],
        )
    )
    inspect_output(
        engine, wid, result, "array", 3 * (4000 - 20 * (4 - math.pi)), [[0, 0, 0], [100, 20, 10]], 3
    )
    original_revision = result["result_revision"]
    source = engine.revision(wid, original_revision)["document"]["objects"][0]
    source_data = engine.artifact(wid, source["native_artifact_id"]).read_bytes()
    changed = engine.execute(
        batch(
            wid,
            original_revision,
            "change",
            [
                op(
                    "width2",
                    "document.set_parameter",
                    name="width",
                    definition={"value": 30, "unit": "mm"},
                ),
                op(
                    "copies2",
                    "document.set_parameter",
                    name="copies",
                    definition={"value": 2, "unit": "1"},
                ),
            ],
        )
    )
    current = Engine(tmp_path).revision(wid, changed["result_revision"])["document"]["objects"][0]
    assert current["id"] == source["id"]
    assert current["measurements"]["volume_mm3"] == pytest.approx(
        2 * (6000 - 30 * (4 - math.pi)), abs=1e-6
    )
    assert current["measurements"]["solid_count"] == 2
    assert engine.artifact(wid, source["native_artifact_id"]).read_bytes() == source_data
    saved = counts(engine)
    # A dependent selection that no longer matches must roll the entire replay back.
    with pytest.raises(EngineError) as failure:
        engine.execute(
            batch(
                wid,
                changed["result_revision"],
                "break-selection",
                [
                    op(
                        "badcount",
                        "document.set_parameter",
                        name="edge_count",
                        definition={"value": 2, "unit": "1"},
                    )
                ],
            )
        )
    assert failure.value.code == "selection_ambiguous"
    assert counts(engine) == saved
    assert engine.workspace(wid)["main_revision"] == changed["result_revision"]
    assert (
        Engine(tmp_path).execute(
            batch(
                wid,
                original_revision,
                "change",
                [
                    op(
                        "width2",
                        "document.set_parameter",
                        name="width",
                        definition={"value": 30, "unit": "mm"},
                    ),
                    op(
                        "copies2",
                        "document.set_parameter",
                        name="copies",
                        definition={"value": 2, "unit": "1"},
                    ),
                ],
            )
        )
        == changed
    )


@pytest.mark.usefixtures("occ_worker")
def test_inspect_native_topology_then_dress_all_edges(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    created = engine.execute(batch(wid, initial, "box", [box_step()]))
    source = created["outputs"]["box"]
    topology = source["measurements"]["topology"]
    assert topology["edges"]["count"] == 12 and topology["faces"]["count"] == 6
    assert not topology["edges"]["truncated"] and not topology["faces"]["truncated"]
    assert any(
        np.allclose(item["center_mm"], [0, 0, 5]) and item["length_mm"] == pytest.approx(10)
        for item in topology["edges"]["items"]
    )
    assert any(
        np.allclose(item["center_mm"], [10, 10, 10]) and item["area_mm2"] == pytest.approx(400)
        for item in topology["faces"]["items"]
    )
    result = engine.execute(
        batch(
            wid,
            created["result_revision"],
            "rounded",
            [
                op(
                    "fillet",
                    "geometry.cad_fillet",
                    object_id=source["object_id"],
                    edges=query(None, 12),
                    radius=2,
                    unit="mm",
                )
            ],
        )
    )
    # Rounded cuboid = inner cuboid + face slabs + quarter cylinders + octant spheres.
    volume = (
        16 * 16 * 6
        + 2 * (16 * 16 + 16 * 6 + 16 * 6) * 2
        + math.pi * (16 + 16 + 6) * 4
        + 4 / 3 * math.pi * 8
    )
    inspect_output(engine, wid, result, "fillet", volume, [[0, 0, 0], [20, 20, 10]])


@pytest.mark.usefixtures("occ_worker")
def test_closed_split_parts_survive_transforms_and_boolean_composition(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    result = engine.execute(
        batch(
            wid,
            initial,
            "composition",
            [
                box_step(),
                op("split", "geometry.cad_split", object_id=obj("box"), plane=plane()),
                op("mirror", "geometry.cad_mirror", object_id=obj("split"), plane=plane(0)),
                op(
                    "rotate",
                    "geometry.cad_rotate",
                    object_id=obj("mirror"),
                    axis=[0, 0, 1],
                    pivot={"value": [0, 0, 0], "unit": "mm"},
                    angle={"value": 90, "unit": "deg"},
                ),
                op(
                    "trim",
                    "geometry.cad_trim",
                    object_id=obj("rotate"),
                    plane={"origin": {"value": [-5, 0, 0], "unit": "mm"}, "normal": [1, 0, 0]},
                    side="negative",
                ),
            ],
        )
    )
    inspect_output(engine, wid, result, "rotate", 4000, [[-20, -20, 0], [0, 0, 10]], 2)
    inspect_output(engine, wid, result, "trim", 3000, [[-20, -20, 0], [-5, 0, 10]], 2)


@pytest.mark.usefixtures("occ_worker")
def test_arc_sweep_supports_downstream_pocket_and_sewing(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    result = engine.execute(
        batch(
            wid,
            initial,
            "sweep-pocket",
            [
                op("sweep", "geometry.cad_sweep", **sweep_arguments()),
                op("tool", "geometry.cad_cylinder", radius=0.5, height=12, unit="mm"),
                op(
                    "pocket",
                    "geometry.cad_boolean",
                    target_id=obj("sweep"),
                    tool_id=obj("tool"),
                    mode="difference",
                ),
                op("sew", "geometry.cad_sew", object_id=obj("pocket")),
            ],
        )
    )
    inspect_output(engine, wid, result, "sew", 40 - 2.5 * math.pi, [[-1, -1, 0], [1, 1, 10]])


@pytest.mark.usefixtures("occ_worker")
def test_spline_sweep_curved_path_and_nonworld_start(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    args = sweep_arguments("spline", [[3, 4, 5], [3, 9, 15], [3, 14, 15]])
    result = engine.execute(
        batch(wid, initial, "curved-spline", [op("body", "geometry.cad_sweep", **args)])
    )
    output = result["outputs"]["body"]
    mesh = trimesh.load(engine.artifact(wid, output["artifact_id"]), force="mesh")
    assert mesh.is_watertight and mesh.volume > 0
    # Native surface integral and independently integrated triangle mesh agree.
    assert mesh.volume == pytest.approx(output["measurements"]["volume_mm3"] * 1e-9, rel=3e-3)
    assert mesh.bounds[0][0] == pytest.approx(0.002, abs=1e-8)
    assert mesh.bounds[1][0] == pytest.approx(0.004, abs=1e-8)
    assert output["measurements"]["bounds_mm"][1][2] > 16


@pytest.mark.usefixtures("occ_worker")
def test_worker_crash_retains_dressed_source_and_can_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    source = engine.execute(batch(wid, initial, "box", [box_step()]))
    revision, output = source["result_revision"], source["outputs"]["box"]
    data = engine.artifact(wid, output["native_artifact_id"]).read_bytes()
    saved, files = counts(engine), set((tmp_path / "artifacts").iterdir())
    worker = tmp_path / "failed-worker"
    worker.write_text(
        f'#!{sys.executable}\nimport json,sys\nfrom pathlib import Path\nr=json.load(sys.stdin)\nPath(r["step_path"]).write_text("partial")\nsys.exit(9)\n'
    )
    worker.chmod(0o755)
    request = batch(
        wid,
        revision,
        "dress",
        [
            op(
                "fillet",
                "geometry.cad_fillet",
                object_id=output["object_id"],
                edges=query([0, 0, 5]),
                radius=2,
                unit="mm",
            )
        ],
    )
    with monkeypatch.context() as patch:
        patch.setenv("UGDE_OCC_PYTHON", str(worker))
        with pytest.raises(EngineError) as failure:
            engine.execute(request)
    assert failure.value.code == "backend_failure"
    assert counts(engine) == saved and set((tmp_path / "artifacts").iterdir()) == files
    assert engine.workspace(wid)["main_revision"] == revision
    result = engine.execute(request)
    inspect_output(
        engine, wid, result, "fillet", 4000 - 10 * (4 - math.pi), [[0, 0, 0], [20, 20, 10]]
    )
    assert engine.artifact(wid, output["native_artifact_id"]).read_bytes() == data
    assert Engine(tmp_path).execute(request) == result


@pytest.mark.usefixtures("occ_worker")
def test_advanced_cad_mcp_discovery_execution_and_delivery(tmp_path: Path) -> None:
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
                    "clientInfo": {"name": "advanced-cad", "version": "1"},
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
            payload = response.json()["result"]
            assert not payload.get("isError", False)
            return payload["structuredContent"]

        capabilities = call("engine_get_capabilities", {})
        assert len(ADVANCED_CAD_MODELS) == 13
        for name in ADVANCED_CAD_MODELS:
            capability = capabilities[name]
            assert capability["status"] == "verified" and capability["backend"] == "opencascade"
            assert capability["input_schema"]["additionalProperties"] is False
        created = call("engine_initialize_workspace", {"idempotency_key": "start"})
        wid, initial = created["workspace_id"], created["result_revision"]
        steps = [
            box_step(),
            op(
                "shell",
                "geometry.cad_shell",
                object_id=obj("box"),
                faces=query([10, 10, 10]),
                thickness=-2,
                unit="mm",
            ),
            op(
                "array",
                "geometry.cad_linear_array",
                object_id=obj("shell"),
                count=3,
                step={"value": [25, 0, 0], "unit": "mm"},
            ),
        ]
        from jsonschema import validate

        for step in steps:
            validate(step["arguments"], capabilities[step["name"]]["input_schema"])
        request = batch(wid, initial, "mcp", steps).model_dump(mode="json")
        result = call("engine_execute", {"request": request})
        assert result["status"] == "succeeded", result
        output = result["outputs"]["array"]
        measured = call(
            "engine_measure_geometry",
            {
                "workspace_id": wid,
                "revision_id": result["result_revision"],
                "object_id": output["object_id"],
            },
        )["measurements"]
        assert measured["solid_count"] == 3 and measured["volume_mm3"] == pytest.approx(3 * 1952)
        assert measured["topology"]["faces"]["count"] == 33
        native = client.get(f"/api/workspaces/{wid}/artifacts/{output['native_artifact_id']}")
        assert native.status_code == 200 and native.headers["content-type"] == "model/step"
        assert native.content.startswith(b"ISO-10303-21;")
        assert (
            client.get(f"/api/workspaces/{wid}/artifacts/{output['artifact_id']}").status_code
            == 200
        )
        assert call("engine_execute", {"request": request}) == result
        bad = batch(
            wid,
            result["result_revision"],
            "bad",
            [op("sew", "geometry.cad_sew", object_id=output["object_id"])],
        ).model_dump(mode="json")
        assert call("engine_execute", {"request": bad})["error"]["code"] == "invalid_input"


@pytest.mark.usefixtures("occ_worker")
def test_reusable_patterned_pocket_recipe_and_parameter_rebuild(tmp_path: Path) -> None:
    import json

    path = Path(__file__).resolve().parents[1] / "docs/recipes/patterned-pockets.json"
    operations = json.loads(path.read_text())["operations"]
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    result = engine.execute(batch(wid, initial, "recipe", operations))
    inspect_output(
        engine, wid, result, "pockets", 64000 - 250 * math.pi - 40, [[-40, -40, 0], [40, 40, 10]]
    )
    assert len(engine.revision(wid, result["result_revision"])["document"]["objects"]) == 1
    changed = engine.execute(
        batch(
            wid,
            result["result_revision"],
            "resize",
            [
                op(
                    "larger_pocket",
                    "document.set_parameter",
                    name="pocket_radius",
                    definition={"value": 3, "unit": "mm"},
                )
            ],
        )
    )
    current = engine.revision(wid, changed["result_revision"])["document"]["objects"][0]
    assert current["measurements"]["volume_mm3"] == pytest.approx(
        64000 - 360 * math.pi - 40, abs=1e-6
    )
    assert current["measurements"]["solid_count"] == 1


@pytest.mark.usefixtures("occ_worker")
def test_array_solid_budget_and_dimensionless_unit_rejection(tmp_path: Path) -> None:
    engine = Engine(tmp_path)
    wid, initial = workspace(engine)
    result = engine.execute(
        batch(
            wid,
            initial,
            "many",
            [
                box_step(),
                op(
                    "array",
                    "geometry.cad_linear_array",
                    object_id=obj("box"),
                    count=32,
                    step={"value": [25, 0, 0], "unit": "mm"},
                ),
            ],
        )
    )
    revision, oid = result["result_revision"], result["outputs"]["array"]["object_id"]
    assert result["outputs"]["array"]["measurements"]["solid_count"] == 32
    assert result["outputs"]["array"]["measurements"]["topology"]["faces"]["truncated"]
    saved = counts(engine)
    with pytest.raises(EngineError) as failure:
        engine.execute(
            batch(
                wid,
                revision,
                "too-many",
                [
                    op(
                        "many",
                        "geometry.cad_linear_array",
                        object_id=oid,
                        count=5,
                        step={"value": [0, 25, 0], "unit": "mm"},
                    )
                ],
            )
        )
    assert failure.value.code == "invalid_input" and "128" in str(failure.value)
    with pytest.raises(EngineError) as failure:
        engine.execute(
            batch(
                wid,
                revision,
                "wrong-unit",
                [
                    op(
                        "badunit",
                        "document.set_parameter",
                        name="copies_mm",
                        definition={"value": 2, "unit": "mm"},
                    ),
                    op(
                        "copies",
                        "geometry.cad_linear_array",
                        object_id=oid,
                        count={"parameter": "copies_mm"},
                        step={"value": [0, 25, 0], "unit": "mm"},
                    ),
                ],
            )
        )
    assert failure.value.code == "invalid_input" and "unit 1" in str(failure.value)
    assert counts(engine) == saved
    assert engine.workspace(wid)["main_revision"] == revision
