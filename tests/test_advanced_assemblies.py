"""Real Chrono/OpenCASCADE qualification for closed-loop assembly motion."""

import json
import math
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mcp.types import LATEST_PROTOCOL_VERSION
from test_mesh_fields import execute, start

from design_engine.adapters import assembly as assembly_adapter
from design_engine.api.server import build_app
from design_engine.application import Engine, EngineError
from design_engine.assembly_contracts import DefineAssemblyArguments
from design_engine.inspection_contracts import InspectRequest


@pytest.mark.usefixtures("native_motion_workers")
def test_grashof_four_bar_completes_positive_full_turn_with_wide_limits():
    """Reproduce the failed 80/25/70/60 mechanism, not a tiny-angle surrogate."""
    ground, crank, coupler, rocker = ids = ["ground", "crank", "coupler", "rocker"]
    # Intersect circles centered at B=(25,0) and D=(80,0).
    local_x = (70**2 - 60**2 + 55**2) / (2 * 55)
    x, y = 25 + local_x, math.sqrt(70**2 - local_x**2)
    coupler_angle = math.degrees(math.atan2(y, x - 25))
    rocker_angle = math.degrees(math.atan2(y, x - 80))
    definition = DefineAssemblyArguments.model_validate(
        {
            "root_id": ground,
            "unit": "mm",
            "parts": [
                {
                    "object_id": ground,
                    "frames": [
                        {"name": "A", "origin": [0, 0, 0]},
                        {"name": "D", "origin": [80, 0, 0]},
                    ],
                },
                {
                    "object_id": crank,
                    "frames": [
                        {"name": "A", "origin": [0, 0, 0]},
                        {"name": "B", "origin": [25, 0, 0]},
                    ],
                },
                {
                    "object_id": coupler,
                    "frames": [
                        {"name": "B", "origin": [0, 0, 0]},
                        {"name": "C", "origin": [70, 0, 0]},
                    ],
                },
                {
                    "object_id": rocker,
                    "frames": [
                        {"name": "D", "origin": [0, 0, 0]},
                        {"name": "C", "origin": [60, 0, 0]},
                    ],
                },
            ],
            "joints": [
                {
                    "id": "input",
                    "parent_id": ground,
                    "child_id": crank,
                    "parent_frame": "A",
                    "child_frame": "A",
                    "kind": "revolute",
                    "position": 0,
                    "lower": -360,
                    "upper": 360,
                    "unit": "deg",
                },
                {
                    "id": "coupler",
                    "parent_id": crank,
                    "child_id": coupler,
                    "parent_frame": "B",
                    "child_frame": "B",
                    "kind": "revolute",
                    "position": coupler_angle,
                    "lower": -360,
                    "upper": 360,
                    "unit": "deg",
                },
                {
                    "id": "rocker",
                    "parent_id": ground,
                    "child_id": rocker,
                    "parent_frame": "D",
                    "child_frame": "D",
                    "kind": "revolute",
                    "position": rocker_angle,
                    "lower": -360,
                    "upper": 360,
                    "unit": "deg",
                },
            ],
            "closure_joints": [
                {
                    "id": "loop",
                    "parent_id": coupler,
                    "child_id": rocker,
                    "parent_frame": "C",
                    "child_frame": "C",
                    "kind": "revolute",
                }
            ],
        }
    ).model_dump(mode="json")
    result = assembly_adapter.simulate(
        {
            "definition": definition,
            "placement": assembly_adapter.poses(definition),
            "parts": [
                {
                    "object_id": i,
                    "mass_kg": 0.02,
                    "center_of_mass_local_m": [0, 0, 0],
                    "inertia_local_kg_m2": [[1e-5, 0, 0], [0, 1e-5, 0], [0, 0, 1e-5]],
                }
                for i in ids
            ],
            "gravity_m_s2": [0, 0, -9.80665],
            "duration_s": 2 * math.pi,
            "time_step_s": 2 * math.pi / 7200,
            "sample_interval_s": 2 * math.pi / 72,
            "drives": [{"joint_id": "input", "speed": 1, "unit": "rad/s"}],
        }
    )
    assert result["constraint_status"] == "pass"
    assert len(result["samples"]) == 73
    for sample in result["samples"]:
        poses = sample["poses_mm"]
        crank_pose = poses[crank]
        assert crank_pose[0][3] == pytest.approx(0, abs=1e-5)
        assert crank_pose[1][3] == pytest.approx(0, abs=1e-5)
        assert crank_pose[0][0] == pytest.approx(math.cos(sample["time_s"]), abs=2e-4)
        assert crank_pose[1][0] == pytest.approx(math.sin(sample["time_s"]), abs=2e-4)
        c1 = [poses[coupler][r][3] + 70 * poses[coupler][r][0] for r in range(3)]
        c2 = [poses[rocker][r][3] + 60 * poses[rocker][r][0] for r in range(3)]
        assert math.dist(c1, c2) < 0.01


@pytest.fixture
def native_motion_workers(monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    repository = Path(__file__).resolve().parents[1]
    occ_python = Path(
        os.environ.get(
            "UGDE_OCC_PYTHON", str(repository / ".data/native-workers/opencascade/bin/python")
        )
    )
    chrono_python = Path(
        os.environ.get(
            "UGDE_CHRONO_PYTHON", str(repository / ".data/native-workers/chrono/bin/python")
        )
    )
    missing = [path for path in (occ_python, chrono_python) if not path.is_file()]
    if missing:
        if os.environ.get("UGDE_REQUIRE_CHRONO") == "1":
            pytest.fail(f"Required assembly motion workers are missing: {missing}")
        pytest.skip("OpenCASCADE and PyChrono workers are required for assembly motion")
    monkeypatch.setenv("UGDE_OCC_PYTHON", str(occ_python))
    monkeypatch.setenv("UGDE_CHRONO_PYTHON", str(chrono_python))
    return occ_python, chrono_python


@pytest.mark.usefixtures("native_motion_workers")
def test_finite_revolute_stop_preserves_a_nonzero_starting_coordinate():
    definition = DefineAssemblyArguments.model_validate(
        {
            "root_id": "ground",
            "unit": "mm",
            "parts": [
                {"object_id": identity, "frames": [{"name": "pivot", "origin": [0, 0, 0]}]}
                for identity in ("ground", "rod")
            ],
            "joints": [
                {
                    "id": "hinge",
                    "parent_id": "ground",
                    "child_id": "rod",
                    "parent_frame": "pivot",
                    "child_frame": "pivot",
                    "kind": "revolute",
                    "position": 20,
                    "lower": 10,
                    "upper": 25,
                    "unit": "deg",
                }
            ],
        }
    ).model_dump(mode="json")
    parts = [
        {
            "object_id": "ground",
            "mass_kg": 1,
            "center_of_mass_local_m": [0, 0, 0],
            "inertia_local_kg_m2": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        },
        {
            "object_id": "rod",
            "mass_kg": 0.02,
            "center_of_mass_local_m": [0.025, 0, 0],
            "inertia_local_kg_m2": [
                [0.02 * (0.004**2 + 0.004**2) / 12, 0, 0],
                [0, 0.02 * (0.05**2 + 0.004**2) / 12, 0],
                [0, 0, 0.02 * (0.05**2 + 0.004**2) / 12],
            ],
        },
    ]
    result = assembly_adapter.simulate(
        {
            "definition": definition,
            "placement": assembly_adapter.poses(definition),
            "parts": parts,
            "gravity_m_s2": [0, -9.80665, 0],
            "duration_s": 0.2,
            "time_step_s": 0.0005,
            "sample_interval_s": 0.01,
            "drives": [],
        }
    )
    assert result["linear_solver"] == "BARZILAIBORWEIN"
    assert result["constraint_status"] == "pass"
    angles = [
        math.degrees(math.atan2(s["poses_mm"]["rod"][1][0], s["poses_mm"]["rod"][0][0]))
        for s in result["samples"]
    ]
    assert angles[0] == pytest.approx(20, abs=1e-6)
    assert min(angles) >= 9.95
    assert max(angles) <= 25.05
    assert angles[-1] == pytest.approx(10, abs=0.05)


def create_box(
    engine: Engine,
    workspace: str,
    revision: str,
    key: str,
    size: list[float],
) -> tuple[str, str]:
    result = execute(
        engine,
        workspace,
        revision,
        key,
        {
            "id": key,
            "name": "geometry.cad_box",
            "version": 1,
            "arguments": {"size": {"value": size, "unit": "mm"}},
        },
    )
    return result["outputs"][key]["object_id"], result["result_revision"]


def four_bar_definition(identities: list[str]) -> dict:
    ground, crank, coupler, rocker = identities
    coupler_length = math.sqrt(172)
    coupler_angle = math.degrees(math.atan2(math.sqrt(3), 13))
    return {
        "root_id": ground,
        "unit": "mm",
        "parts": [
            {
                "object_id": ground,
                "frames": [
                    {"name": "A", "origin": [0, 0, 0]},
                    {"name": "D", "origin": [24, 0, 0]},
                ],
            },
            {
                "object_id": crank,
                "frames": [
                    {"name": "A", "origin": [0, 0, 0], "angle_deg": -60},
                    {"name": "B", "origin": [10, 0, 0], "angle_deg": -60},
                ],
            },
            {
                "object_id": coupler,
                "frames": [
                    {"name": "B", "origin": [0, 0, 0], "angle_deg": -coupler_angle},
                    {"name": "C", "origin": [coupler_length, 0, 0], "angle_deg": -coupler_angle},
                ],
            },
            {
                "object_id": rocker,
                "frames": [
                    {"name": "C", "origin": [0, 0, 0], "angle_deg": 60},
                    {"name": "D", "origin": [12, 0, 0], "angle_deg": 60},
                ],
            },
        ],
        "joints": [
            {
                "id": "crank-pin",
                "parent_id": ground,
                "child_id": crank,
                "parent_frame": "A",
                "child_frame": "A",
                "kind": "revolute",
                "unit": "deg",
                "position": 0,
                "lower": -170,
                "upper": 170,
            },
            {
                "id": "crank-coupler",
                "parent_id": crank,
                "child_id": coupler,
                "parent_frame": "B",
                "child_frame": "B",
                "kind": "revolute",
                "unit": "deg",
                "position": 0,
                "lower": -170,
                "upper": 170,
            },
            {
                "id": "coupler-rocker",
                "parent_id": coupler,
                "child_id": rocker,
                "parent_frame": "C",
                "child_frame": "C",
                "kind": "revolute",
                "unit": "deg",
                "position": 0,
                "lower": -170,
                "upper": 170,
            },
        ],
        "closure_joints": [
            {
                "id": "rocker-pin",
                "parent_id": rocker,
                "child_id": ground,
                "parent_frame": "D",
                "child_frame": "D",
                "kind": "revolute",
            }
        ],
    }


@pytest.mark.usefixtures("native_motion_workers")
def test_closed_loop_four_bar_dynamics_and_revision_pinned_motion_evidence(
    tmp_path: Path,
) -> None:
    engine, workspace, revision = start(tmp_path)
    identities = []
    for index, size in enumerate(([24, 1, 1], [10, 1, 1], [math.sqrt(172), 1, 1], [12, 1, 1])):
        identity, revision = create_box(engine, workspace, revision, f"part-{index}", list(size))
        identities.append(identity)

    definition = four_bar_definition(identities)
    assembled = execute(
        engine,
        workspace,
        revision,
        "define-four-bar",
        {
            "id": "four-bar",
            "name": "assembly.define",
            "version": 1,
            "arguments": definition,
        },
    )
    assert assembled["status"] == "succeeded"
    pinned_revision = assembled["result_revision"]
    before = engine.revision(workspace, pinned_revision)

    request = InspectRequest.model_validate(
        {
            "workspace_id": workspace,
            "source_revision": pinned_revision,
            "idempotency_key": "four-bar-motion",
            "operation": {
                "id": "motion",
                "name": "inspection.assembly_motion",
                "arguments": {
                    "duration_s": 0.1,
                    "time_step_s": 0.001,
                    "sample_interval_s": 0.02,
                    "gravity_m_s2": [0, 0, 0],
                    "density_kg_m3": dict.fromkeys(identities, 2700),
                    "drives": [{"joint_id": "crank-pin", "speed": 0.01, "unit": "rad/s"}],
                    "unit": "mm",
                },
            },
        }
    )
    result = engine.inspect(request)
    assert result["status"] == "succeeded"
    evidence = result["outputs"]["motion"]
    measurements = evidence["measurements"]
    assert measurements["dynamics_backend"] == "projectchrono"
    assert measurements["dynamics_version"] == "10.0.0"
    assert measurements["constraint_status"] == "pass"
    assert measurements["maximum_constraint_translation_residual_m"] <= 1e-5
    assert measurements["collision_status"] == "fail"
    assert measurements["solver_steps"] == 100
    assert measurements["sample_count"] == 6
    assert measurements["checked_pair_samples"] == 36
    assert (
        measurements["collision_coverage"] == "exact B-Rep clearance at every reported time sample"
    )
    assert measurements["continuous_motion_evaluated"] is False
    artifact_id = evidence["artifact_id"]
    assert engine.artifact_media_type(workspace, artifact_id) == "application/json"
    trajectory = json.loads(engine.artifact(workspace, artifact_id).read_text(encoding="utf-8"))
    studies = engine.simulation_results(workspace, pinned_revision)["studies"]
    assert studies[0]["kind"] == "motion"
    viewed = engine.simulation_frame(workspace, pinned_revision, result["execution_id"], "motion")
    assert viewed == trajectory
    assert trajectory["source_revision"] == pinned_revision
    assert trajectory["simulation"]["constraint_status"] == "pass"
    samples = trajectory["simulation"]["samples"]
    assert [sample["time_s"] for sample in samples] == pytest.approx(
        [0, 0.02, 0.04, 0.06, 0.08, 0.1]
    )
    assert trajectory["collision_check"]["checked_times_s"] == pytest.approx(
        [0, 0.02, 0.04, 0.06, 0.08, 0.1]
    )
    assert any(
        pair["status"] == "fail" and pair["maximum_intersection_volume_mm3"] > 0
        for pair in trajectory["collision_check"]["pairs"]
    )
    initial = samples[0]["poses_mm"][identities[1]]
    final = samples[-1]["poses_mm"][identities[1]]
    assert final[0][0] != pytest.approx(initial[0][0], abs=1e-9)
    assert engine.revision(workspace, pinned_revision) == before
    with TestClient(build_app(engine.root), base_url="http://127.0.0.1:8000") as client:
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
                    "clientInfo": {"name": "assembly-motion-test", "version": "1"},
                },
            },
        )
        assert initialized.status_code == 200
        headers["Mcp-Session-Id"] = initialized.headers["mcp-session-id"]
        headers["Mcp-Protocol-Version"] = initialized.json()["result"]["protocolVersion"]
        client.post(
            "/mcp/", headers=headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"}
        )
        response = client.post(
            "/mcp/",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "engine_simulate_assembly_motion",
                    "arguments": {"request": request.model_dump(mode="json")},
                },
            },
        )
        assert response.status_code == 200
        payload = response.json()["result"]
        assert not payload.get("isError", False)
        assert payload["structuredContent"] == result


@pytest.mark.usefixtures("native_motion_workers")
def test_closed_loop_definition_rejects_noncoincident_initial_closure(tmp_path: Path) -> None:
    engine, workspace, revision = start(tmp_path)
    identities = []
    for index in range(4):
        identity, revision = create_box(engine, workspace, revision, f"part-{index}", [2, 1, 1])
        identities.append(identity)
    definition = four_bar_definition(identities)
    definition["parts"][0]["frames"][1]["origin"] = [20.5, 0, 0]
    with pytest.raises(EngineError, match="attachment frames must coincide"):
        execute(
            engine,
            workspace,
            revision,
            "bad-loop",
            {"id": "four-bar", "name": "assembly.define", "version": 1, "arguments": definition},
        )
    assert engine.revision(workspace, revision)["document"].get("assembly") is None
