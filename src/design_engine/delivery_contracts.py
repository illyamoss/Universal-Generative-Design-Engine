"""Versioned manufacturing profiles and revision-pinned engineering exports."""

from typing import Annotated, Literal

from pydantic import Field

from design_engine.assembly_contracts import RigidFrame
from design_engine.contracts import StrictModel
from design_engine.inspection_contracts import InspectionScene

Dimension = Annotated[float, Field(gt=0, le=100000, allow_inf_nan=False)]


class ManufacturingProfile(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    version: str = Field(min_length=1, max_length=40)
    process: Literal["fdm"]
    material: str = Field(min_length=1, max_length=100)
    build_volume: tuple[Dimension, Dimension, Dimension]
    pose: RigidFrame = Field(default_factory=RigidFrame)
    maximum_overhang_deg: float = Field(default=45, ge=0, le=90, allow_inf_nan=False)
    contact_tolerance: float = Field(default=0.01, gt=0, le=1, allow_inf_nan=False)
    minimum_wall: Dimension | None = None
    require_tool_access: bool = False
    unit: Literal["mm"]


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
