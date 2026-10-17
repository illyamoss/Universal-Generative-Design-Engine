"""Validation for bounded, unit-aware analysis operation inputs."""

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
    assert arguments.inlet_velocity_m_s == (1, 0, 0)
    assert {region.name for region in arguments.regions} == {"inlet", "outlet"}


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
            "exactly inlet and outlet",
        ),
        (
            {
                "regions": [
                    {"name": "INLET", "axis": "x", "coordinate_mm": 0},
                    {"name": "OUTLET", "axis": "x", "coordinate_mm": 100},
                ]
            },
            "exactly inlet and outlet",
        ),
        ({"inlet_velocity_m_s": [0, 0, 0]}, "nonzero magnitude"),
        ({"inlet_velocity_m_s": [0, 1, 0]}, "normal to the inlet plane"),
        ({"inlet_velocity_m_s": [-1, 0, 0]}, "point from the inlet plane"),
        (
            {
                "regions": [
                    {"name": "inlet", "axis": "x", "coordinate_mm": 0},
                    {"name": "outlet", "axis": "y", "coordinate_mm": 100},
                ]
            },
            "same axis",
        ),
        ({"dynamic_viscosity_pa_s": 0}, "greater than 0"),
        ({"maximum_iterations": 10001}, "less than or equal to 10000"),
    ],
)
def test_fluid_contract_rejects_unqualified_inputs(change: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        FluidArguments.model_validate({**fluid_arguments(), **change})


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
    assert OPERATIONS[("analysis.fluid_internal", 1)].capability()["status"] == "verified"
