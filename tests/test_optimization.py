"""OpenMDAO design exploration and independently checked candidate evidence."""

import hashlib
import json

import pytest
from pydantic import ValidationError
from test_analysis import qualified_analysis  # noqa: F401
from test_cad_import import native_python  # noqa: F401
from test_mesh_fields import start

from design_engine.adapters.job_store import JobStore
from design_engine.adapters.optimization import _run_problem
from design_engine.analysis_contracts import AnalysisRequest
from design_engine.contracts import ExecuteRequest
from design_engine.optimization_contracts import (
    ContinuousVariable,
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
                        "arguments": {"name": "width", "definition": {"value": 10, "unit": "mm"}},
                    },
                    {
                        "id": "bar",
                        "name": "geometry.cad_box",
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
                    "name": "stress",
                    "field": "STRESS",
                    "component": 0,
                    "unit": "Pa",
                    "relative_tolerance": 0.1,
                    "absolute_tolerance": 1e6,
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
                    "constraints": [{"quantity": "stress", "unit": "Pa", "maximum": 300e6}],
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
    assert engine.workspace(workspace)["main_revision"] == source_revision
    assert store.get(workspace, job["job_id"])["state"] == "succeeded"
