"""Validation for unit-aware analysis operations and solver modes."""

import pytest
from pydantic import ValidationError

from design_engine.analysis_contracts import AnalysisRequest, FluidArguments
from design_engine.registry import OPERATIONS


def fluid_arguments() -> dict[str, object]:
    return {
        "object_id": "fluid-domain",
        "size_mm": 5,
        "unit": "mm",
        "regions": [
            {"name": "inlet", "axis": "x", "coordinate_mm": 0},
            {"name": "outlet", "axis": "x", "coordinate_mm": 100},
        ],
        "density_kg_m3": 1,
        "dynamic_viscosity_pa_s": 0.0025,
        "inlet_velocity_m_s": [1, 0, 0],
        "outlet_pressure_pa": 0,
        "maximum_iterations": 500,
    }


def test_fluid_contract_accepts_si_properties_and_named_flow_boundaries() -> None:
    arguments = FluidArguments.model_validate(fluid_arguments())

    assert arguments.density_kg_m3 == 1
    assert {region.name for region in arguments.regions} == {"inlet", "outlet"}
    assert arguments.regions[0].velocity_m_s == (1, 0, 0)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            {
                "regions": [
                    {"name": "inlet", "axis": "x", "coordinate_mm": 0},
                    {"name": "wall", "axis": "x", "coordinate_mm": 100},
                ]
            },
            "role inlet or outlet",
        ),
        ({"inlet_velocity_m_s": [0, 0, 0]}, "nonzero velocity_m_s"),
        ({"inlet_velocity_m_s": [0, 1, 0]}, "normal to its planar boundary"),
        ({"inlet_velocity_m_s": [-1, 0, 0]}, "point from the inlet plane"),
        (
            {
                "regions": [
                    {
                        "name": "feed",
                        "role": "inlet",
                        "axis": "x",
                        "coordinate_mm": 0,
                        "velocity_m_s": [1, 0, 0],
                    },
                    {
                        "name": "branch",
                        "role": "outlet",
                        "axis": "y",
                        "coordinate_mm": 100,
                        "pressure_pa": 0,
                    },
                ]
            },
            None,
        ),
        ({"dynamic_viscosity_pa_s": 0}, "greater than 0"),
    ],
)
def test_fluid_contract_rejects_invalid_inputs(
    change: dict[str, object], message: str | None
) -> None:
    if message is None:
        arguments = FluidArguments.model_validate({**fluid_arguments(), **change})
        assert {region.role for region in arguments.regions} == {"inlet", "outlet"}
        return
    with pytest.raises(ValidationError, match=message):
        FluidArguments.model_validate({**fluid_arguments(), **change})


def test_fluid_contract_accepts_multiple_and_angled_ports_and_models() -> None:
    arguments = FluidArguments.model_validate(
        {
            **fluid_arguments(),
            "regions": [
                {
                    "name": "supply_a",
                    "role": "inlet",
                    "normal": [1, 0, 0],
                    "point_mm": [0, 0, 0],
                    "velocity_m_s": [1, 0, 0],
                },
                {
                    "name": "supply_b",
                    "role": "inlet",
                    "normal": [1, 1, 0],
                    "point_mm": [10, 0, 0],
                    "velocity_m_s": [2, 2, 0],
                },
                {
                    "name": "outlet_a",
                    "role": "outlet",
                    "axis": "y",
                    "coordinate_mm": 100,
                    "pressure_pa": 50,
                },
            ],
            "turbulence_model": "SST",
            "transient": {"time_step_s": 0.001, "time_steps": 10},
            "inlet_velocity_m_s": None,
            "outlet_pressure_pa": None,
        }
    )

    assert len([region for region in arguments.regions if region.role == "inlet"]) == 2
    assert arguments.turbulence_model == "SST"
    assert arguments.transient is not None and arguments.transient.time_steps == 10


def test_fluid_contract_accepts_expanded_domain_port_count_and_requested_steps() -> None:
    regions = [
        {
            "name": "inlet",
            "role": "inlet",
            "axis": "x",
            "coordinate_mm": 0,
            "velocity_m_s": [1, 0, 0],
        }
    ]
    regions.extend(
        {
            "name": f"outlet_{index}",
            "role": "outlet",
            "axis": "x",
            "coordinate_mm": 100 + index,
            "pressure_pa": 0,
        }
        for index in range(40)
    )
    arguments = FluidArguments.model_validate(
        {
            **fluid_arguments(),
            "size_mm": 10001,
            "regions": regions,
            "transient": {"time_step_s": 0.001, "time_steps": 10001},
            "maximum_iterations": 10001,
            "inlet_velocity_m_s": None,
            "outlet_pressure_pa": None,
        }
    )

    assert len(arguments.regions) == 41
    assert arguments.size_mm == 10001
    assert arguments.transient is not None and arguments.transient.time_steps == 10001


def test_analysis_request_registers_internal_fluid_operation() -> None:
    request = AnalysisRequest.model_validate(
        {
            "workspace_id": "workspace",
            "source_revision": "revision",
            "idempotency_key": "fluid-run",
            "operation": {
                "id": "fluid",
                "name": "analysis.fluid_internal",
                "arguments": fluid_arguments(),
            },
        }
    )

    assert request.operation.name == "analysis.fluid_internal"
    capability = OPERATIONS[("analysis.fluid_internal", 1)].capability()
    assert capability["status"] == "verified"
    assert "branching and parallel passages" in capability["qualified_scope"]


@pytest.mark.parametrize(
    "change",
    [
        {"quantities": [{"name": "q", "field": "DISP", "unit": "m", "component": -1}]},
        {"quantities": [{"name": "q", "field": "DISP", "unit": "m", "minimum": 2, "maximum": 1}]},
        {"balance_absolute_tolerances": {"mm": 1}},
        {"balance_absolute_tolerances": {"N": -1}},
        {"balance_relative_tolerance": float("nan")},
    ],
)
def test_verification_rejects_inconsistent_units_limits_and_nonfinite_values(change):
    from design_engine.analysis_contracts import AnalysisVerification

    valid = {"quantities": [{"name": "q", "field": "DISP", "unit": "m"}]}
    with pytest.raises(ValidationError):
        AnalysisVerification.model_validate({**valid, **change})


def test_capability_discovery_advertises_verification_scope_and_typed_inputs():
    capability = OPERATIONS[("analysis.structural", 1)].capability()
    assert capability["numerical_verification"]["single_mesh_adequacy"] == "not_evaluated"
    definitions = capability["input_schema"]["$defs"]
    assert {"mesh_sizes_mm", "quantities", "balance_absolute_tolerances"} <= definitions[
        "AnalysisVerification"
    ]["properties"].keys()
    assert "time_step_refinement_factors" in definitions["AnalysisVerification"]["properties"]
    assert "time_reduction" in definitions["AnalysisQuantity"]["properties"]


def test_transient_contract_accepts_explicit_time_step_study_and_time_reduction():
    arguments = FluidArguments.model_validate(
        {
            **fluid_arguments(),
            "transient": {"time_step_s": 0.001, "time_steps": 4},
            "verification": {
                "time_step_refinement_factors": [1, 2, 4],
                "quantities": [
                    {
                        "name": "peak_pressure",
                        "field": "Pressure",
                        "unit": "Pa",
                        "time_reduction": "maximum",
                    }
                ],
            },
        }
    )
    assert arguments.verification is not None
    assert arguments.verification.time_step_refinement_factors == [1, 2, 4]
    assert arguments.verification.quantities[0].time_reduction == "maximum"


@pytest.mark.parametrize(
    "verification",
    [
        {
            "time_step_refinement_factors": [2, 4, 8],
            "quantities": [{"name": "q", "field": "Pressure", "unit": "Pa"}],
        },
        {
            "time_step_refinement_factors": [1, 2, 2],
            "quantities": [{"name": "q", "field": "Pressure", "unit": "Pa"}],
        },
    ],
)
def test_transient_contract_requires_factors_to_start_at_one_and_increase(verification):
    with pytest.raises(ValidationError, match="Time-step refinement factors"):
        FluidArguments.model_validate(
            {
                **fluid_arguments(),
                "transient": {"time_step_s": 0.001, "time_steps": 4},
                "verification": verification,
            }
        )


def test_time_refinement_and_time_reductions_require_transient_fluid():
    with pytest.raises(ValidationError, match="requires transient fluid analysis"):
        FluidArguments.model_validate(
            {
                **fluid_arguments(),
                "verification": {
                    "time_step_refinement_factors": [1, 2, 4],
                    "quantities": [{"name": "q", "field": "Pressure", "unit": "Pa"}],
                },
            }
        )
    with pytest.raises(ValidationError, match="Time reductions require transient"):
        FluidArguments.model_validate(
            {
                **fluid_arguments(),
                "verification": {
                    "quantities": [
                        {
                            "name": "q",
                            "field": "Pressure",
                            "unit": "Pa",
                            "time_reduction": "maximum",
                        }
                    ]
                },
            }
        )


@pytest.mark.parametrize("method", ["GREEN_GAUSS", "WEIGHTED_LEAST_SQUARES"])
def test_explicit_flow_gradient_and_wall_sizing_contract(method):
    arguments = FluidArguments.model_validate(
        {
            **fluid_arguments(),
            "gradient_method": method,
            "wall_refinement": {"size_ratio": 0.25, "transition_distance_mm": 2},
        }
    )
    assert arguments.gradient_method == method
    assert arguments.wall_refinement.size_ratio == 0.25
    assert arguments.wall_refinement.sampling == 100
    assert arguments.verification is None


def test_fluid_wall_resolution_contract_requires_turbulence_and_valid_y_plus_band():
    arguments = FluidArguments.model_validate(
        {
            **fluid_arguments(),
            "turbulence_model": "SST",
            "wall_resolution": {
                "treatment": "standard_wall_function",
                "minimum_y_plus": 30,
                "maximum_y_plus": 100,
            },
        }
    )
    assert arguments.wall_resolution is not None
    assert arguments.wall_resolution.maximum_y_plus == 100
    with pytest.raises(ValidationError, match="require the SA or SST"):
        FluidArguments.model_validate(
            {
                **fluid_arguments(),
                "wall_resolution": {
                    "treatment": "integrate_to_wall",
                    "maximum_y_plus": 1,
                },
            }
        )
    with pytest.raises(ValidationError, match="require a minimum_y_plus"):
        FluidArguments.model_validate(
            {
                **fluid_arguments(),
                "turbulence_model": "SA",
                "wall_resolution": {
                    "treatment": "standard_wall_function",
                    "maximum_y_plus": 100,
                },
            }
        )


@pytest.mark.parametrize(
    "change",
    [
        {"gradient_method": "automatic"},
        {"wall_refinement": {"size_ratio": 1, "transition_distance_mm": 2}},
        {"wall_refinement": {"size_ratio": 0, "transition_distance_mm": 2}},
        {"wall_refinement": {"size_ratio": 0.5, "transition_distance_mm": 0}},
        {"wall_refinement": {"size_ratio": 0.5, "transition_distance_mm": 2, "sampling": 1}},
        {"wall_refinement": {"size_ratio": float("nan"), "transition_distance_mm": 2}},
    ],
)
def test_flow_mesh_controls_reject_invalid_requests(change):
    with pytest.raises(ValidationError):
        FluidArguments.model_validate({**fluid_arguments(), **change})


def test_steady_profile_and_resource_budgets_are_explicit():
    data = fluid_arguments()
    data["regions"][0]["velocity_profile"] = {
        "center_mm": [0, 5, 5],
        "axis_u": [0, 1, 0],
        "axis_v": [0, 0, 1],
        "half_widths_mm": [5, 5],
    }
    arguments = FluidArguments.model_validate(
        {
            **data,
            "initial_velocity_m_s": [0, 0, 0],
            "maximum_elements": 600000,
            "maximum_nodes": 300000,
            "solver_timeout_seconds": 480,
            "slope_limiter": "VENKATAKRISHNAN_WANG",
        }
    )
    assert arguments.regions[0].velocity_profile.center_mm == (0, 5, 5)
    assert arguments.initial_velocity_m_s == (0, 0, 0)
    assert arguments.maximum_elements == 600000
    assert arguments.maximum_nodes == 300000
    assert arguments.solver_timeout_seconds == 480


@pytest.mark.parametrize(
    "change",
    [
        {"center_mm": [1, 5, 5]},
        {"axis_u": [1, 0, 0]},
        {"axis_u": [0, 2, 0]},
        {"axis_v": [0, 1, 0]},
        {"half_widths_mm": [0, 5]},
        {"center_mm": [0, float("nan"), 5]},
    ],
)
def test_velocity_profiles_reject_incompatible_frames(change):
    data = fluid_arguments()
    data["regions"][0]["velocity_profile"] = {
        "center_mm": [0, 5, 5],
        "axis_u": [0, 1, 0],
        "axis_v": [0, 0, 1],
        "half_widths_mm": [5, 5],
        **change,
    }
    with pytest.raises(ValidationError):
        FluidArguments.model_validate(data)


@pytest.mark.parametrize(
    "change",
    [
        {"maximum_elements": 0},
        {"maximum_nodes": -1},
        {"solver_timeout_seconds": 0},
        {"solver_timeout_seconds": 1.5},
    ],
)
def test_analysis_resource_budgets_require_positive_integers(change):
    with pytest.raises(ValidationError):
        FluidArguments.model_validate({**fluid_arguments(), **change})


def test_turbulent_profile_solver_combinations_are_rejected():
    data = fluid_arguments()
    data["regions"][0]["velocity_profile"] = {
        "center_mm": [0, 5, 5],
        "axis_u": [0, 1, 0],
        "axis_v": [0, 0, 1],
        "half_widths_mm": [5, 5],
    }
    with pytest.raises(ValidationError, match="laminar flow"):
        FluidArguments.model_validate({**data, "turbulence_model": "SA"})


def test_wall_compatible_laminar_profile_can_be_time_dependent():
    data = fluid_arguments()
    data["regions"][0]["velocity_profile"] = {
        "center_mm": [0, 5, 5],
        "axis_u": [0, 1, 0],
        "axis_v": [0, 0, 1],
        "half_widths_mm": [5, 5],
    }
    arguments = FluidArguments.model_validate(
        {
            **data,
            "transient": {"time_step_s": 0.001, "time_steps": 2},
        }
    )
    assert arguments.transient is not None
    assert arguments.regions[0].velocity_profile is not None
