"""Narrow public contracts for the first implemented slice."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LengthVector(StrictModel):
    value: tuple[float, float, float]
    unit: Literal["mm"]

    @field_validator("value")
    @classmethod
    def positive_finite(cls, values: tuple[float, float, float]) -> tuple[float, float, float]:
        import math

        if any(not math.isfinite(item) or item <= 0 or item > 10000 for item in values):
            raise ValueError("each dimension must be finite and in (0, 10000] mm")
        return values


class BoxArguments(StrictModel):
    backend: Literal["manifold3d"] = "manifold3d"
    size: LengthVector


class CadBoxArguments(StrictModel):
    backend: Literal["opencascade"] = "opencascade"
    size: LengthVector


class CadSphereArguments(StrictModel):
    backend: Literal["opencascade"] = "opencascade"
    radius: float = Field(gt=0, le=5000, allow_inf_nan=False)
    unit: Literal["mm"]


class CadCylinderArguments(StrictModel):
    backend: Literal["opencascade"] = "opencascade"
    radius: float = Field(gt=0, le=5000, allow_inf_nan=False)
    height: float = Field(gt=0, le=10000, allow_inf_nan=False)
    unit: Literal["mm"]


class SphereArguments(StrictModel):
    backend: Literal["manifold3d"] = "manifold3d"
    radius: float = Field(gt=0, le=5000, allow_inf_nan=False)
    unit: Literal["mm"]


class CylinderArguments(StrictModel):
    backend: Literal["manifold3d"] = "manifold3d"
    radius: float = Field(gt=0, le=5000, allow_inf_nan=False)
    height: float = Field(gt=0, le=10000, allow_inf_nan=False)
    unit: Literal["mm"]


class SetWidthArguments(StrictModel):
    object_id: str
    width: float = Field(gt=0, le=10000, allow_inf_nan=False)
    unit: Literal["mm"]


class Operation(StrictModel):
    id: str = Field(min_length=1, max_length=80)
    name: Literal[
        "geometry.box",
        "geometry.cad_box",
        "geometry.cad_sphere",
        "geometry.cad_cylinder",
        "geometry.sphere",
        "geometry.cylinder",
        "document.set_width",
    ]
    version: Literal[1]
    arguments: dict[str, object]


class ExecuteRequest(StrictModel):
    workspace_id: str
    source_revision: str
    target_pointer: Literal["main"]
    expected_revision: str
    idempotency_key: str = Field(min_length=1, max_length=200)
    operations: list[Operation] = Field(min_length=1, max_length=1)


class CreateWorkspaceRequest(StrictModel):
    idempotency_key: str = Field(min_length=1, max_length=200)
