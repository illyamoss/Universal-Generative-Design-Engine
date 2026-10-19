"""Narrow public contracts for the first implemented slice."""

import builtins
from itertools import pairwise
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_BATCH_OPERATIONS = 16
MAX_WORKSPACE_POINTERS = 16
MAX_WORKSPACE_OBJECTS = 64
MAX_DESIGN_PARAMETERS = 64
PARAMETRIC_REBUILD_TIMEOUT_SECONDS = 300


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


ProfileCoordinate = Annotated[float, Field(ge=-5000, le=5000, allow_inf_nan=False)]


class CadExtrudeArguments(StrictModel):
    backend: Literal["opencascade"] = "opencascade"
    profile: list[tuple[ProfileCoordinate, ProfileCoordinate]] = Field(min_length=3, max_length=128)
    height: float = Field(gt=0, le=10000, allow_inf_nan=False)
    unit: Literal["mm"]

    @field_validator("profile")
    @classmethod
    def unique_vertices(cls, vertices: list[tuple[float, float]]) -> list[tuple[float, float]]:
        if len(set(vertices)) != len(vertices):
            raise ValueError("profile vertices must be unique; closure is implicit")
        return vertices


class LoftSection(StrictModel):
    z: ProfileCoordinate
    profile: list[tuple[ProfileCoordinate, ProfileCoordinate]] = Field(min_length=3, max_length=64)

    @field_validator("profile")
    @classmethod
    def unique_vertices(cls, vertices: list[tuple[float, float]]) -> list[tuple[float, float]]:
        if len(set(vertices)) != len(vertices):
            raise ValueError("profile vertices must be unique; closure is implicit")
        return vertices


class CadLoftArguments(StrictModel):
    backend: Literal["opencascade"] = "opencascade"
    sections: list[LoftSection] = Field(
        min_length=2,
        max_length=16,
        description="Closed XY polygon sections on increasing world Z planes; native seam/orientation matching.",
    )
    mode: Literal["ruled", "smooth"]
    unit: Literal["mm"]

    @field_validator("sections")
    @classmethod
    def compatible_sections(cls, sections: list[LoftSection]) -> list[LoftSection]:
        if len({len(section.profile) for section in sections}) != 1:
            raise ValueError("loft sections must have the same vertex count")
        if any(b.z - a.z <= 1e-6 for a, b in pairwise(sections)):
            raise ValueError("section Z must increase by more than 1e-6 mm")
        return sections


class RevolutionAngle(StrictModel):
    value: float = Field(gt=0, le=360, allow_inf_nan=False)
    unit: Literal["deg"]


RadiusCoordinate = Annotated[float, Field(ge=0, le=5000, allow_inf_nan=False)]


class CadRevolveArguments(StrictModel):
    backend: Literal["opencascade"] = "opencascade"
    profile: list[tuple[RadiusCoordinate, ProfileCoordinate]] = Field(
        min_length=3,
        max_length=128,
        description="Implicitly closed (radius, z) polygon in millimeters in world XZ (Y=0).",
    )
    angle: RevolutionAngle = Field(
        description="Positive right-hand turn about world +Z; 360 is a full turn."
    )
    unit: Literal["mm"]

    @field_validator("profile")
    @classmethod
    def valid_vertices(cls, vertices: list[tuple[float, float]]) -> list[tuple[float, float]]:
        if len(set(vertices)) != len(vertices):
            raise ValueError("profile vertices must be unique; closure is implicit")
        if not any(radius > 0 for radius, _ in vertices):
            raise ValueError("profile must contain a positive radius")
        return vertices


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


TranslationCoordinate = Annotated[float, Field(ge=-10000, le=10000, allow_inf_nan=False)]


class TranslationVector(StrictModel):
    value: tuple[TranslationCoordinate, TranslationCoordinate, TranslationCoordinate]
    unit: Literal["mm"]


class CadTranslateArguments(StrictModel):
    backend: Literal["opencascade"] = "opencascade"
    object_id: str = Field(min_length=1)
    translation: TranslationVector


AxisCoordinate = Annotated[float, Field(ge=-1, le=1, allow_inf_nan=False)]


class RotationAngle(StrictModel):
    value: float = Field(ge=-360, le=360, allow_inf_nan=False)
    unit: Literal["deg"]


class CadRotateArguments(StrictModel):
    backend: Literal["opencascade"] = "opencascade"
    object_id: str = Field(min_length=1)
    axis: tuple[AxisCoordinate, AxisCoordinate, AxisCoordinate]
    pivot: TranslationVector
    angle: RotationAngle

    @field_validator("axis")
    @classmethod
    def nonzero_axis(cls, axis: tuple[float, float, float]) -> tuple[float, float, float]:
        if max(abs(value) for value in axis) < 1e-6:
            raise ValueError("axis must have a component with magnitude at least 1e-6")
        return axis


class CadBooleanArguments(StrictModel):
    backend: Literal["opencascade"] = "opencascade"
    target_id: str = Field(min_length=1)
    tool_id: str = Field(min_length=1)
    mode: Literal["union", "difference", "intersection"]

    @model_validator(mode="after")
    def distinct_operands(self) -> Self:
        if self.target_id == self.tool_id:
            raise ValueError("target_id and tool_id must identify distinct objects")
        return self


class ParameterDefinition(StrictModel):
    value: float | None = Field(default=None, ge=-1e9, le=1e9, allow_inf_nan=False)
    expression: str | None = Field(default=None, min_length=1, max_length=256)
    unit: Literal["mm", "deg", "1", "1/mm"]

    @model_validator(mode="after")
    def one_definition(self) -> Self:
        if (self.value is None) == (self.expression is None):
            raise ValueError("Provide exactly one of value or expression")
        return self


class SetParameterArguments(StrictModel):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
    definition: ParameterDefinition


PointerName = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")]


class ForkArguments(StrictModel):
    pointer: PointerName


class PromoteArguments(StrictModel):
    revision_id: str = Field(min_length=1)


class CompareRevisionsRequest(StrictModel):
    workspace_id: str
    left_revision: str
    right_revision: str
    object_ids: list[Annotated[str, Field(min_length=1)]] | None = Field(
        default=None, min_length=1, max_length=128
    )
    metrics: list[Literal["volume_mm3", "bounds_mm", "solid_count"]] = Field(
        default=["volume_mm3", "bounds_mm"], min_length=1, max_length=3
    )

    @model_validator(mode="after")
    def unique_selections(self) -> Self:
        if len(set(self.metrics)) != len(self.metrics):
            raise ValueError("metrics must be unique")
        if self.object_ids is not None and len(set(self.object_ids)) != len(self.object_ids):
            raise ValueError("object_ids must be unique")
        return self


class Operation(StrictModel):
    id: str = Field(min_length=1, max_length=80)
    name: Literal[
        "document.create_group",
        "document.configure_object",
        "document.create_instance",
        "document.place_instance",
        "document.detach_instance",
        "document.delete_object",
        "appearance.set",
        "revision.fork",
        "revision.promote",
        "geometry.box",
        "assembly.define",
        "assembly.configure",
        "geometry.cad_box",
        "geometry.cad_sphere",
        "geometry.cad_cylinder",
        "geometry.cad_extrude",
        "geometry.cad_revolve",
        "geometry.cad_loft",
        "geometry.cad_cone",
        "geometry.cad_torus",
        "geometry.cad_sweep",
        "geometry.cad_fillet",
        "geometry.cad_chamfer",
        "geometry.cad_shell",
        "geometry.cad_offset",
        "geometry.cad_linear_array",
        "geometry.cad_circular_array",
        "geometry.cad_mirror",
        "geometry.cad_split",
        "geometry.cad_trim",
        "geometry.cad_sew",
        "geometry.cad_translate",
        "geometry.cad_rotate",
        "geometry.cad_boolean",
        "geometry.sphere",
        "geometry.cylinder",
        "geometry.mesh_boolean",
        "geometry.mesh_import",
        "geometry.cad_import",
        "geometry.cad_to_mesh",
        "geometry.mesh_to_cad",
        "geometry.field_reinitialize",
        "geometry.field_offset",
        "geometry.field_lattice_calibrated",
        "geometry.field_sphere",
        "geometry.field_from_mesh",
        "geometry.field_boolean",
        "geometry.field_to_mesh",
        "geometry.field_lattice",
        "document.set_width",
        "document.set_parameter",
    ]
    version: Literal[1]
    arguments: dict[str, builtins.object]
    object: dict[str, builtins.object] | None = Field(
        default=None, description="Object output metadata: name, parent_id and #RRGGBB color"
    )


class ExecuteRequest(StrictModel):
    workspace_id: str
    source_revision: str
    target_pointer: PointerName
    expected_revision: str
    idempotency_key: str = Field(min_length=1, max_length=200)
    selection: dict[str, str] | None = Field(
        default=None, description="Frozen viewer token and scope: instance or definition"
    )
    operations: list[Operation] = Field(min_length=1, max_length=MAX_BATCH_OPERATIONS)


class CreateWorkspaceRequest(StrictModel):
    idempotency_key: str = Field(min_length=1, max_length=200)
    name: str = Field(default="Untitled workspace", min_length=1, max_length=80)


class RenameWorkspaceRequest(StrictModel):
    name: str = Field(min_length=1, max_length=80)
