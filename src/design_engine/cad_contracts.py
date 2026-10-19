"""Bounded public inputs for native advanced solid features."""

from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, field_validator, model_validator

from design_engine.contracts import (
    AxisCoordinate,
    ProfileCoordinate,
    RotationAngle,
    StrictModel,
    TranslationCoordinate,
    TranslationVector,
)


def integer_value(value: object) -> object:
    """Unit evaluation produces floats; retain exact integer-valued counts only."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


Integer = Annotated[int, BeforeValidator(integer_value), Field(strict=True)]
PositiveLength = Annotated[float, Field(gt=0, le=5000, allow_inf_nan=False)]
SignedLength = Annotated[float, Field(ge=-5000, le=5000, allow_inf_nan=False)]
Direction = tuple[AxisCoordinate, AxisCoordinate, AxisCoordinate]
Point = tuple[ProfileCoordinate, ProfileCoordinate, ProfileCoordinate]


class CadCreation(StrictModel):
    backend: Literal["opencascade"] = "opencascade"
    unit: Literal["mm"]


class CadModification(StrictModel):
    backend: Literal["opencascade"] = "opencascade"
    object_id: str = Field(min_length=1)


class CadConeArguments(CadCreation):
    bottom_radius: Annotated[float, Field(ge=0, le=5000, allow_inf_nan=False)]
    top_radius: Annotated[float, Field(ge=0, le=5000, allow_inf_nan=False)]
    height: PositiveLength

    @model_validator(mode="after")
    def different_radii(self) -> Self:
        if abs(self.bottom_radius - self.top_radius) <= 1e-6:
            raise ValueError("cone radii must differ by more than 1e-6 mm; use cylinder otherwise")
        return self


class CadTorusArguments(CadCreation):
    major_radius: PositiveLength
    minor_radius: PositiveLength

    @model_validator(mode="after")
    def ring_torus(self) -> Self:
        if self.major_radius - self.minor_radius <= 1e-6:
            raise ValueError("major radius must exceed minor radius by more than 1e-6 mm")
        return self


class CadSweepArguments(CadCreation):
    profile: list[tuple[ProfileCoordinate, ProfileCoordinate]] | None = Field(
        default=None, min_length=3, max_length=64
    )
    profile_radius: PositiveLength | None = None
    path: list[Point] = Field(min_length=2, max_length=64)
    curve: Literal["polyline", "spline", "arc"]
    profile_x: Direction
    trihedron: Literal["corrected_frenet", "frenet"]
    transition: Literal["right", "round"]

    @model_validator(mode="after")
    def distinct_points(self) -> Self:
        if (self.profile is None) == (self.profile_radius is None):
            raise ValueError("Provide exactly one of profile or profile_radius")
        if (self.profile is not None and len(set(self.profile)) != len(self.profile)) or len(
            set(self.path)
        ) != len(self.path):
            raise ValueError("profile and open path must have unique points")
        if self.curve == "arc" and len(self.path) != 3:
            raise ValueError("arc path requires exactly three points")
        if max(abs(v) for v in self.profile_x) < 1e-6:
            raise ValueError("profile_x must be nonzero")
        return self


class GeometricSelection(StrictModel):
    center: tuple[TranslationCoordinate, TranslationCoordinate, TranslationCoordinate] | None = None
    tolerance: PositiveLength = 1e-5
    expected_count: Annotated[Integer, Field(ge=1, le=128)]
    unit: Literal["mm"] = "mm"


class CadFilletArguments(CadModification):
    edges: list[GeometricSelection] = Field(min_length=1, max_length=32)
    radius: PositiveLength
    unit: Literal["mm"]


class CadChamferArguments(CadModification):
    edges: list[GeometricSelection] = Field(min_length=1, max_length=32)
    distance: PositiveLength
    unit: Literal["mm"]


class CadShellArguments(CadModification):
    faces: list[GeometricSelection] = Field(min_length=1, max_length=32)
    thickness: SignedLength
    unit: Literal["mm"]

    @field_validator("thickness")
    @classmethod
    def nonzero(cls, value: float) -> float:
        if abs(value) <= 1e-6:
            raise ValueError("thickness magnitude must exceed 1e-6 mm")
        return value


class CadOffsetArguments(CadModification):
    distance: SignedLength
    join: Literal["intersection", "arc"]
    unit: Literal["mm"]

    @field_validator("distance")
    @classmethod
    def nonzero(cls, value: float) -> float:
        if abs(value) <= 1e-6:
            raise ValueError("distance magnitude must exceed 1e-6 mm")
        return value


class CadLinearArrayArguments(CadModification):
    step: TranslationVector
    count: Annotated[Integer, Field(ge=2, le=32)]

    @model_validator(mode="after")
    def nonzero_step(self) -> Self:
        if max(abs(v) for v in self.step.value) <= 1e-6:
            raise ValueError("array step must be nonzero")
        return self


class CadCircularArrayArguments(CadModification):
    axis: Direction
    pivot: TranslationVector
    step_angle: RotationAngle
    count: Annotated[Integer, Field(ge=2, le=32)]

    @model_validator(mode="after")
    def nonzero_axis_angle(self) -> Self:
        if max(abs(v) for v in self.axis) < 1e-6 or abs(self.step_angle.value) <= 1e-6:
            raise ValueError("axis and step angle must be nonzero")
        return self


class CadPlane(StrictModel):
    origin: TranslationVector
    normal: Direction

    @field_validator("normal")
    @classmethod
    def nonzero(cls, value: Direction) -> Direction:
        if max(abs(v) for v in value) < 1e-6:
            raise ValueError("plane normal must be nonzero")
        return value


class CadMirrorArguments(CadModification):
    plane: CadPlane


class CadSplitArguments(CadModification):
    plane: CadPlane


class CadTrimArguments(CadSplitArguments):
    side: Literal["positive", "negative"]


class CadSewArguments(CadModification):
    pass
