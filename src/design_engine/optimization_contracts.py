"""Typed requests for OpenMDAO-backed parameter studies."""

import math
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from design_engine.contracts import StrictModel

Finite = Annotated[float, Field(allow_inf_nan=False)]
ParameterName = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")]
MAX_OPTIMIZATION_EVALUATIONS = 24
SU2_ADJOINT_COEFFICIENTS = frozenset(
    {
        "DRAG",
        "LIFT",
        "SIDEFORCE",
        "MOMENT_X",
        "MOMENT_Y",
        "MOMENT_Z",
        "FORCE_X",
        "FORCE_Y",
        "FORCE_Z",
    }
)


class AnalysisCase(StrictModel):
    name: Literal["analysis.structural", "analysis.thermal", "analysis.fluid_internal"]
    arguments: dict[str, object]


class OptimizationObjective(StrictModel):
    quantity: ParameterName
    direction: Literal["minimize", "maximize"] = "minimize"


class ResponseConstraint(StrictModel):
    quantity: ParameterName
    unit: str = Field(min_length=1, max_length=40)
    minimum: Finite | None = None
    maximum: Finite | None = None

    @model_validator(mode="after")
    def require_limit(self) -> Self:
        if self.minimum is None and self.maximum is None:
            raise ValueError("A response constraint requires a minimum or maximum")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("Constraint minimum must not exceed maximum")
        return self


class SweepVariable(StrictModel):
    name: ParameterName
    unit: Literal["mm", "deg", "1", "1/mm"]
    values: list[Finite] = Field(min_length=2, max_length=8)

    @model_validator(mode="after")
    def distinct_values(self) -> Self:
        if len(set(self.values)) != len(self.values):
            raise ValueError("Sweep values must be distinct")
        return self


class ContinuousVariable(StrictModel):
    name: ParameterName
    unit: Literal["mm", "deg", "1", "1/mm"]
    lower: Finite
    upper: Finite
    initial: Finite

    @model_validator(mode="after")
    def valid_bounds(self) -> Self:
        if self.lower >= self.upper:
            raise ValueError("Continuous variable lower bound must be below upper bound")
        if not self.lower <= self.initial <= self.upper:
            raise ValueError("Initial value must be inside the declared bounds")
        return self


class OptimizationCommon(StrictModel):
    object_id: str = Field(min_length=1)
    analysis: AnalysisCase
    objective: OptimizationObjective
    constraints: list[ResponseConstraint] = Field(default_factory=list, max_length=12)
    max_evaluations: int = Field(default=12, ge=2, le=MAX_OPTIMIZATION_EVALUATIONS)

    @model_validator(mode="after")
    def distinct_responses(self) -> Self:
        names = [item.quantity for item in self.constraints]
        if len(names) != len(set(names)):
            raise ValueError("Constraint quantities must be unique")
        if self.objective.quantity in names:
            raise ValueError("The objective quantity cannot also be a constraint")
        return self


class SweepArguments(OptimizationCommon):
    variables: list[SweepVariable] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def bounded_candidate_count(self) -> Self:
        names = [item.name for item in self.variables]
        if len(names) != len(set(names)):
            raise ValueError("Sweep variable names must be unique")
        count = 1
        for variable in self.variables:
            count *= len(variable.values)
        if count > self.max_evaluations:
            raise ValueError("Cartesian sweep exceeds max_evaluations")
        return self


class MinimizeArguments(OptimizationCommon):
    variables: list[ContinuousVariable] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def distinct_variables(self) -> Self:
        names = [item.name for item in self.variables]
        if len(names) != len(set(names)):
            raise ValueError("Continuous variable names must be unique")
        return self


class FFDBox(StrictModel):
    """Axis-aligned SU2 FFD box, with the eight corners in SU2's documented order."""

    tag: ParameterName = "DESIGN_BOX"
    corners_m: list[tuple[Finite, Finite, Finite]] = Field(min_length=8, max_length=8)
    degree: tuple[int, int, int]

    @model_validator(mode="after")
    def valid_box(self) -> Self:
        if any(value < 1 or value > 8 for value in self.degree):
            raise ValueError("Each FFD degree must be between 1 and 8")
        corners = self.corners_m
        lower = tuple(min(point[axis] for point in corners) for axis in range(3))
        upper = tuple(max(point[axis] for point in corners) for axis in range(3))
        expected = [
            (lower[0], lower[1], lower[2]),
            (upper[0], lower[1], lower[2]),
            (upper[0], upper[1], lower[2]),
            (lower[0], upper[1], lower[2]),
            (lower[0], lower[1], upper[2]),
            (upper[0], lower[1], upper[2]),
            (upper[0], upper[1], upper[2]),
            (lower[0], upper[1], upper[2]),
        ]
        if any(
            not all(
                math.isclose(a, b, rel_tol=0, abs_tol=1e-12)
                for a, b in zip(actual, want, strict=True)
            )
            for actual, want in zip(corners, expected, strict=True)
        ):
            raise ValueError("FFD corners must be a nondegenerate axis-aligned box in SU2 order")
        if any(lower[axis] == upper[axis] for axis in range(3)):
            raise ValueError("FFD box must have nonzero extent on all three axes")
        return self


class FFDVariable(StrictModel):
    name: ParameterName
    control_point: tuple[int, int, int]
    direction: tuple[Finite, Finite, Finite]
    lower_m: Finite
    upper_m: Finite
    initial_m: Finite

    @model_validator(mode="after")
    def valid_design_variable(self) -> Self:
        if any(index < 0 for index in self.control_point):
            raise ValueError("FFD control-point indices cannot be negative")
        magnitude = math.sqrt(sum(component * component for component in self.direction))
        if not math.isclose(magnitude, 1.0, rel_tol=0, abs_tol=1e-9):
            raise ValueError("FFD displacement direction must be a unit vector")
        if self.lower_m >= self.upper_m:
            raise ValueError("FFD lower bound must be below the upper bound")
        if not self.lower_m <= self.initial_m <= self.upper_m:
            raise ValueError("FFD initial displacement must be inside its bounds")
        return self


class AdjointArguments(OptimizationCommon):
    """SU2 coefficient-adjoint shape optimization on steady laminar internal flow."""

    constraints: list[ResponseConstraint] = Field(default_factory=list, max_length=12)
    ffd_box: FFDBox
    variables: list[FFDVariable] = Field(min_length=1, max_length=8)
    mesh_refinement_relative_tolerance: Finite = Field(default=0.05, gt=0, lt=1)

    @model_validator(mode="after")
    def qualified_adjoint_scope(self) -> Self:
        if self.analysis.name != "analysis.fluid_internal":
            raise ValueError("SU2 adjoint requires the internal-fluid analysis operation")
        if self.objective.quantity not in SU2_ADJOINT_COEFFICIENTS:
            raise ValueError(
                "SU2 adjoint objective must be a supported force or moment coefficient: "
                f"{', '.join(sorted(SU2_ADJOINT_COEFFICIENTS))}"
            )
        for constraint in self.constraints:
            if constraint.quantity not in SU2_ADJOINT_COEFFICIENTS:
                raise ValueError(
                    f"SU2 adjoint constraint {constraint.quantity!r} must be a supported "
                    "force or moment coefficient"
                )
            if constraint.unit != "1":
                raise ValueError(
                    f"SU2 coefficient constraint {constraint.quantity!r} requires unit '1'"
                )
        names = [variable.name for variable in self.variables]
        if len(names) != len(set(names)):
            raise ValueError("FFD variable names must be unique")
        if len({variable.control_point for variable in self.variables}) != len(self.variables):
            raise ValueError("Each FFD variable must control a distinct control point")
        if any(
            any(
                index > degree
                for index, degree in zip(variable.control_point, self.ffd_box.degree, strict=True)
            )
            for variable in self.variables
        ):
            raise ValueError("FFD control-point index exceeds the declared box degree")
        return self


class TopologyArguments(StrictModel):
    """Library-backed 3D SIMP topology optimization for linear isotropic statics."""

    object_id: str = Field(min_length=1)
    analysis: AnalysisCase
    volume_fraction: Finite = Field(default=0.3, gt=0.05, lt=0.95)
    voxel_size_mm: Finite = Field(gt=0, le=1000)
    filter_radius_elements: Finite = Field(default=2.0, ge=1, le=8)
    iso_density: Finite = Field(default=0.5, gt=0, lt=1)
    max_iterations: int = Field(default=80, ge=2, le=200)
    relative_tolerance: Finite = Field(default=1e-3, gt=0, lt=0.1)

    @model_validator(mode="after")
    def structural_analysis_only(self) -> Self:
        if self.analysis.name != "analysis.structural":
            raise ValueError("SIMP topology optimization requires analysis.structural")
        return self
