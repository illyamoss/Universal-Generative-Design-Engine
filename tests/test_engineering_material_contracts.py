"""Reject ambiguous material models, unstable elasticity and incompatible load combinations."""

import copy

import pytest
from pydantic import ValidationError
from test_analysis import structural
from test_engineering_materials import material

from design_engine.analysis_contracts import StructuralArguments


@pytest.mark.parametrize(
    "change",
    [
        {"youngs_modulus_pa": None},
        {"material": material()},
        {"pressures": [{"region": "missing", "pressure_pa": 1}]},
        {"regions": [{"name": "left", "axis": "x", "coordinate_mm": 0, "body_index": 1}]},
        {"nonlinear": {"minimum_increment": 0.2, "initial_increment": 0.1}},
        {"contact_object_ids": ["obj"]},
        {"contacts": [{"slave_region": "left", "master_region": "right", "stiffness_pa_m": 1e12}]},
    ],
)
def test_invalid_structural_combinations_reject(change):
    args = structural("obj")
    args.update(change)
    with pytest.raises(ValidationError):
        StructuralArguments.model_validate(args)


@pytest.mark.parametrize(
    "change",
    [
        {"orientation": {"axis_1": [2, 0, 0], "axis_2": [0, 1, 0]}},
        {"orientation": {"axis_1": [1, 0, 0], "axis_2": [1, 0, 0]}},
        {"poisson_ratios": [4, 4, 4]},
        {"youngs_moduli_pa": [0, 1, 1]},
        {"shear_moduli_pa": [1, float("nan"), 1]},
        {"plastic_curve": [{"yield_stress_pa": 1e6, "plastic_strain": 0}]},
        {"kind": "isotropic"},
    ],
)
def test_invalid_material_data_reject(change):
    args = structural("obj")
    args.pop("youngs_modulus_pa")
    args.pop("poisson_ratio")
    data = material()
    data.update(change)
    args["material"] = data
    with pytest.raises(ValidationError):
        StructuralArguments.model_validate(args)


def test_dynamic_density_and_contact_body_identity_are_explicit():
    args = structural("obj")
    args.pop("youngs_modulus_pa")
    args.pop("poisson_ratio")
    args["material"] = material()
    args["dynamics"] = {"time_step_s": 0.001, "time_steps": 10}
    with pytest.raises(ValidationError, match="density"):
        StructuralArguments.model_validate(args)
    args["material"]["density_kg_m3"] = 1500
    assert StructuralArguments.model_validate(args).dynamics.time_steps == 10
    contact = copy.deepcopy(args)
    contact.pop("dynamics")
    contact.update(
        contact_object_ids=["other"],
        nonlinear={},
        contacts=[{"slave_region": "left", "master_region": "right", "stiffness_pa_m": 1e12}],
    )
    with pytest.raises(ValidationError, match="distinct bodies"):
        StructuralArguments.model_validate(contact)


def test_unknown_nonlinear_balance_cannot_become_mesh_or_solution_pass():
    from design_engine.analysis_verification import assess_refinement, assess_solution

    reports = [
        {
            "mesh": {"element_count": count},
            "runtime_identity": "same",
            "convergence": "converged",
            "conservation": {"status": "not_evaluated"},
            "quantities": {"tip": {"value": 0.01}},
        }
        for count in [100, 200, 400]
    ]
    verification = {
        "quantities": [
            {"name": "tip", "absolute_tolerance": 0, "relative_tolerance": 0.02, "unit": "m"}
        ]
    }
    mesh = assess_refinement(reports, verification)
    assert mesh["status"] == "not_evaluated"
    report = {**reports[-1], "mesh_adequacy": mesh["status"]}
    assess_solution(report)
    assert report["solution_adequacy"] == "not_evaluated"
