"""Revision-pinned inspection contracts; native data stays inside workers."""

import math
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from design_engine.contracts import StrictModel

Coordinate = Annotated[float, Field(ge=-100000, le=100000, allow_inf_nan=False)]
Vector = tuple[Coordinate, Coordinate, Coordinate]
Color = tuple[
    Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)],
    Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)],
    Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)],
]


class Plane(StrictModel):
    origin: Vector
    normal: Vector

    @model_validator(mode="after")
    def nonzero_normal(self) -> Self:
        if math.hypot(*self.normal) < 1e-12:
            raise ValueError("Plane normal must be nonzero")
        return self


class InspectionScene(StrictModel):
    object_ids: list[str] = Field(min_length=1, max_length=64)
    linear_deflection: float = Field(default=0.05, gt=0, le=1, allow_inf_nan=False)
    angular_deflection: float = Field(default=0.1, gt=0, le=0.5, allow_inf_nan=False)
    unit: Literal["mm"]

    @model_validator(mode="after")
    def unique_objects(self) -> Self:
        if len(set(self.object_ids)) != len(self.object_ids):
            raise ValueError("object_ids must be distinct")
        return self


class SectionArguments(InspectionScene):
    plane: Plane


class SnapshotArguments(InspectionScene):
    position: Vector
    focal_point: Vector
    view_up: Vector = (0, 0, 1)
    parallel_scale: float = Field(gt=0, le=100000, allow_inf_nan=False)
    width: int = Field(default=800, ge=64, le=2048)
    height: int = Field(default=600, ge=64, le=2048)
    opacity: float = Field(default=1, gt=0, le=1, allow_inf_nan=False)
    color: Color = (0.72, 0.8, 0.9)
    background: Color = (0.06, 0.1, 0.14)
    clip_plane: Plane | None = None
    show_edges: bool = False

    @model_validator(mode="after")
    def valid_camera(self) -> Self:
        direction = [b - a for a, b in zip(self.position, self.focal_point, strict=True)]
        cross = [
            direction[(i + 1) % 3] * self.view_up[(i + 2) % 3]
            - direction[(i + 2) % 3] * self.view_up[(i + 1) % 3]
            for i in range(3)
        ]
        if math.hypot(*direction) < 1e-9 or math.hypot(*cross) < 1e-9:
            raise ValueError(
                "Camera needs distinct position/focal point and a nonparallel up vector"
            )
        return self


class ResultSnapshotArguments(SnapshotArguments):
    analysis_execution_id: str
    field: Literal[
        "DISP",
        "STRESS",
        "TOSTRAIN",
        "FORC",
        "NDTEMP",
        "FLUX",
        "RFL",
        "ERROR",
        "Pressure",
        "Velocity",
    ]
    component: int = Field(default=0, ge=0, le=5)

    @model_validator(mode="after")
    def single_analyzed_object(self) -> Self:
        if len(self.object_ids) != 1:
            raise ValueError("Result snapshots require exactly one analyzed object")
        return self


class ResultOverlayArguments(StrictModel):
    object_ids: list[str] = Field(min_length=1, max_length=1)
    unit: Literal["mm"]
    analysis_execution_id: str = Field(min_length=1, max_length=200)
    field: Literal[
        "DISP",
        "STRESS",
        "TOSTRAIN",
        "FORC",
        "NDTEMP",
        "FLUX",
        "RFL",
        "ERROR",
        "Pressure",
        "Velocity",
    ]
    component: int = Field(default=0, ge=0, le=5)


class ClearanceArguments(StrictModel):
    target_id: str = Field(min_length=1)
    tool_id: str = Field(min_length=1)
    unit: Literal["mm"]

    @model_validator(mode="after")
    def distinct_objects(self) -> Self:
        if self.target_id == self.tool_id:
            raise ValueError("Clearance requires distinct objects")
        return self


class AssemblyInterferenceArguments(StrictModel):
    minimum_clearance: float = Field(default=0, ge=0, le=1000, allow_inf_nan=False)
    unit: Literal["mm"]


class InspectionOperation(StrictModel):
    id: str = Field(min_length=1, max_length=80)
    name: Literal[
        "inspection.cad_clearance",
        "inspection.assembly_interference",
        "inspection.assembly_motion",
        "inspection.section",
        "inspection.snapshot",
        "inspection.result_snapshot",
        "inspection.result_overlay",
    ]
    version: Literal[1] = 1
    arguments: dict[str, object]


class InspectRequest(StrictModel):
    workspace_id: str
    source_revision: str
    idempotency_key: str = Field(min_length=1, max_length=200)
    operation: InspectionOperation
