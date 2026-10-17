"""Typed requests for OpenMDAO-backed parameter studies."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from design_engine.contracts import StrictModel

Finite = Annotated[float, Field(allow_inf_nan=False)]
ParameterName = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")]
MAX_OPTIMIZATION_EVALUATIONS = 24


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


class AdjointArguments(MinimizeArguments):
    """Same request shape as a gradient study; the route remains fail-closed."""
