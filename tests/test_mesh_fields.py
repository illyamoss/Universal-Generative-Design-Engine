"""Real-library qualification for Manifold mesh and OpenVDB field operations."""

import os
from pathlib import Path

import pytest
import trimesh

from design_engine.adapters.parameter_expressions import evaluate
from design_engine.application import Engine, EngineError
from design_engine.contracts import ExecuteRequest
from design_engine.parameter_bindings import resolve


@pytest.fixture
def qualified_openvdb() -> None:
    repository = Path(__file__).resolve().parents[1]
    python = Path(
        os.environ.get(
            "UGDE_OPENVDB_PYTHON",
            str(repository / ".data/native-workers/openvdb/bin/python"),
        )
    )
    if not python.is_file():
        if os.environ.get("UGDE_REQUIRE_OPENVDB") == "1":
            pytest.fail("Required OpenVDB worker is missing")
        pytest.skip("OpenVDB worker is not installed; see worker-envs/openvdb/conda-osx-arm64.lock")


def execute(engine: Engine, workspace_id: str, revision: str, key: str, operation: dict) -> dict:
    request = ExecuteRequest.model_validate(
        {
            "workspace_id": workspace_id,
            "source_revision": revision,
            "target_pointer": "main",
            "expected_revision": revision,
            "idempotency_key": key,
            "operations": [operation],
        }
    )
    return engine.execute(request)


def start(tmp_path: Path) -> tuple[Engine, str, str]:
    engine = Engine(tmp_path)
    workspace = engine.create_workspace("start")
    return engine, workspace["workspace_id"], workspace["result_revision"]


@pytest.mark.parametrize(
    ("mode", "expected_volume", "expected_bounds"),
    [
        ("union", 1000, [[0, 0, 0], [20, 10, 5]]),
        ("difference", 500, [[10, 0, 0], [20, 10, 5]]),
        ("intersection", 500, [[0, 0, 0], [10, 10, 5]]),
    ],
)
def test_manifold_boolean_truth_table_and_authoritative_meshes(
    tmp_path: Path,
    mode: str,
    expected_volume: float,
    expected_bounds: list[list[int]],
) -> None:
    engine, workspace, revision = start(tmp_path)
    target = execute(
        engine,
        workspace,
        revision,
        "target",
        {
            "id": "target",
            "name": "geometry.box",
            "version": 1,
            "arguments": {"size": {"value": [20, 10, 5], "unit": "mm"}},
        },
    )
    tool = execute(
        engine,
        workspace,
        target["result_revision"],
        "tool",
        {
            "id": "tool",
            "name": "geometry.box",
            "version": 1,
            "arguments": {"size": {"value": [10, 10, 5], "unit": "mm"}},
        },
    )
    objects = engine.revision(workspace, tool["result_revision"])["document"]["objects"]
    assert all(item["mesh_artifact_id"] for item in objects)
    result = execute(
        engine,
        workspace,
        tool["result_revision"],
        mode,
        {
            "id": "difference",
            "name": "geometry.mesh_boolean",
            "version": 1,
            "arguments": {
                "target_id": target["outputs"]["target"]["object_id"],
                "tool_id": tool["outputs"]["tool"]["object_id"],
                "mode": mode,
            },
        },
    )
    output = result["outputs"]["difference"]
    assert output["measurements"]["volume_mm3"] == pytest.approx(expected_volume)
    assert output["measurements"]["bounds_mm"] == expected_bounds
    native = engine.artifact(workspace, output["mesh_artifact_id"])
    solid = trimesh.load(native, force="mesh", process=False)
    assert solid.is_watertight
    assert solid.volume == pytest.approx(expected_volume)
    assert len(engine.revision(workspace, tool["result_revision"])["document"]["objects"]) == 2
    assert len(engine.revision(workspace, result["result_revision"])["document"]["objects"]) == 1


def field_sphere(
    engine: Engine,
    workspace: str,
    revision: str,
    key: str,
    operation_id: str,
    center: list[float],
    half_width_voxels: int = 3,
) -> dict:
    return execute(
        engine,
        workspace,
        revision,
        key,
        {
            "id": operation_id,
            "name": "geometry.field_sphere",
            "version": 1,
            "arguments": {
                "radius": 10,
                "center": center,
                "voxel_size": 1,
                "half_width_voxels": half_width_voxels,
                "unit": "mm",
            },
        },
    )


def test_openvdb_field_boolean_smooth_blend_and_conversion(
    tmp_path: Path, qualified_openvdb: None
) -> None:
    engine, workspace, revision = start(tmp_path)
    left = field_sphere(engine, workspace, revision, "left", "left", [0, 0, 0], 16)
    right = field_sphere(
        engine, workspace, left["result_revision"], "right", "right", [15, 0, 0], 16
    )
    field_path = engine.artifact(workspace, left["outputs"]["left"]["field_artifact_id"])
    assert field_path.read_bytes()[:3] == b" BD"
    meshed = execute(
        engine,
        workspace,
        right["result_revision"],
        "mesh-left",
        {
            "id": "mesh-left",
            "name": "geometry.field_to_mesh",
            "version": 1,
            "arguments": {"object_id": left["outputs"]["left"]["object_id"]},
        },
    )
    blended = execute(
        engine,
        workspace,
        meshed["result_revision"],
        "blend",
        {
            "id": "blend",
            "name": "geometry.field_boolean",
            "version": 1,
            "arguments": {
                "target_id": left["outputs"]["left"]["object_id"],
                "tool_id": right["outputs"]["right"]["object_id"],
                "mode": "smooth_union",
                "sharpness_per_mm": 0.25,
                "unit": "mm",
            },
        },
    )
    bounds = blended["outputs"]["blend"]["measurements"]["bounds_mm"]
    assert bounds[0] == pytest.approx([-10, -10.7, -10.7], abs=0.2)
    assert bounds[1] == pytest.approx([25, 10.7, 10.7], abs=0.2)
    mesh_output = meshed["outputs"]["mesh-left"]
    solid = trimesh.load(engine.artifact(workspace, mesh_output["mesh_artifact_id"]), force="mesh")
    assert solid.is_watertight
    assert solid.volume == pytest.approx(4 * 3.141592653589793 * 10**3 / 3, rel=0.12)
    assert mesh_output["measurements"]["backend"] == "manifold3d"


def test_mesh_to_field_and_lattice_family_fixtures(tmp_path: Path, qualified_openvdb: None) -> None:
    engine, workspace, revision = start(tmp_path)
    box = execute(
        engine,
        workspace,
        revision,
        "box",
        {
            "id": "box",
            "name": "geometry.box",
            "version": 1,
            "arguments": {"size": {"value": [12, 10, 8], "unit": "mm"}},
        },
    )
    field = execute(
        engine,
        workspace,
        box["result_revision"],
        "field",
        {
            "id": "field",
            "name": "geometry.field_from_mesh",
            "version": 1,
            "arguments": {
                "object_id": box["outputs"]["box"]["object_id"],
                "voxel_size": 1,
                "half_width_voxels": 3,
                "unit": "mm",
            },
        },
    )
    box_field = engine.revision(workspace, field["result_revision"])["document"]["objects"][1]
    assert box_field["representation"] == "openvdb_level_set"
    assert box_field["measurements"]["voxel_size_mm"] == [1, 1, 1]
    current_revision = field["result_revision"]
    for family in ("gyroid", "schwarz_p", "schwarz_d"):
        lattice = execute(
            engine,
            workspace,
            current_revision,
            f"lattice-{family}",
            {
                "id": f"{family}-lattice",
                "name": "geometry.field_lattice",
                "version": 1,
                "arguments": {
                    "family": family,
                    "size": [24, 24, 24],
                    "cell_size": 12,
                    "voxel_size": 1,
                    "surface_threshold": 0.3,
                    "density_gradient": [0.1, 0, 0],
                    "orientation_deg": [10, 20, 30],
                    "unit": "mm",
                },
            },
        )
        values = lattice["outputs"][f"{family}-lattice"]["measurements"]
        assert values["backend_version"] == "13.1.0"
        assert values["bounds_mm"][0] == pytest.approx([0, 0, 0], abs=0.05)
        assert values["bounds_mm"][1] == pytest.approx([24, 24, 24], abs=0.05)
        converted = execute(
            engine,
            workspace,
            lattice["result_revision"],
            f"mesh-{family}",
            {
                "id": f"mesh-{family}",
                "name": "geometry.field_to_mesh",
                "version": 1,
                "arguments": {"object_id": lattice["outputs"][f"{family}-lattice"]["object_id"]},
            },
        )
        extracted = trimesh.load(
            engine.artifact(workspace, converted["outputs"][f"mesh-{family}"]["mesh_artifact_id"]),
            force="mesh",
            process=False,
        )
        assert extracted.is_watertight
        current_revision = converted["result_revision"]


def test_field_grid_resolution_and_boolean_frame_failures_do_not_publish(
    tmp_path: Path, qualified_openvdb: None
) -> None:
    engine, workspace, revision = start(tmp_path)
    with pytest.raises(EngineError) as oversized:
        execute(
            engine,
            workspace,
            revision,
            "oversized",
            {
                "id": "huge",
                "name": "geometry.field_sphere",
                "version": 1,
                "arguments": {
                    "radius": 5000,
                    "voxel_size": 0.1,
                    "unit": "mm",
                },
            },
        )
    assert oversized.value.code == "invalid_input"
    assert engine.workspace(workspace)["main_revision"] == revision

    left = execute(
        engine,
        workspace,
        revision,
        "left",
        {
            "id": "left",
            "name": "geometry.field_sphere",
            "version": 1,
            "arguments": {
                "radius": 5,
                "voxel_size": 1,
                "unit": "mm",
            },
        },
    )
    right = execute(
        engine,
        workspace,
        left["result_revision"],
        "right",
        {
            "id": "right",
            "name": "geometry.field_sphere",
            "version": 1,
            "arguments": {
                "radius": 5,
                "voxel_size": 2,
                "unit": "mm",
            },
        },
    )
    with pytest.raises(EngineError) as mismatch:
        execute(
            engine,
            workspace,
            right["result_revision"],
            "mismatch",
            {
                "id": "mismatch",
                "name": "geometry.field_boolean",
                "version": 1,
                "arguments": {
                    "target_id": left["outputs"]["left"]["object_id"],
                    "tool_id": right["outputs"]["right"]["object_id"],
                    "mode": "union",
                    "unit": "mm",
                },
            },
        )
    assert mismatch.value.code == "representation_mismatch"
    assert engine.workspace(workspace)["main_revision"] == right["result_revision"]


def test_inverse_length_parameter_units_are_explicit() -> None:
    result = evaluate({"softness": {"value": 0.25, "unit": "1/mm"}})
    assert result["softness"] == {"value": 0.25, "unit": "1/mm"}
    parameters = {
        "softness": {"value": 0.25, "unit": "1/mm"},
        "rotation": {"value": 90, "unit": "deg"},
        "threshold": {"value": 0.3, "unit": "1"},
    }
    resolved, dependencies = resolve(
        {
            "sharpness_per_mm": {"parameter": "softness"},
            "orientation_deg": [{"parameter": "rotation"}, 0, 0],
            "surface_threshold": {"parameter": "threshold"},
        },
        parameters,
    )
    assert resolved == {
        "sharpness_per_mm": 0.25,
        "orientation_deg": [90, 0, 0],
        "surface_threshold": 0.3,
    }
    assert dependencies == {"softness", "rotation", "threshold"}
