"""Revision-owned project metadata and explicit viewer selection values."""

import math
from typing import Annotated, Literal, Self

from pydantic import Field, field_validator, model_validator

from design_engine.contracts import StrictModel

Name = Annotated[str, Field(min_length=1, max_length=120, pattern=r"\S")]
Color = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]


class ObjectMetadata(StrictModel):
    name: Name | None = None
    parent_id: str | None = None
    color: Color | None = None


class GroupArguments(StrictModel):
    name: Name
    parent_id: str | None = None


class ConfigureObjectArguments(ObjectMetadata):
    object_id: str


class AppearanceArguments(StrictModel):
    object_ids: list[str] = Field(min_length=1, max_length=64)
    color: Color | None


class RigidPlacement(StrictModel):
    translation_mm: tuple[float, float, float] = (0, 0, 0)
    quaternion_xyzw: tuple[float, float, float, float] = (0, 0, 0, 1)

    @model_validator(mode="after")
    def valid(self) -> Self:
        if not all(math.isfinite(v) for v in (*self.translation_mm, *self.quaternion_xyzw)):
            raise ValueError("Placement must be finite")
        if max(abs(v) for v in self.translation_mm) > 10000:
            raise ValueError("Translation exceeds the qualified 10000 mm extent")
        if not math.isclose(sum(v * v for v in self.quaternion_xyzw), 1, abs_tol=1e-8):
            raise ValueError("Quaternion must be normalized")
        return self


class InstanceArguments(StrictModel):
    object_id: str
    name: Name
    parent_id: str | None = None
    placement: RigidPlacement = Field(default_factory=RigidPlacement)


class PlaceInstanceArguments(StrictModel):
    object_id: str
    placement: RigidPlacement


class ObjectReferenceArguments(StrictModel):
    object_id: str


class ViewerSelection(StrictModel):
    workspace_id: str
    revision_id: str
    object_ids: list[str] = Field(max_length=64)

    @field_validator("object_ids")
    @classmethod
    def unique(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("Selection IDs must be unique")
        return value


class SelectionGuard(StrictModel):
    token: str
    scope: Literal["instance", "definition"] = "instance"
