"""Typed contracts for closed mesh and OpenVDB level-set modeling."""

import math
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from design_engine.contracts import StrictModel

LengthMm = Annotated[float, Field(gt=0, le=10000, allow_inf_nan=False)]
GridSizeMm = Annotated[float, Field(gt=0, le=1000, allow_inf_nan=False)]


class MeshBooleanArguments(StrictModel):
    backend: Literal["manifold3d"] = "manifold3d"
    target_id: str = Field(min_length=1)
    tool_id: str = Field(min_length=1)
    mode: Literal["union", "difference", "intersection"]

    @model_validator(mode="after")
    def distinct_operands(self) -> Self:
        if self.target_id == self.tool_id:
            raise ValueError("target_id and tool_id must identify distinct objects")
        return self


class FieldSphereArguments(StrictModel):
    backend: Literal["openvdb"] = "openvdb"
    radius: LengthMm
    center: tuple[
        Annotated[float, Field(ge=-10000, le=10000, allow_inf_nan=False)],
        Annotated[float, Field(ge=-10000, le=10000, allow_inf_nan=False)],
        Annotated[float, Field(ge=-10000, le=10000, allow_inf_nan=False)],
    ] = (0, 0, 0)
    voxel_size: GridSizeMm
    half_width_voxels: int = Field(default=3, ge=3, le=32)
    unit: Literal["mm"]

    @model_validator(mode="after")
    def respect_voxel_budget(self) -> Self:
        side = 2 * self.radius / self.voxel_size + 2 * self.half_width_voxels + 1
        if side**3 > 1_000_000:
            raise ValueError("Sphere field exceeds the one million voxel evaluation limit")
        if max(abs(value) for value in self.center) / self.voxel_size > 2_147_483_000:
            raise ValueError("Sphere center exceeds OpenVDB's supported index-coordinate range")
        return self


class FieldFromMeshArguments(StrictModel):
    backend: Literal["openvdb"] = "openvdb"
    object_id: str = Field(min_length=1)
    voxel_size: GridSizeMm
    half_width_voxels: int = Field(default=3, ge=3, le=8)
    unit: Literal["mm"]


class FieldBooleanArguments(StrictModel):
    backend: Literal["openvdb"] = "openvdb"
    target_id: str = Field(min_length=1)
    tool_id: str = Field(min_length=1)
    mode: Literal["union", "difference", "intersection", "smooth_union"]
    sharpness_per_mm: Annotated[float, Field(gt=0, le=10, allow_inf_nan=False)] | None = Field(
        default=None,
        description="Exponential soft-min sharpness k in inverse millimeters; only for smooth_union.",
    )
    unit: Literal["mm"]

    @model_validator(mode="after")
    def validate_operands_and_blend(self) -> Self:
        if self.target_id == self.tool_id:
            raise ValueError("target_id and tool_id must identify distinct objects")
        if (self.mode == "smooth_union") != (self.sharpness_per_mm is not None):
            raise ValueError("smooth_union requires sharpness_per_mm; other modes forbid it")
        return self


class FieldToMeshArguments(StrictModel):
    backend: Literal["openvdb"] = "openvdb"
    object_id: str = Field(min_length=1)
    adaptivity: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)] = 0


class FieldLatticeArguments(StrictModel):
    backend: Literal["openvdb"] = "openvdb"
    family: Literal["gyroid", "schwarz_p", "schwarz_d"]
    size: tuple[LengthMm, LengthMm, LengthMm]
    cell_size: Annotated[float, Field(gt=0, le=10000, allow_inf_nan=False)]
    voxel_size: GridSizeMm
    surface_threshold: Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)]
    density_gradient: tuple[
        Annotated[float, Field(ge=-0.5, le=0.5, allow_inf_nan=False)],
        Annotated[float, Field(ge=-0.5, le=0.5, allow_inf_nan=False)],
        Annotated[float, Field(ge=-0.5, le=0.5, allow_inf_nan=False)],
    ] = (0, 0, 0)
    orientation_deg: tuple[
        Annotated[float, Field(ge=-360, le=360, allow_inf_nan=False)],
        Annotated[float, Field(ge=-360, le=360, allow_inf_nan=False)],
        Annotated[float, Field(ge=-360, le=360, allow_inf_nan=False)],
    ] = (0, 0, 0)
    unit: Literal["mm"]

    @model_validator(mode="after")
    def respect_resolution_and_voxel_budget(self) -> Self:
        if self.voxel_size > self.cell_size / 4:
            raise ValueError("Lattice voxel_size must be at most one quarter of cell_size")
        total_gradient = sum(abs(value) for value in self.density_gradient) / 2
        if self.surface_threshold - total_gradient <= 0:
            raise ValueError("Lattice density gradient makes the implicit threshold nonpositive")
        if self.surface_threshold + total_gradient >= 1:
            raise ValueError("Lattice density gradient makes the implicit threshold at least one")
        dimensions = [math.ceil(value / self.voxel_size) + 1 for value in self.size]
        if math.prod(dimensions) > 1_000_000:
            raise ValueError("Lattice exceeds the one million voxel evaluation limit")
        return self


class FieldReinitializeArguments(StrictModel):
    backend: Literal["openvdb"] = "openvdb"
    object_id: str = Field(min_length=1)
    voxel_size: GridSizeMm
    half_width_voxels: int = Field(default=5, ge=3, le=32)
    unit: Literal["mm"]


class FieldOffsetArguments(StrictModel):
    backend: Literal["openvdb"] = "openvdb"
    object_id: str = Field(min_length=1)
    distance: float = Field(ge=-1000, le=1000, allow_inf_nan=False)
    unit: Literal["mm"]


class MeshImportArguments(StrictModel):
    backend: Literal["manifold3d"] = "manifold3d"
    format: Literal["stl", "obj", "ply", "glb"]
    data_base64: str | None = Field(default=None, min_length=1, max_length=22369624)
    source_artifact_id: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def one_source(self) -> Self:
        if (self.data_base64 is None) == (self.source_artifact_id is None):
            raise ValueError("Provide exactly one of data_base64 or source_artifact_id")
        return self

    source_unit: Literal["mm", "m"]
    source_up_axis: Literal["Y", "Z"]


class CadToMeshArguments(StrictModel):
    backend: Literal["opencascade"] = "opencascade"
    object_id: str = Field(min_length=1)
    linear_deflection: float = Field(gt=0, le=1, allow_inf_nan=False)
    angular_deflection: float = Field(default=0.1, gt=0, le=0.5, allow_inf_nan=False)
    unit: Literal["mm"]


class CalibratedLatticeArguments(StrictModel):
    backend: Literal["openvdb"] = "openvdb"
    family: Literal["gyroid", "schwarz_p", "schwarz_d"]
    size: tuple[LengthMm, LengthMm, LengthMm]
    cell_size: LengthMm
    voxel_size: GridSizeMm
    wall_thickness: LengthMm | None = None
    relative_density: float | None = Field(default=None, ge=0.1, le=0.8, allow_inf_nan=False)
    relative_density_gradient: tuple[
        Annotated[float, Field(ge=-0.2, le=0.2, allow_inf_nan=False)],
        Annotated[float, Field(ge=-0.2, le=0.2, allow_inf_nan=False)],
        Annotated[float, Field(ge=-0.2, le=0.2, allow_inf_nan=False)],
    ] = (0, 0, 0)
    density_tolerance: float = Field(default=0.05, ge=0.01, le=0.05, allow_inf_nan=False)
    orientation_deg: tuple[float, float, float] = (0, 0, 0)
    unit: Literal["mm"]

    @model_validator(mode="after")
    def physical_resolution(self) -> Self:
        if (self.wall_thickness is None) == (self.relative_density is None):
            raise ValueError("Provide exactly one of wall_thickness or relative_density")
        if any(not math.isfinite(x) or abs(x) > 360 for x in self.orientation_deg):
            raise ValueError("orientation_deg must be finite and within 360 degrees")
        if self.voxel_size > self.cell_size / 12:
            raise ValueError("Physical lattices require at least twelve voxels per cell")
        if self.wall_thickness is not None and not (
            4 * self.voxel_size <= self.wall_thickness <= self.cell_size / 4
        ):
            raise ValueError(
                "wall_thickness must span at least four voxels and at most one quarter of a cell"
            )
        gradient = self.relative_density_gradient
        amplitude = sum(abs(value) for value in gradient)
        density = self.relative_density
        if amplitude:
            if density is None:
                raise ValueError("relative_density_gradient requires relative_density calibration")
            if density - amplitude < 0.1:
                raise ValueError("Local density gradient falls below the calibrated 0.1 limit")
            if density + amplitude > 0.8:
                raise ValueError("Local density gradient exceeds the calibrated 0.8 limit")
        if any(
            value != 0 and self.size[index] < 3 * self.cell_size
            for index, value in enumerate(gradient)
        ):
            raise ValueError("A graded axis requires at least three complete lattice cells")
        pad = math.ceil(self.cell_size / (2 * self.voxel_size))
        half_width = max(4, math.ceil(self.cell_size / (2 * self.voxel_size)))
        if (
            math.prod(
                math.ceil(x / self.voxel_size) + 1 + 2 * pad + 2 * half_width + 3 for x in self.size
            )
            > 1_000_000
        ):
            raise ValueError("Lattice and distance band exceed one million reinitialization voxels")
        return self


class MeshToCadArguments(StrictModel):
    """Acceptance limits for sewing a closed mesh into a faceted STEP solid."""

    backend: Literal["opencascade"] = "opencascade"
    object_id: str = Field(min_length=1)
    maximum_relative_volume_error: float = Field(default=0.01, ge=0, le=0.05, allow_inf_nan=False)
    maximum_bounds_error_mm: float = Field(default=0.05, gt=0, le=1, allow_inf_nan=False)
    unit: Literal["mm"]
