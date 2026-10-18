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


@pytest.mark.parametrize(
    "data",
    [
        {"kind": "anisotropic", "stiffness_pa": [[0] * 6 for _ in range(6)]},
        {"kind": "neo_hooke", "c10_pa": 1e6, "c01_pa": 1, "d1_inverse_pa": 1e-7},
        {"kind": "mooney_rivlin", "c10_pa": 1e6, "d1_inverse_pa": -1},
    ],
)
def test_invalid_general_or_hyperelastic_material_rejects(data):
    args = structural("obj")
    args.pop("youngs_modulus_pa")
    args.pop("poisson_ratio")
    args.update(material=data, nonlinear={"large_deformation": True})
    with pytest.raises(ValidationError):
        StructuralArguments.model_validate(args)


@pytest.mark.parametrize(
    "change",
    [
        {"load_amplitude": {"points": [[0, 0], [1, 1]]}},
        {"nonlinear": {"duration_s": 2}, "load_amplitude": {"points": [[0, 0], [1, 1]]}},
        {"nonlinear": {}, "load_amplitude": {"points": [[0, 0], [0, 1]]}},
        {"dynamics": {"time_step_s": 0.001, "time_steps": 2, "integration": "explicit"}},
        {"contact_materials": [material()]},
    ],
)
def test_incomplete_history_dynamics_and_per_body_material_reject(change):
    args = structural("obj")
    args.update(change)
    with pytest.raises(ValidationError):
        StructuralArguments.model_validate(args)


def test_friction_requires_declared_tangential_stiffness():
    from design_engine.analysis_contracts import ContactPair

    with pytest.raises(ValidationError, match="tangential stiffness"):
        ContactPair.model_validate(
            {
                "slave_region": "a",
                "master_region": "b",
                "stiffness_pa_m": 1e12,
                "friction_coefficient": 0.2,
            }
        )


def test_anisotropic_off_diagonal_stability_and_symmetry():
    from design_engine.analysis_contracts import GeneralElasticMaterial

    matrix = [[10.0 if i == j else 0.0 for j in range(6)] for i in range(6)]
    matrix[0][3] = matrix[3][0] = 2
    assert GeneralElasticMaterial(kind="anisotropic", stiffness_pa=matrix).kind == "anisotropic"
    matrix[3][0] = 0
    with pytest.raises(ValidationError, match="symmetric"):
        GeneralElasticMaterial(kind="anisotropic", stiffness_pa=matrix)
    matrix[3][0] = matrix[0][3] = 20
    with pytest.raises(ValidationError, match="positive definite"):
        GeneralElasticMaterial(kind="anisotropic", stiffness_pa=matrix)


def test_temperature_history_cannot_cross_absolute_zero():
    from design_engine.analysis_contracts import Temperature

    with pytest.raises(ValidationError, match="positive"):
        Temperature.model_validate(
            {"region": "hot", "value_k": 300, "amplitude": {"points": [[0, 1], [1, 0]]}}
        )


def test_composite_residual_values_are_dimensionless_fractions():
    from test_composite_damage import hashin

    from design_engine.analysis_contracts import HashinDamageMaterial

    data = hashin()
    data["residual_stress_fractions"] = [0.1] * 6
    assert HashinDamageMaterial.model_validate(data).residual_stress_fractions == (0.1,) * 6
    data["residual_stress_fractions"][0] = 2
    with pytest.raises(ValidationError):
        HashinDamageMaterial.model_validate(data)


def test_standalone_steady_heat_does_not_claim_temperature_history():
    from test_analysis import thermal

    from design_engine.analysis_contracts import ThermalArguments

    args = thermal("obj")
    args["temperatures"][1]["amplitude"] = {"points": [[0, 0.75], [1, 1]]}
    with pytest.raises(ValidationError, match="incremental timing"):
        ThermalArguments.model_validate(args)
