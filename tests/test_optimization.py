"""OpenMDAO design exploration and independently checked candidate evidence."""

import hashlib
import json
import math
import shutil
import zipfile
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_analysis import internal_fluid, qualified_analysis  # noqa: F401
from test_cad_import import native_python  # noqa: F401
from test_mesh_fields import start

from design_engine.adapters import analysis as analysis_adapter
from design_engine.adapters.job_store import JobStore
from design_engine.adapters.optimization import _run_problem
from design_engine.analysis_contracts import AnalysisRequest, FluidArguments
from design_engine.contracts import ExecuteRequest
from design_engine.optimization_contracts import (
    SU2_ADJOINT_COEFFICIENTS,
    AdjointArguments,
    ContinuousVariable,
    FFDBox,
    FFDVariable,
    MinimizeArguments,
    OptimizationObjective,
    ResponseConstraint,
    SweepArguments,
)


def base_arguments() -> dict:
    return {
        "object_id": "bar",
        "analysis": {"name": "analysis.structural", "arguments": {}},
        "objective": {"quantity": "tip_x", "direction": "minimize"},
        "constraints": [],
        "max_evaluations": 8,
    }


def test_openmdao_explicit_sweep_evaluates_only_requested_candidates() -> None:
    arguments = SweepArguments.model_validate(
        {
            **base_arguments(),
            "variables": [{"name": "width", "unit": "mm", "values": [1, 2, 4]}],
            "max_evaluations": 3,
        }
    )

    def evaluate(values: dict[str, float]) -> dict:
        return {
            "parameters": {"width": values["width"]},
            "status": "succeeded",
            "adequacy": "pass",
            "quantities": {"tip_x": {"value": (values["width"] - 2) ** 2}},
        }

    candidates, driver = _run_problem(arguments, arguments.variables, evaluate, mode="sweep")
    assert [item["parameters"]["width"] for item in candidates] == [1, 2, 4]
    assert [item["quantities"]["tip_x"]["value"] for item in candidates] == [1, 0, 4]
    assert driver["name"] == "OpenMDAO DOEDriver/ListGenerator"
    assert driver["evaluations"] == 3
    assert driver["status"] == "completed"


def test_openmdao_cobyla_finds_independent_analytic_minimum_with_budget() -> None:
    arguments = MinimizeArguments.model_validate(
        {
            **base_arguments(),
            "variables": [{"name": "width", "unit": "mm", "lower": -5, "upper": 5, "initial": 4}],
            "max_evaluations": 24,
        }
    )

    def evaluate(values: dict[str, float]) -> dict:
        return {
            "parameters": {"width": values["width"]},
            "status": "succeeded",
            "adequacy": "pass",
            "quantities": {"tip_x": {"value": (values["width"] - 1.25) ** 2}},
        }

    candidates, driver = _run_problem(arguments, arguments.variables, evaluate, mode="minimize")
    best = min(candidates, key=lambda item: item["quantities"]["tip_x"]["value"])
    assert best["parameters"]["width"] == pytest.approx(1.25, abs=0.1)
    assert driver["evaluations"] <= arguments.max_evaluations

    assert driver["name"] == "OpenMDAO ScipyOptimizeDriver/COBYLA"
    assert driver["status"] == "completed"


def test_openmdao_slsqp_uses_exact_adjoint_partials() -> None:
    arguments = AdjointArguments.model_validate(
        {
            "object_id": "duct",
            "analysis": {"name": "analysis.fluid_internal", "arguments": {}},
            "objective": {"quantity": "DRAG", "direction": "minimize"},
            "ffd_box": {
                "corners_m": [
                    [0, 0, 0],
                    [1, 0, 0],
                    [1, 1, 0],
                    [0, 1, 0],
                    [0, 0, 1],
                    [1, 0, 1],
                    [1, 1, 1],
                    [0, 1, 1],
                ],
                "degree": [2, 2, 2],
            },
            "variables": [
                {
                    "name": "bend",
                    "control_point": [1, 0, 1],
                    "direction": [0, 1, 0],
                    "lower_m": -1,
                    "upper_m": 1,
                    "initial_m": 0.8,
                }
            ],
            "max_evaluations": 8,
        }
    )

    def evaluate(values: dict[str, float]) -> dict:
        position = values["bend"]
        return {
            "parameters": {"bend": position},
            "status": "succeeded",
            "adequacy": "pass",
            "quantities": {"DRAG": {"value": (position - 0.2) ** 2}},
            "gradients": {"DRAG": {"bend": 2 * (position - 0.2)}},
        }

    candidates, driver = _run_problem(
        arguments, list(arguments.variables), evaluate, mode="adjoint"
    )
    selected = min(candidates, key=lambda item: item["quantities"]["DRAG"]["value"])
    assert selected["parameters"]["bend"] == pytest.approx(0.2, abs=1e-7)
    assert (
        driver["name"] == "OpenMDAO ScipyOptimizeDriver/SLSQP with SU2 discrete adjoint gradients"
    )
    assert driver["evaluations"] <= arguments.max_evaluations

    def missing_gradient(values: dict[str, float]) -> dict:
        return {
            "status": "succeeded",
            "adequacy": "pass",
            "quantities": {"DRAG": {"value": 1.0}},
            "parameters": values,
            "gradients": {},
        }

    failed, failed_driver = _run_problem(
        arguments, arguments.variables, missing_gradient, mode="adjoint"
    )
    assert len(failed) == 1
    assert failed_driver["termination_status"] == "failed"
    assert "finite gradient" in failed_driver["error"]


def test_adjoint_response_constraints_use_their_own_solver_gradients() -> None:
    arguments = AdjointArguments.model_validate(
        {
            "object_id": "duct",
            "analysis": {"name": "analysis.fluid_internal", "arguments": {}},
            "objective": {"quantity": "DRAG"},
            "constraints": [{"quantity": "LIFT", "unit": "1", "minimum": 0.25}],
            "ffd_box": {
                "corners_m": [
                    [0, 0, 0],
                    [1, 0, 0],
                    [1, 1, 0],
                    [0, 1, 0],
                    [0, 0, 1],
                    [1, 0, 1],
                    [1, 1, 1],
                    [0, 1, 1],
                ],
                "degree": [2, 2, 2],
            },
            "variables": [
                {
                    "name": "bend",
                    "control_point": [1, 0, 1],
                    "direction": [0, 1, 0],
                    "lower_m": 0,
                    "upper_m": 1,
                    "initial_m": 0.8,
                }
            ],
            "max_evaluations": 8,
        }
    )

    def evaluate(values: dict[str, float]) -> dict:
        position = values["bend"]
        return {
            "parameters": {"bend": position},
            "status": "succeeded",
            "adequacy": "pass",
            "feasible": True,
            "quantities": {
                "DRAG": {"value": (position - 0.2) ** 2},
                "LIFT": {"value": position},
            },
            "gradients": {
                "DRAG": {"bend": 2 * (position - 0.2)},
                "LIFT": {"bend": 1.0},
            },
        }

    candidates, _driver = _run_problem(
        arguments, list(arguments.variables), evaluate, mode="adjoint"
    )
    feasible = [item for item in candidates if item.get("feasible")]
    assert feasible
    best = min(feasible, key=lambda item: item["quantities"]["DRAG"]["value"])
    assert best["parameters"]["bend"] == pytest.approx(0.25, abs=1e-6)


def test_adjoint_contract_requires_ordered_ffd_geometry_and_distinct_points() -> None:
    box = {
        "corners_m": [
            [0, 0, 0],
            [1, 0, 0],
            [1, 1, 0],
            [0, 1, 0],
            [0, 0, 1],
            [1, 0, 1],
            [1, 1, 1],
            [0, 1, 1],
        ],
        "degree": [2, 2, 2],
    }
    variable = {
        "name": "bend",
        "control_point": [1, 0, 1],
        "direction": [0, 1, 0],
        "lower_m": -0.01,
        "upper_m": 0.01,
        "initial_m": 0,
    }
    assert FFDBox.model_validate(box).degree == (2, 2, 2)
    assert FFDVariable.model_validate(variable).initial_m == 0
    with pytest.raises(ValidationError, match="SU2 order"):
        FFDBox.model_validate({**box, "corners_m": list(reversed(box["corners_m"]))})
    with pytest.raises(ValidationError, match="unit vector"):
        FFDVariable.model_validate({**variable, "direction": [0, 2, 0]})
    arguments = {
        "object_id": "duct",
        "analysis": {"name": "analysis.fluid_internal", "arguments": {}},
        "objective": {"quantity": "DRAG"},
        "ffd_box": box,
        "variables": [variable],
    }
    AdjointArguments.model_validate(arguments)
    for quantity in SU2_ADJOINT_COEFFICIENTS:
        AdjointArguments.model_validate({**arguments, "objective": {"quantity": quantity}})
    with pytest.raises(ValidationError, match="supported force or moment coefficient"):
        AdjointArguments.model_validate({**arguments, "objective": {"quantity": "PRESSURE_DROP"}})


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_su2_ffd_adjoint_gradient_matches_centered_finite_difference(tmp_path: Path) -> None:
    engine, workspace, revision = start(tmp_path)
    made = engine.execute(
        ExecuteRequest.model_validate(
            {
                "workspace_id": workspace,
                "source_revision": revision,
                "target_pointer": "main",
                "expected_revision": revision,
                "idempotency_key": "adjoint-test-duct",
                "operations": [
                    {
                        "id": "duct",
                        "name": "geometry.cad_box",
                        "version": 1,
                        "arguments": {"size": {"value": [100, 10, 10], "unit": "mm"}},
                    }
                ],
            }
        )
    )
    object_id = made["outputs"]["duct"]["object_id"]
    fluid = internal_fluid(object_id, size=2.5)
    fluid["verification"] = {
        "mesh_sizes_mm": [2.5, 2, 1.5],
        "balance_relative_tolerance": 0.05,
        "quantities": [{"name": "pressure_peak", "field": "Pressure", "unit": "Pa"}],
    }
    analysis = FluidArguments.model_validate(fluid).model_dump(mode="json")
    ffd_box = {
        "tag": "DUCT_SHAPE",
        "corners_m": [
            [-0.005, -0.005, -0.005],
            [0.105, -0.005, -0.005],
            [0.105, 0.015, -0.005],
            [-0.005, 0.015, -0.005],
            [-0.005, -0.005, 0.015],
            [0.105, -0.005, 0.015],
            [0.105, 0.015, 0.015],
            [-0.005, 0.015, 0.015],
        ],
        "degree": [2, 2, 2],
    }
    variables = [
        {
            "name": "wall_bulge",
            "control_point": [1, 0, 1],
            "direction": [0, 1, 0],
            "lower_m": -0.001,
            "upper_m": 0.001,
            "initial_m": 0,
        }
    ]
    source = engine.artifact(workspace, made["outputs"]["duct"]["native_artifact_id"])

    def evaluate(value: float, compute_gradient: bool) -> dict:
        run_directory = tmp_path / f"su2_{len(list(tmp_path.glob('su2_*'))):02d}"
        run_directory.mkdir()
        shutil.copyfile(source, run_directory / "source.step")
        worker_arguments = {
            "object_id": object_id,
            "analysis": analysis,
            "objective": {"quantity": "DRAG", "direction": "minimize"},
            "constraints": [],
            "max_evaluations": 4,
            "ffd_box": ffd_box,
            "variables": variables,
            "values": {"wall_bulge": value},
            "compute_gradient": compute_gradient,
        }
        (run_directory / "request.json").write_text(
            json.dumps({"name": "optimization.adjoint", "arguments": worker_arguments})
        )
        return analysis_adapter.run_adjoint(run_directory)

    center = evaluate(0.0, True)
    step = 0.0005
    positive = evaluate(step, False)
    negative = evaluate(-step, False)
    adjoint_gradient = center["gradients"]["DRAG"]["wall_bulge"]
    finite_difference = (positive["objective"]["value"] - negative["objective"]["value"]) / (
        2 * step
    )
    assert center["adjoint_convergence"]["status"] == "converged"
    assert center["flow"]["convergence"] == "converged"
    assert center["flow"]["conservation"]["status"] == "pass"
    assert math.isfinite(adjoint_gradient) and math.isfinite(finite_difference)
    assert abs(finite_difference) > 1e-4
    assert adjoint_gradient == pytest.approx(finite_difference, rel=0.05, abs=1e-6)


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_queued_su2_adjoint_optimization_publishes_refined_mesh_evidence(tmp_path: Path) -> None:
    engine, workspace, revision = start(tmp_path)
    made = engine.execute(
        ExecuteRequest.model_validate(
            {
                "workspace_id": workspace,
                "source_revision": revision,
                "target_pointer": "main",
                "expected_revision": revision,
                "idempotency_key": "adjoint-optimization-duct",
                "operations": [
                    {
                        "id": "duct",
                        "name": "geometry.cad_box",
                        "version": 1,
                        "arguments": {"size": {"value": [100, 10, 10], "unit": "mm"}},
                    }
                ],
            }
        )
    )
    object_id = made["outputs"]["duct"]["object_id"]
    fluid = internal_fluid(object_id, size=2.5)
    fluid["residual_target_log10"] = -10.0
    fluid["maximum_iterations"] = 10000
    fluid["verification"] = {
        "mesh_sizes_mm": [2.5, 2.25, 2],
        "balance_relative_tolerance": 0.05,
        "quantities": [{"name": "pressure_peak", "field": "Pressure", "unit": "Pa"}],
    }
    ffd_box = {
        "tag": "DUCT_SHAPE",
        "corners_m": [
            [-0.005, -0.005, -0.005],
            [0.105, -0.005, -0.005],
            [0.105, 0.015, -0.005],
            [-0.005, 0.015, -0.005],
            [-0.005, -0.005, 0.015],
            [0.105, -0.005, 0.015],
            [0.105, 0.015, 0.015],
            [-0.005, 0.015, 0.015],
        ],
        "degree": [2, 2, 2],
    }
    arguments = {
        "object_id": object_id,
        "analysis": {"name": "analysis.fluid_internal", "arguments": fluid},
        "objective": {"quantity": "DRAG", "direction": "minimize"},
        "ffd_box": ffd_box,
        "variables": [
            {
                "name": "wall_bulge",
                "control_point": [1, 0, 1],
                "direction": [0, 1, 0],
                "lower_m": -0.0001,
                "upper_m": 0.0001,
                "initial_m": 0,
            }
        ],
        "mesh_refinement_relative_tolerance": 0.12,
        "max_evaluations": 3,
    }
    request = AnalysisRequest.model_validate(
        {
            "workspace_id": workspace,
            "source_revision": made["result_revision"],
            "idempotency_key": "queued-adjoint-optimization",
            "operation": {
                "id": "adjoint",
                "name": "optimization.adjoint",
                "arguments": arguments,
            },
        }
    )
    payload = request.model_dump(mode="json")
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    store = JobStore(engine.database)
    job, _created = store.create(payload, digest)
    claim = store.claim(workspace, job["job_id"])
    assert claim is not None
    token, _ = claim
    result = engine.analyze(request, _job=(job["job_id"], token))

    assert result["status"] == "succeeded", json.dumps(result, indent=2)
    report = result["outputs"]["adjoint"]["measurements"]
    assert report["mode"] == "su2_discrete_adjoint_shape_optimization"
    assert report["best_candidate_confirmed"] is True, json.dumps(report, indent=2)
    assert len(report["mesh_refinement"]["levels"]) == 3
    assert report["mesh_refinement"]["adequacy"] == "pass"
    assert report["evaluations"]
    values = [
        item["quantities"]["DRAG"]["value"] for item in report["evaluations"] if item["feasible"]
    ]
    assert min(values) < values[0]
    assert report["geometry_parameterization"]["source_cad_mutated"] is False
    assert "optimized_mesh_artifact_id" in result["outputs"]["adjoint"]
    assert "gradient_artifact_id" in result["outputs"]["adjoint"]
    package = engine.artifact(workspace, result["outputs"]["adjoint"]["package_artifact_id"])
    with zipfile.ZipFile(package) as archive:
        assert (
            json.loads(archive.read("manifest.json"))["source_revision"] == made["result_revision"]
        )
        assert all(
            f"confirmation_{index:03d}/solver.log" in archive.namelist() for index in range(3)
        )
        assert "candidate_001/worker_source/worker.py" in archive.namelist()
    assert engine.workspace(workspace)["main_revision"] == made["result_revision"]
    assert store.get(workspace, job["job_id"])["state"] == "succeeded"


def test_optimization_contract_rejects_unbounded_and_unitless_constraints() -> None:
    with pytest.raises(ValidationError):
        SweepArguments.model_validate(
            {
                **base_arguments(),
                "constraints": [{"quantity": "stress", "maximum": 2e8}],
                "variables": [{"name": "width", "unit": "mm", "values": [1, 2]}],
            }
        )
    with pytest.raises(ValidationError):
        ContinuousVariable.model_validate(
            {"name": "width", "unit": "mm", "lower": 10, "upper": 10, "initial": 10}
        )
    assert OptimizationObjective(quantity="tip_x").direction == "minimize"
    assert ResponseConstraint(quantity="stress", unit="Pa", maximum=2e8).maximum == 2e8


@pytest.mark.usefixtures("native_python", "qualified_analysis")
def test_queued_openmdao_sweep_rebuilds_geometry_and_publishes_confirmed_evidence(tmp_path):
    engine, workspace, revision = start(tmp_path)
    created = engine.execute(
        ExecuteRequest.model_validate(
            {
                "workspace_id": workspace,
                "source_revision": revision,
                "target_pointer": "main",
                "expected_revision": revision,
                "idempotency_key": "build-parameterized-bar",
                "operations": [
                    {
                        "id": "width",
                        "name": "document.set_parameter",
                        "version": 1,
                        "arguments": {"name": "width", "definition": {"value": 10, "unit": "mm"}},
                    },
                    {
                        "id": "bar",
                        "name": "geometry.cad_box",
                        "version": 1,
                        "arguments": {
                            "size": {
                                "value": [100, {"parameter": "width"}, {"parameter": "width"}],
                                "unit": "mm",
                            }
                        },
                    },
                ],
            }
        )
    )
    identity = created["outputs"]["bar"]["object_id"]
    source_revision = created["result_revision"]
    parameters = {
        "object_id": identity,
        "size_mm": 10,
        "unit": "mm",
        "regions": [
            {"name": "left", "axis": "x", "coordinate_mm": 0},
            {"name": "right", "axis": "x", "coordinate_mm": 100},
        ],
    }
    analysis = {
        **parameters,
        "youngs_modulus_pa": 200e9,
        "poisson_ratio": 0,
        "displacements": [{"region": "left", "values_mm": [0, 0, 0]}],
        "forces": [{"region": "right", "total_n": [20000, 0, 0]}],
        "verification": {
            "mesh_sizes_mm": [10, 5, 2.5],
            "quantities": [
                {
                    "name": "tip_x",
                    "field": "DISP",
                    "component": 0,
                    "unit": "m",
                    "relative_tolerance": 0.1,
                    "absolute_tolerance": 1e-6,
                },
                {
                    # Peak stress at discrete nodal loads is singular under refinement.
                    # The service displacement limit is a convergent response.
                    "name": "service_displacement",
                    "field": "DISP",
                    "component": "magnitude",
                    "unit": "m",
                    "relative_tolerance": 0.1,
                    "absolute_tolerance": 1e-6,
                },
            ],
        },
    }
    request = AnalysisRequest.model_validate(
        {
            "workspace_id": workspace,
            "source_revision": source_revision,
            "idempotency_key": "width-sweep",
            "operation": {
                "id": "optimization",
                "name": "optimization.sweep",
                "arguments": {
                    "object_id": identity,
                    "analysis": {"name": "analysis.structural", "arguments": analysis},
                    "objective": {"quantity": "tip_x", "direction": "minimize"},
                    "constraints": [
                        {"quantity": "service_displacement", "unit": "m", "maximum": 75e-6}
                    ],
                    "variables": [{"name": "width", "unit": "mm", "values": [10, 20]}],
                    "max_evaluations": 2,
                },
            },
        }
    )
    payload = request.model_dump(mode="json")
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    store = JobStore(engine.database)
    job, _created = store.create(payload, digest)
    claim = store.claim(workspace, job["job_id"])
    assert claim is not None
    token, _ = claim

    result = engine.analyze(request, _job=(job["job_id"], token))

    assert result["status"] == "succeeded", result
    report = result["outputs"]["optimization"]["measurements"]
    assert report["optimization_status"] == "best_candidate_confirmed"
    assert report["best_candidate_confirmed"] is True
    assert report["driver"]["evaluations"] == 2
    assert report["confirmation"]["objective_stable"] is True
    assert report["selected_candidate"]["width"]["value"] == pytest.approx(20)
    assert report["evaluations"][0]["feasible"] is False
    assert report["evaluations"][1]["feasible"] is True
    # Uniform axial extension reference F L / (E A); discrete face loads perturb the tip field.
    assert report["evaluations"][1]["quantities"]["tip_x"]["value"] == pytest.approx(25e-6, rel=0.2)
    assert engine.workspace(workspace)["main_revision"] == source_revision
    assert store.get(workspace, job["job_id"])["state"] == "succeeded"


@pytest.mark.usefixtures("native_python")
def test_inlet_profile_adjoints_reject_before_native_dispatch(tmp_path):
    from test_inspection import box

    from design_engine.application import EngineError

    engine, workspace, revision = start(tmp_path)
    made = box(engine, workspace, revision, "duct", [100, 10, 10])
    identity = made["outputs"]["duct"]["object_id"]
    fluid = internal_fluid(identity)
    fluid["regions"][0]["velocity_profile"] = {
        "center_mm": [0, 5, 5],
        "axis_u": [0, 1, 0],
        "axis_v": [0, 0, 1],
        "half_widths_mm": [5, 5],
    }
    request = AnalysisRequest.model_validate(
        {
            "workspace_id": workspace,
            "source_revision": made["result_revision"],
            "idempotency_key": "unqualified-profile-adjoint",
            "operation": {
                "id": "adjoint",
                "name": "optimization.adjoint",
                "arguments": {
                    "object_id": identity,
                    "analysis": {"name": "analysis.fluid_internal", "arguments": fluid},
                    "objective": {"quantity": "DRAG"},
                    "ffd_box": {
                        "degree": [2, 2, 2],
                        "corners_m": [
                            [0, 0, 0],
                            [1, 0, 0],
                            [1, 1, 0],
                            [0, 1, 0],
                            [0, 0, 1],
                            [1, 0, 1],
                            [1, 1, 1],
                            [0, 1, 1],
                        ],
                    },
                    "variables": [
                        {
                            "name": "bend",
                            "control_point": [1, 0, 1],
                            "direction": [0, 1, 0],
                            "lower_m": -0.001,
                            "upper_m": 0.001,
                            "initial_m": 0,
                        }
                    ],
                },
            },
        }
    )
    payload = request.model_dump(mode="json")
    store = JobStore(engine.database)
    job, _ = store.create(
        payload, hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    )
    claim = store.claim(workspace, job["job_id"])
    assert claim is not None
    with pytest.raises(
        EngineError, match="Inlet-profile adjoint derivatives are not qualified"
    ) as failure:
        engine.analyze(request, _job=(job["job_id"], claim[0]))
    assert failure.value.code == "unsupported_operation"
    assert engine.workspace(workspace)["main_revision"] == made["result_revision"]
