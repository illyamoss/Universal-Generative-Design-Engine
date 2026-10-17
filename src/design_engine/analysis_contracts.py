"""Explicit units and supported combinations for native engineering analyses."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from design_engine.contracts import StrictModel

Finite = Annotated[float, Field(allow_inf_nan=False)]
Positive = Annotated[float, Field(gt=0, allow_inf_nan=False)]
RegionName = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,39}$")]


class BoundaryRegion(StrictModel):
    name: RegionName
    axis: Literal["x", "y", "z"]
    coordinate_mm: Finite
    tolerance_mm: float = Field(default=0.001, ge=0.0001, le=0.1, allow_inf_nan=False)
    expected_faces: int = Field(default=1, ge=1, le=64)


class MeshArguments(StrictModel):
    object_id: str
    size_mm: float = Field(gt=0, le=10000, allow_inf_nan=False)
    minimum_quality: float = Field(default=0.01, gt=0, le=1, allow_inf_nan=False)
    regions: list[BoundaryRegion] = Field(min_length=1, max_length=32)
    unit: Literal["mm"]

    @model_validator(mode="after")
    def distinct_regions(self) -> Self:
        names = [region.name.upper() for region in self.regions]
        if len(names) != len(set(names)) or "BODY" in names or "ALLNODES" in names:
            raise ValueError("Region names must be unique ignoring case and not reserved")
        return self


class Displacement(StrictModel):
    region: RegionName
    values_mm: tuple[Finite | None, Finite | None, Finite | None]

    @model_validator(mode="after")
    def prescribed_component(self) -> Self:
        if all(value is None for value in self.values_mm):
            raise ValueError("Prescribe at least one displacement component")
        return self


class NodalForce(StrictModel):
    region: RegionName
    total_n: tuple[Finite, Finite, Finite]


class StructuralArguments(MeshArguments):
    youngs_modulus_pa: Positive
    poisson_ratio: float = Field(gt=-1, lt=0.5, allow_inf_nan=False)
    displacements: list[Displacement] = Field(min_length=1, max_length=32)
    forces: list[NodalForce] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def referenced_regions(self) -> Self:
        if not any(
            all(value is not None for value in item.values_mm) for item in self.displacements
        ):
            raise ValueError(
                "This qualified structural path requires one fully prescribed boundary face"
            )
        names = {region.name for region in self.regions}
        if any(item.region not in names for item in self.displacements) or any(
            item.region not in names for item in self.forces
        ):
            raise ValueError("Boundary conditions must reference declared regions")
        return self


class Temperature(StrictModel):
    region: RegionName
    value_k: Positive


class NodalHeat(StrictModel):
    region: RegionName
    total_w: Finite


class ThermalArguments(MeshArguments):
    conductivity_w_mk: Positive
    temperatures: list[Temperature] = Field(min_length=1, max_length=32)
    heat_loads: list[NodalHeat] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def referenced_regions(self) -> Self:
        names = {region.name for region in self.regions}
        if any(item.region not in names for item in self.temperatures) or any(
            item.region not in names for item in self.heat_loads
        ):
            raise ValueError("Boundary conditions must reference declared regions")
        return self


class FluidArguments(MeshArguments):
    regions: list[BoundaryRegion] = Field(min_length=2, max_length=2)
    density_kg_m3: Positive
    dynamic_viscosity_pa_s: Positive
    # The operation uses SI dimensionalization so low-speed, viscous cases remain well-scaled.
    inlet_velocity_m_s: tuple[Finite, Finite, Finite]
    outlet_pressure_pa: Finite = 0  # SU2 incompressible outlet pressure is gauge pressure.
    maximum_iterations: int = Field(default=1000, ge=20, le=10000)

    @model_validator(mode="after")
    def inlet_outlet_regions(self) -> Self:
        regions = {region.name: region for region in self.regions}
        if set(regions) != {"inlet", "outlet"}:
            raise ValueError("Fluid boundaries must be named exactly inlet and outlet")
        if all(component == 0 for component in self.inlet_velocity_m_s):
            raise ValueError("Inlet velocity must have nonzero magnitude")
        inlet, outlet = regions["inlet"], regions["outlet"]
        if inlet.axis != outlet.axis or inlet.coordinate_mm == outlet.coordinate_mm:
            raise ValueError("Inlet and outlet must select distinct planes on the same axis")
        axis = "xyz".index(inlet.axis)
        if any(value != 0 for index, value in enumerate(self.inlet_velocity_m_s) if index != axis):
            raise ValueError("Qualified internal flow requires velocity normal to the inlet plane")
        if self.inlet_velocity_m_s[axis] * (outlet.coordinate_mm - inlet.coordinate_mm) <= 0:
            raise ValueError("Inlet velocity must point from the inlet plane toward the outlet")
        return self


class AnalysisOperation(StrictModel):
    id: str = Field(min_length=1, max_length=80)
    name: Literal[
        "mesh.generate", "analysis.structural", "analysis.thermal", "analysis.fluid_internal"
    ]
    version: Literal[1] = 1
    arguments: dict[str, object]


class AnalysisRequest(StrictModel):
    workspace_id: str
    source_revision: str
    idempotency_key: str = Field(min_length=1, max_length=200)
    operation: AnalysisOperation
