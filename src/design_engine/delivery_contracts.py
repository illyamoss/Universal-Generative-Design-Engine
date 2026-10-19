"""Versioned manufacturing profiles and revision-pinned engineering exports."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from design_engine.assembly_contracts import RigidFrame
from design_engine.contracts import StrictModel
from design_engine.inspection_contracts import InspectionScene

Dimension = Annotated[float, Field(gt=0, le=100000, allow_inf_nan=False)]
AxisComponent = Annotated[float, Field(ge=-1, le=1, allow_inf_nan=False)]
ToolAxis = tuple[AxisComponent, AxisComponent, AxisComponent]
MAX_MANUFACTURING_RAY_TESTS = 250_000


class ManufacturingProfile(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    version: str = Field(min_length=1, max_length=40)
    process: Literal["fdm", "sla", "sls", "metal_powder_bed", "cnc_milling"]
    material: str = Field(min_length=1, max_length=100)
    build_volume: tuple[Dimension, Dimension, Dimension]
    pose: RigidFrame = Field(default_factory=RigidFrame)
    maximum_overhang_deg: float | None = Field(default=None, ge=0, le=90, allow_inf_nan=False)
    contact_tolerance: float = Field(default=0.01, gt=0, le=1, allow_inf_nan=False)
    minimum_wall: Dimension | None = None
    sampling_limit: int = Field(default=2048, ge=16, le=100000)
    require_tool_access: bool = False
    tool_diameter_mm: Dimension | None = None
    tool_access_length_mm: Dimension | None = None
    tool_axes: list[ToolAxis] = Field(default_factory=list, max_length=24)
    tool_circumferential_samples: int = Field(default=8, ge=4, le=24)
    unit: Literal["mm"]

    @model_validator(mode="after")
    def process_requirements(self) -> Self:
        if self.process == "fdm" and self.maximum_overhang_deg is None:
            self.maximum_overhang_deg = 45
        if self.process in {"sla", "sls", "metal_powder_bed"} and self.maximum_overhang_deg is None:
            raise ValueError("Additive process profiles require an explicit overhang limit")
        if self.process == "cnc_milling":
            if self.maximum_overhang_deg is not None:
                raise ValueError("CNC milling profiles do not use an additive overhang angle")
            if (
                self.tool_diameter_mm is None
                or self.tool_access_length_mm is None
                or not self.tool_axes
            ):
                raise ValueError(
                    "CNC milling requires a tool diameter, access length and at least one tool axis"
                )
            for axis in self.tool_axes:
                if abs(sum(component**2 for component in axis) - 1) > 1e-9:
                    raise ValueError("Each CNC tool axis must be a unit vector")
            if len(set(self.tool_axes)) != len(self.tool_axes):
                raise ValueError("CNC tool axes must be distinct")
            if (
                self.sampling_limit
                * len(self.tool_axes)
                * 2
                * (2 * self.tool_circumferential_samples + 1)
                > MAX_MANUFACTURING_RAY_TESTS
            ):
                raise ValueError(
                    f"CNC sampling settings exceed the {MAX_MANUFACTURING_RAY_TESTS}-ray evaluation budget"
                )
            self.require_tool_access = True
        elif (
            self.tool_diameter_mm is not None
            or self.tool_access_length_mm is not None
            or self.tool_axes
            or self.require_tool_access
        ):
            raise ValueError("Tool-access settings require the CNC milling process")
        return self


class ManufacturingArguments(InspectionScene):
    profile: ManufacturingProfile


class ExportArguments(InspectionScene):
    format: Literal["stl", "3mf", "glb", "step", "hybrid"]


class DeliveryOperation(StrictModel):
    id: str = Field(min_length=1, max_length=80)
    name: Literal["manufacturing.check", "artifact.export"]
    version: Literal[1] = 1
    arguments: dict[str, object]


class DeliveryRequest(StrictModel):
    workspace_id: str
    source_revision: str
    idempotency_key: str = Field(min_length=1, max_length=200)
    operation: DeliveryOperation
