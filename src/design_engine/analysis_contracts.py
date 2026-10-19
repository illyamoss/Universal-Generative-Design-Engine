"""Explicit units and supported combinations for native engineering analyses."""

import math
from typing import Annotated, Literal, Self

import numpy as np
from pydantic import Field, model_validator

from design_engine.contracts import StrictModel

Finite = Annotated[float, Field(allow_inf_nan=False)]
Positive = Annotated[float, Field(gt=0, allow_inf_nan=False)]
Nonnegative = Annotated[float, Field(ge=0, allow_inf_nan=False)]
ResidualFraction = Annotated[float, Field(ge=0, lt=1, allow_inf_nan=False)]
RegionName = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,39}$")]
BalanceUnit = Literal["N", "N·m", "W", "kg/s"]


def _balance_tolerances() -> dict[BalanceUnit, float]:
    return {"N": 1e-10, "N·m": 1e-10, "W": 1e-10, "kg/s": 1e-12}


class AnalysisQuantity(StrictModel):
    """A scalar observable and its explicit numerical and optional design tolerances."""

    name: RegionName
    field: str = Field(min_length=1, max_length=80)
    component: Annotated[int, Field(ge=0)] | Literal["magnitude"] = 0
    reduction: Literal["minimum", "maximum"] = "maximum"
    time_reduction: Literal["final", "minimum", "maximum"] = "final"
    unit: str = Field(min_length=1, max_length=40)
    relative_tolerance: float = Field(default=0.02, ge=0, allow_inf_nan=False)
    absolute_tolerance: float = Field(default=0, ge=0, allow_inf_nan=False)
    minimum: Finite | None = None
    maximum: Finite | None = None

    @model_validator(mode="after")
    def ordered_limits(self) -> Self:
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("Quantity minimum must not exceed maximum")
        return self


class AnalysisVerification(StrictModel):
    quantities: list[AnalysisQuantity] = Field(min_length=1)
    # Full, explicitly requested sequence; no automatic change to mesh or solver settings.
    mesh_sizes_mm: list[Positive] | None = Field(default=None, min_length=3)
    # Integer factors preserve the requested physical duration exactly.
    time_step_refinement_factors: list[Annotated[int, Field(ge=1)]] | None = Field(
        default=None, min_length=3
    )
    balance_relative_tolerance: float = Field(default=0.01, gt=0, lt=1, allow_inf_nan=False)
    balance_absolute_tolerances: dict[BalanceUnit, Nonnegative] = Field(
        default_factory=_balance_tolerances
    )

    @model_validator(mode="after")
    def distinct_quantities_and_refinement(self) -> Self:
        names = [quantity.name for quantity in self.quantities]
        if len(names) != len(set(names)):
            raise ValueError("Verification quantity names must be unique")
        if self.mesh_sizes_mm and any(
            coarse <= fine
            for coarse, fine in zip(self.mesh_sizes_mm, self.mesh_sizes_mm[1:], strict=False)
        ):
            raise ValueError("Mesh sizes must be strictly decreasing")
        if self.time_step_refinement_factors and (
            self.time_step_refinement_factors[0] != 1
            or any(
                coarse >= fine
                for coarse, fine in zip(
                    self.time_step_refinement_factors,
                    self.time_step_refinement_factors[1:],
                    strict=False,
                )
            )
        ):
            raise ValueError("Time-step refinement factors must increase from 1")
        return self


def validate_refinement(
    size: float,
    verification: AnalysisVerification | None,
    *,
    transient: bool = False,
    history: bool = False,
) -> None:
    if verification and verification.mesh_sizes_mm and verification.mesh_sizes_mm[0] != size:
        raise ValueError("First refinement mesh size must equal size_mm")
    if verification and verification.time_step_refinement_factors and not transient:
        raise ValueError(
            "Time-step refinement requires transient fluid analysis or a structural transient schedule"
        )
    if (
        not transient
        and not history
        and verification
        and any(quantity.time_reduction != "final" for quantity in verification.quantities)
    ):
        raise ValueError(
            "Time reductions require transient fluid analysis or a structural increment history"
        )


class BoundaryRegion(StrictModel):
    name: RegionName
    axis: Literal["x", "y", "z"]
    coordinate_mm: Finite
    tolerance_mm: float = Field(default=0.001, gt=0, allow_inf_nan=False)
    center_mm: tuple[Finite, Finite, Finite] | None = None
    center_tolerance_mm: float = Field(default=0.01, gt=0, allow_inf_nan=False)
    expected_faces: int = Field(
        default=1,
        ge=0,
        description="Exact CAD face count; use 0 to select every matching facet of a reconstructed mesh/field.",
    )
    body_index: int = Field(default=0, ge=0)


class MeshSettings(StrictModel):
    object_id: str
    size_mm: float = Field(gt=0, le=10000, allow_inf_nan=False)
    minimum_quality: float = Field(default=0.01, gt=0, le=1, allow_inf_nan=False)
    maximum_elements: int = Field(default=100000, ge=1)
    maximum_nodes: int = Field(default=250000, ge=1)
    unit: Literal["mm"]


class MeshArguments(MeshSettings):
    regions: list[BoundaryRegion] = Field(min_length=1, max_length=32)

    @property
    def body_count(self) -> int:
        return 1

    @model_validator(mode="after")
    def distinct_regions(self) -> Self:
        if any(region.body_index >= self.body_count for region in self.regions):
            raise ValueError("Boundary body_index has no source object")
        names = [region.name.upper() for region in self.regions]
        if len(names) != len(set(names)) or "BODY" in names or "ALLNODES" in names:
            raise ValueError("Region names must be unique ignoring case and not reserved")
        return self


class LoadAmplitude(StrictModel):
    points: list[tuple[Nonnegative, Finite]] = Field(min_length=2, max_length=10000)

    @model_validator(mode="after")
    def ordered_times(self) -> Self:
        if self.points[0][0] != 0 or any(
            b[0] <= a[0] for a, b in zip(self.points, self.points[1:], strict=False)
        ):
            raise ValueError("Amplitude times must strictly increase from zero")
        return self


class Displacement(StrictModel):
    region: RegionName
    values_mm: tuple[Finite | None, Finite | None, Finite | None]
    amplitude: LoadAmplitude | None = None

    @model_validator(mode="after")
    def prescribed_component(self) -> Self:
        if all(value is None for value in self.values_mm):
            raise ValueError("Prescribe at least one displacement component")
        return self


class NodalForce(StrictModel):
    region: RegionName
    total_n: tuple[Finite, Finite, Finite]


class MaterialOrientation(StrictModel):
    axis_1: tuple[Finite, Finite, Finite] = (1, 0, 0)
    axis_2: tuple[Finite, Finite, Finite] = (0, 1, 0)

    @model_validator(mode="after")
    def orthonormal(self) -> Self:
        if any(abs(sum(x * x for x in axis) - 1) > 1e-9 for axis in (self.axis_1, self.axis_2)):
            raise ValueError("Material axes must be unit vectors")
        if abs(sum(x * y for x, y in zip(self.axis_1, self.axis_2, strict=True))) > 1e-9:
            raise ValueError("Material axes must be orthogonal")
        return self


class PlasticPoint(StrictModel):
    yield_stress_pa: Positive
    plastic_strain: Nonnegative


class EngineeringMaterial(StrictModel):
    """Measured material data; a name alone never supplies carbon-fiber properties."""

    kind: Literal["isotropic", "orthotropic"]
    youngs_moduli_pa: tuple[Positive, Positive, Positive]
    poisson_ratios: tuple[Finite, Finite, Finite]
    shear_moduli_pa: tuple[Positive, Positive, Positive]
    orientation: MaterialOrientation = Field(default_factory=MaterialOrientation)
    density_kg_m3: Positive | None = None
    plastic_curve: list[PlasticPoint] = Field(default_factory=list, max_length=1000)

    @model_validator(mode="after")
    def stable_elasticity(self) -> Self:
        # Positive definiteness of the orthotropic normal compliance block (Sylvester).
        e1, e2, e3 = self.youngs_moduli_pa
        n12, n13, n23 = self.poisson_ratios
        a, b, c = -n12 * (e2 / e1) ** 0.5, -n13 * (e3 / e1) ** 0.5, -n23 * (e3 / e2) ** 0.5
        if not all(math.isfinite(v) for v in (a, b, c)):
            raise ValueError("Elastic compliance exceeds numeric range")
        if (
            any(abs(value) >= 1 for value in (a, b, c))
            or 1 + 2 * a * b * c - a * a - b * b - c * c <= 0
        ):
            raise ValueError("Elastic compliance must be positive definite")
        if self.kind == "isotropic":
            if not (-1 < n12 < 0.5) or not (e1 == e2 == e3 and n12 == n13 == n23):
                raise ValueError("Isotropic constants must agree")
            expected = e1 / (2 * (1 + n12))
            if any(abs(g / expected - 1) > 1e-9 for g in self.shear_moduli_pa):
                raise ValueError("Isotropic shear modulus must equal E/(2*(1+nu))")
        if self.plastic_curve:
            if self.kind != "isotropic" or self.plastic_curve[0].plastic_strain != 0:
                raise ValueError("Plasticity requires isotropy and an initial zero plastic strain")
            if any(
                b.plastic_strain <= a.plastic_strain or b.yield_stress_pa < a.yield_stress_pa
                for a, b in zip(self.plastic_curve, self.plastic_curve[1:], strict=False)
            ):
                raise ValueError(
                    "Plastic curve must have increasing strain and nondecreasing stress"
                )
        return self


class GeneralElasticMaterial(StrictModel):
    kind: Literal["anisotropic"]
    stiffness_pa: tuple[tuple[Finite, Finite, Finite, Finite, Finite, Finite], ...] = Field(
        min_length=6, max_length=6
    )
    orientation: MaterialOrientation = Field(default_factory=MaterialOrientation)
    density_kg_m3: Positive | None = None

    @model_validator(mode="after")
    def positive_definite(self) -> Self:
        matrix = np.asarray(self.stiffness_pa)
        scale = float(np.max(np.abs(matrix)))
        if scale == 0 or not np.allclose(matrix, matrix.T, rtol=0, atol=scale * 1e-12):
            raise ValueError("Anisotropic stiffness must be symmetric")
        try:
            np.linalg.cholesky(matrix / scale)
        except np.linalg.LinAlgError as exc:
            raise ValueError("Anisotropic stiffness must be positive definite") from exc
        return self


class HyperelasticMaterial(StrictModel):
    kind: Literal["neo_hooke", "mooney_rivlin"]
    c10_pa: Positive
    c01_pa: Nonnegative = 0
    d1_inverse_pa: Positive
    orientation: MaterialOrientation = Field(default_factory=MaterialOrientation)
    density_kg_m3: Positive | None = None

    @model_validator(mode="after")
    def model_constants(self) -> Self:
        if self.kind == "neo_hooke" and self.c01_pa != 0:
            raise ValueError("Neo-Hooke does not use C01")
        return self


class HashinDamageMaterial(StrictModel):
    kind: Literal["hashin_3d"]
    elastic: EngineeringMaterial
    strengths_pa: tuple[
        Positive, Positive, Positive, Positive, Positive, Positive, Positive, Positive, Positive
    ]
    fracture_energies_j_m2: tuple[Positive, Positive, Positive, Positive, Positive, Positive]
    viscosity_s: Nonnegative = 0
    maximum_damage: float = Field(default=0.99, gt=0, lt=1, allow_inf_nan=False)
    interaction_coefficients: tuple[Nonnegative, Nonnegative] = (1, 1)
    residual_stress_fractions: tuple[
        ResidualFraction,
        ResidualFraction,
        ResidualFraction,
        ResidualFraction,
        ResidualFraction,
        ResidualFraction,
    ] = (0, 0, 0, 0, 0, 0)

    @property
    def orientation(self) -> MaterialOrientation:
        return self.elastic.orientation

    @property
    def density_kg_m3(self) -> float | None:
        return self.elastic.density_kg_m3

    @model_validator(mode="after")
    def elastic_definition(self) -> Self:
        if self.elastic.kind != "orthotropic" or self.elastic.plastic_curve:
            raise ValueError(
                "Hashin damage requires orthotropic elasticity without isotropic plasticity"
            )
        return self


MaterialModel = Annotated[
    EngineeringMaterial | GeneralElasticMaterial | HyperelasticMaterial | HashinDamageMaterial,
    Field(discriminator="kind"),
]


class LaminatePly(StrictModel):
    thickness_mm: Positive
    material: MaterialModel


class SolidLaminate(StrictModel):
    bottom_z_mm: Finite
    plies: list[LaminatePly] = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def finite_extent(self) -> Self:
        if not math.isfinite(self.bottom_z_mm + sum(p.thickness_mm for p in self.plies)):
            raise ValueError("Laminate extent must be finite")
        return self


class PressureLoad(StrictModel):
    region: RegionName
    pressure_pa: Finite  # Positive inward, negative tensile; native follower pressure under NLGEOM.


class NonlinearStep(StrictModel):
    duration_s: Positive = 1.0
    large_deformation: bool = False
    initial_increment: float = Field(default=0.1, gt=0, le=1, allow_inf_nan=False)
    minimum_increment: float = Field(default=1e-6, gt=0, le=1, allow_inf_nan=False)
    maximum_increment: float = Field(default=0.1, gt=0, le=1, allow_inf_nan=False)
    maximum_increments: int = Field(default=1000, ge=1)

    @model_validator(mode="after")
    def increments(self) -> Self:
        if not self.minimum_increment <= self.initial_increment <= self.maximum_increment:
            raise ValueError("Require minimum <= initial <= maximum increment")
        return self


class MechanicalDynamics(StrictModel):
    time_step_s: Positive
    time_steps: int = Field(ge=1, le=10000)
    initial_velocity_m_s: tuple[Finite, Finite, Finite] = (0, 0, 0)
    integration: Literal["implicit", "explicit"] = "implicit"
    rayleigh_alpha_per_s: Nonnegative = 0
    rayleigh_beta_s: Nonnegative = 0
    hht_alpha: float = Field(default=-0.05, ge=-1 / 3, le=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def finite_duration(self) -> Self:
        if self.integration == "explicit" and self.rayleigh_beta_s != 0:
            raise ValueError("Explicit dynamics supports only mass-proportional Rayleigh damping")
        if not math.isfinite(self.time_step_s * self.time_steps):
            raise ValueError("Dynamic duration must be finite")
        return self


class ContactPair(StrictModel):
    slave_region: RegionName
    master_region: RegionName
    stiffness_pa_m: Positive
    friction_coefficient: Nonnegative = 0
    tangential_stiffness_pa_m: Positive | None = None
    conductance_w_m2k: Positive | None = None

    @model_validator(mode="after")
    def tangential_law(self) -> Self:
        if self.friction_coefficient > 0 and self.tangential_stiffness_pa_m is None:
            raise ValueError("Friction requires an explicit tangential stiffness")
        return self


class ThermalTransient(StrictModel):
    time_step_s: Positive
    time_steps: int = Field(ge=1, le=10000)
    specific_heat_j_kgk: Positive

    @model_validator(mode="after")
    def finite_duration(self) -> Self:
        if not math.isfinite(self.time_step_s * self.time_steps):
            raise ValueError("Thermal duration must be finite")
        return self


class Temperature(StrictModel):
    region: RegionName
    value_k: Positive
    amplitude: LoadAmplitude | None = None

    @model_validator(mode="after")
    def absolute_temperature_history(self) -> Self:
        if self.amplitude and any(factor <= 0 for _, factor in self.amplitude.points):
            raise ValueError("Absolute temperature amplitudes must remain positive")
        return self


class NodalHeat(StrictModel):
    region: RegionName
    total_w: Finite


class ThermomechanicalLoad(StrictModel):
    conductivity_w_mk: Positive
    expansion_per_k: Finite
    reference_temperature_k: Positive
    temperatures: list[Temperature] = Field(min_length=1, max_length=32)
    heat_loads: list[NodalHeat] = Field(default_factory=list, max_length=32)
    transient: ThermalTransient | None = None


class StructuralArguments(MeshArguments):
    verification: AnalysisVerification | None = None
    youngs_modulus_pa: Positive | None = None
    poisson_ratio: float | None = Field(default=None, gt=-1, lt=0.5, allow_inf_nan=False)
    material: MaterialModel | None = None
    laminate: SolidLaminate | None = None
    pressures: list[PressureLoad] = Field(default_factory=list, max_length=32)
    nonlinear: NonlinearStep | None = None
    dynamics: MechanicalDynamics | None = None
    thermal: ThermomechanicalLoad | None = None
    contact_object_ids: list[str] = Field(default_factory=list, max_length=15)
    contacts: list[ContactPair] = Field(default_factory=list, max_length=32)
    contact_materials: list[MaterialModel] = Field(default_factory=list, max_length=15)
    load_amplitude: LoadAmplitude | None = None
    displacement_amplitude: LoadAmplitude | None = None
    output_every_n_increments: int = Field(default=1, ge=1)
    retain_increment_fields: bool = False
    displacements: list[Displacement] = Field(min_length=1, max_length=32)
    forces: list[NodalForce] = Field(default_factory=list, max_length=32)

    @property
    def body_count(self) -> int:
        return 1 + len(self.contact_object_ids)

    @model_validator(mode="after")
    def referenced_regions(self) -> Self:
        validate_refinement(
            self.size_mm,
            self.verification,
            transient=self.dynamics is not None or bool(self.thermal and self.thermal.transient),
            history=self.nonlinear is not None,
        )
        legacy = self.youngs_modulus_pa is not None or self.poisson_ratio is not None
        if sum((legacy, self.material is not None, self.laminate is not None)) != 1:
            raise ValueError("Supply exactly one legacy isotropic pair, material or laminate")
        if legacy and (self.youngs_modulus_pa is None or self.poisson_ratio is None):
            raise ValueError("Supply both Young's modulus and Poisson ratio")
        materials = (
            [self.material]
            if self.material
            else ([p.material for p in self.laminate.plies] if self.laminate else [])
        )
        if self.contact_materials:
            if len(self.contact_materials) != len(self.contact_object_ids):
                raise ValueError("Supply one material per additional contact body")
            materials += self.contact_materials
        if (
            any(isinstance(m, EngineeringMaterial) and m.plastic_curve for m in materials)
            and self.nonlinear is None
        ):
            raise ValueError("Plasticity requires an explicit nonlinear step")
        schedule = self.dynamics or (self.thermal.transient if self.thermal else None)
        duration = (
            schedule.time_step_s * schedule.time_steps
            if schedule
            else (self.nonlinear.duration_s if self.nonlinear else 1)
        )
        if any(isinstance(m, HashinDamageMaterial) for m in materials) and self.nonlinear is None:
            raise ValueError("Progressive composite damage requires an explicit nonlinear step")
        has_history = (
            self.load_amplitude
            or self.displacement_amplitude
            or any(boundary.amplitude for boundary in self.displacements)
            or bool(self.thermal and any(t.amplitude for t in self.thermal.temperatures))
        )
        if has_history and schedule is None and self.nonlinear is None:
            raise ValueError("Static load histories require an explicit incremental step")
        for boundary in self.displacements:
            if boundary.amplitude and boundary.amplitude.points[-1][0] < (duration):
                raise ValueError("Boundary amplitude must cover the requested duration")
        if self.displacement_amplitude and self.displacement_amplitude.points[-1][0] < (duration):
            raise ValueError("Displacement amplitude must cover the load-step duration")
        if any(isinstance(m, HyperelasticMaterial) for m in materials) and (
            not self.nonlinear or not self.nonlinear.large_deformation
        ):
            raise ValueError("Hyperelasticity requires large_deformation")
        if (
            self.thermal
            and self.thermal.transient
            and (legacy or not materials or any(m.density_kg_m3 is None for m in materials))
        ):
            raise ValueError("Transient thermal coupling requires material densities")
        if self.load_amplitude and (self.load_amplitude.points[-1][0] < duration):
            raise ValueError("Load amplitude must cover the transient duration")
        if self.dynamics and (
            legacy or not materials or any(m.density_kg_m3 is None for m in materials)
        ):
            raise ValueError("Dynamics requires density for every material")
        if (
            self.dynamics
            and self.dynamics.integration == "explicit"
            and (not self.nonlinear or not self.nonlinear.large_deformation)
        ):
            raise ValueError("Native explicit structural dynamics requires large_deformation")
        if self.dynamics and self.thermal:
            raise ValueError("Dynamic thermal coupling is not qualified")
        if self.contact_object_ids and (
            len(set(self.contact_object_ids + [self.object_id])) != len(self.contact_object_ids) + 1
            or not self.contacts
        ):
            raise ValueError("Contact bodies must be distinct and have contact definitions")
        if self.contacts and (not self.contact_object_ids or self.nonlinear is None):
            raise ValueError("Contact requires additional bodies and an explicit nonlinear step")
        if self.laminate and self.contacts and not self.contact_materials:
            raise ValueError("Laminate contact requires explicit materials for additional bodies")
        if any(c.conductance_w_m2k is not None for c in self.contacts) and self.thermal is None:
            raise ValueError("Thermal contact conductance requires thermal coupling")
        names = {region.name for region in self.regions}
        references = [p.region for p in self.pressures]
        references += [r for c in self.contacts for r in (c.slave_region, c.master_region)]
        if self.thermal:
            if any(
                t.amplitude and t.amplitude.points[-1][0] < duration
                for t in self.thermal.temperatures
            ):
                raise ValueError("Temperature history must cover the requested duration")
            references += [t.region for t in self.thermal.temperatures] + [
                h.region for h in self.thermal.heat_loads
            ]
        if any(name not in names for name in references):
            raise ValueError("Loads and contact must reference declared regions")
        for contact in self.contacts:
            by_name = {r.name: r for r in self.regions}
            if (
                by_name[contact.slave_region].body_index
                == by_name[contact.master_region].body_index
            ):
                raise ValueError("Contact surfaces must belong to distinct bodies")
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


class ThermalArguments(MeshArguments):
    verification: AnalysisVerification | None = None
    conductivity_w_mk: Positive
    temperatures: list[Temperature] = Field(min_length=1, max_length=32)
    heat_loads: list[NodalHeat] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def referenced_regions(self) -> Self:
        validate_refinement(self.size_mm, self.verification)
        if any(boundary.amplitude for boundary in self.temperatures):
            raise ValueError("Temperature histories require coupled structural incremental timing")
        names = {region.name for region in self.regions}
        if any(item.region not in names for item in self.temperatures) or any(
            item.region not in names for item in self.heat_loads
        ):
            raise ValueError("Boundary conditions must reference declared regions")
        return self


class RectangularInletProfile(StrictModel):
    """Declared biquadratic boundary data, not a computed fluid solution."""

    kind: Literal["rectangular_biquadratic"] = "rectangular_biquadratic"
    center_mm: tuple[Finite, Finite, Finite]
    axis_u: tuple[Finite, Finite, Finite]
    axis_v: tuple[Finite, Finite, Finite]
    half_widths_mm: tuple[Positive, Positive]

    @model_validator(mode="after")
    def orthonormal_frame(self) -> Self:
        if any(
            abs(sum(value * value for value in axis) - 1) > 1e-9
            for axis in (self.axis_u, self.axis_v)
        ):
            raise ValueError("Profile axes must be unit vectors")
        if abs(sum(a * b for a, b in zip(self.axis_u, self.axis_v, strict=True))) > 1e-9:
            raise ValueError("Profile axes must be orthogonal")
        return self


class FluidBoundary(StrictModel):
    """A planar solver boundary and its condition, when it is an inlet or outlet."""

    name: RegionName
    role: Literal["inlet", "outlet"] | None = None
    axis: Literal["x", "y", "z"] | None = None
    coordinate_mm: Finite | None = None
    normal: tuple[Finite, Finite, Finite] | None = None
    point_mm: tuple[Finite, Finite, Finite] | None = None
    tolerance_mm: float = Field(default=0.001, gt=0, allow_inf_nan=False)
    center_mm: tuple[Finite, Finite, Finite] | None = None
    center_tolerance_mm: float = Field(default=0.01, gt=0, allow_inf_nan=False)
    expected_faces: int = Field(
        default=1,
        ge=0,
        description="Exact CAD face count; use 0 to select every matching facet of a reconstructed mesh/field.",
    )
    velocity_m_s: tuple[Finite, Finite, Finite] | None = None
    pressure_pa: Finite | None = None
    velocity_profile: RectangularInletProfile | None = None
    turbulence_intensity: float = Field(default=0.05, gt=0, lt=1, allow_inf_nan=False)
    turbulent_to_laminar_viscosity_ratio: Positive = 10.0

    @model_validator(mode="after")
    def valid_plane_and_condition(self) -> Self:
        axis_plane = self.axis is not None and self.coordinate_mm is not None
        vector_plane = self.normal is not None and self.point_mm is not None
        if axis_plane == vector_plane:
            raise ValueError("Select a plane with axis/coordinate_mm or normal/point_mm")
        if (self.axis is None) != (self.coordinate_mm is None):
            raise ValueError("Axis plane requires both axis and coordinate_mm")
        if (self.normal is None) != (self.point_mm is None):
            raise ValueError("Vector plane requires both normal and point_mm")
        if self.normal is not None and sum(component**2 for component in self.normal) == 0:
            raise ValueError("Plane normal must be nonzero")
        if self.role == "inlet":
            if self.velocity_m_s is None or all(value == 0 for value in self.velocity_m_s):
                raise ValueError("Each inlet requires a nonzero velocity_m_s")
            if self.normal is not None:
                normal = self.normal
            else:
                assert self.axis is not None
                axis = "xyz".index(self.axis)
                normal = (
                    1.0 if axis == 0 else 0.0,
                    1.0 if axis == 1 else 0.0,
                    1.0 if axis == 2 else 0.0,
                )
            dot = sum(a * b for a, b in zip(self.velocity_m_s, normal, strict=True))
            cross_squared = sum(
                value**2
                for value in (
                    self.velocity_m_s[1] * normal[2] - self.velocity_m_s[2] * normal[1],
                    self.velocity_m_s[2] * normal[0] - self.velocity_m_s[0] * normal[2],
                    self.velocity_m_s[0] * normal[1] - self.velocity_m_s[1] * normal[0],
                )
            )
            if dot == 0 or cross_squared > dot**2 * 1e-12:
                raise ValueError("Inlet velocity must be normal to its planar boundary")
            if self.velocity_profile is not None:
                profile = self.velocity_profile
                normal_length = sum(value * value for value in normal) ** 0.5
                for tangent in (profile.axis_u, profile.axis_v):
                    if (
                        abs(sum(a * b for a, b in zip(tangent, normal, strict=True)))
                        > 1e-9 * normal_length
                    ):
                        raise ValueError("Profile axes must be tangent to the inlet plane")
                if self.axis is not None:
                    assert self.coordinate_mm is not None
                    offset = profile.center_mm["xyz".index(self.axis)] - self.coordinate_mm
                else:
                    assert self.point_mm is not None
                    offset = (
                        sum(
                            (a - b) * n
                            for a, b, n in zip(
                                profile.center_mm, self.point_mm, normal, strict=True
                            )
                        )
                        / normal_length
                    )
                if abs(offset) > self.tolerance_mm:
                    raise ValueError("Profile center must lie on the inlet plane")
        elif self.velocity_profile is not None:
            raise ValueError("Velocity profiles require an inlet boundary")
        elif self.role == "outlet" and self.pressure_pa is None:
            raise ValueError("Each outlet requires a pressure_pa")
        elif self.role is None:
            raise ValueError("Each fluid boundary must declare role inlet or outlet")
        return self


class TransientFlow(StrictModel):
    time_step_s: Positive
    time_steps: int = Field(ge=1, allow_inf_nan=False)
    inner_iterations: int = Field(default=50, ge=1, allow_inf_nan=False)


class WallRefinement(StrictModel):
    size_ratio: float = Field(
        gt=0, lt=1, allow_inf_nan=False, description="Wall size target as a fraction of size_mm."
    )
    transition_distance_mm: Positive
    sampling: int = Field(default=100, ge=2, le=1000)


class WallResolutionCriteria(StrictModel):
    """Acceptance band for SU2's native y-plus result on no-slip surfaces."""

    treatment: Literal["integrate_to_wall", "standard_wall_function"]
    minimum_y_plus: Positive | None = Field(
        default=None,
        description=(
            "Minimum accepted fifth percentile of positive native Y_Plus samples; "
            "required for standard wall functions."
        ),
    )
    maximum_y_plus: Positive = Field(
        description="Maximum accepted positive native Y_Plus sample on the no-slip wall."
    )

    @model_validator(mode="after")
    def compatible_band(self) -> Self:
        if self.treatment == "integrate_to_wall" and self.minimum_y_plus is not None:
            raise ValueError("Integrate-to-wall criteria do not use a minimum y-plus threshold")
        if self.treatment == "standard_wall_function" and self.minimum_y_plus is None:
            raise ValueError("Wall-function criteria require a minimum_y_plus threshold")
        if self.minimum_y_plus is not None and self.minimum_y_plus >= self.maximum_y_plus:
            raise ValueError("minimum_y_plus must be below maximum_y_plus")
        return self


class FluidArguments(MeshSettings):
    verification: AnalysisVerification | None = None
    size_mm: Positive
    regions: list[FluidBoundary] = Field(min_length=2)
    density_kg_m3: Positive
    dynamic_viscosity_pa_s: Positive
    reference_area_m2: Positive = Field(
        default=1.0,
        description="Reference area used to normalize SU2 force coefficients.",
    )
    moment_reference_length_m: Positive = Field(
        default=1.0,
        description="Reference length used to normalize SU2 moment coefficients.",
    )
    moment_reference_point_m: tuple[Finite, Finite, Finite] = Field(
        default=(0.0, 0.0, 0.0),
        description="Global XYZ origin for SU2 moment coefficients, in meters.",
    )
    turbulence_model: Literal["none", "SA", "SST"] = "none"
    transient: TransientFlow | None = None
    initial_velocity_m_s: tuple[Finite, Finite, Finite] | None = None
    solver_timeout_seconds: int = Field(default=150, ge=1)
    cfl_number: Positive = 50.0
    slope_limiter: Literal[
        "NONE", "VENKATAKRISHNAN", "VENKATAKRISHNAN_WANG", "VAN_ALBADA_EDGE", "BARTH_JESPERSEN"
    ] = "NONE"
    wall_refinement: WallRefinement | None = Field(
        default=None,
        description="Optional Gmsh isotropic wall refinement; not boundary-layer or y-plus certification.",
    )
    wall_resolution: WallResolutionCriteria | None = Field(
        default=None,
        description="Explicit SU2 native y-plus acceptance band for SA/SST no-slip wall resolution.",
    )
    gradient_method: Literal["GREEN_GAUSS", "WEIGHTED_LEAST_SQUARES"] = Field(
        default="GREEN_GAUSS",
        description="Explicit SU2 gradient reconstruction; no automatic fallback.",
    )
    spatial_order: Literal[1, 2] = Field(
        default=2,
        description="SU2 FDS upwind order: 1 disables MUSCL, 2 enables it. Never changed automatically.",
    )
    residual_target_log10: float = Field(default=-8, lt=0, allow_inf_nan=False)
    # Retained for requests created against the first straight-duct contract.
    inlet_velocity_m_s: tuple[Finite, Finite, Finite] | None = Field(
        default=None,
        deprecated=True,
        description="Legacy single-inlet input; use FluidBoundary.velocity_m_s",
    )
    outlet_pressure_pa: Finite | None = Field(
        default=None,
        deprecated=True,
        description="Legacy single-outlet input; use FluidBoundary.pressure_pa",
    )
    maximum_iterations: int = Field(default=1000, ge=1, allow_inf_nan=False)

    @model_validator(mode="before")
    @classmethod
    def normalize_legacy_boundaries(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        data = dict(value)
        regions = [dict(region) for region in data.get("regions", [])]
        inlets = [
            region
            for region in regions
            if region.get("role") == "inlet" or str(region.get("name", "")).lower() == "inlet"
        ]
        for region in regions:
            name = str(region.get("name", "")).lower()
            if region.get("role") is None:
                if name == "inlet":
                    region["role"] = "inlet"
                elif name == "outlet":
                    region["role"] = "outlet"
            if region.get("role") == "inlet" and "velocity_m_s" not in region and len(inlets) == 1:
                if data.get("inlet_velocity_m_s") is not None:
                    region["velocity_m_s"] = data["inlet_velocity_m_s"]
            if region.get("role") == "outlet" and "pressure_pa" not in region:
                region["pressure_pa"] = data.get("outlet_pressure_pa", 0.0)
        data["regions"] = regions
        return data

    @model_validator(mode="after")
    def inlet_outlet_regions(self) -> Self:
        validate_refinement(self.size_mm, self.verification, transient=self.transient is not None)
        names = [region.name.casefold() for region in self.regions]
        if len(names) != len(set(names)) or any(
            name in {"wall", "fluid", "body"} for name in names
        ):
            raise ValueError("Fluid boundary names must be unique and cannot use reserved names")
        if not any(region.role == "inlet" for region in self.regions):
            raise ValueError("Fluid analysis requires at least one inlet")
        if not any(region.role == "outlet" for region in self.regions):
            raise ValueError("Fluid analysis requires at least one outlet")
        if self.wall_resolution is not None and self.turbulence_model == "none":
            raise ValueError("Wall-resolution criteria require the SA or SST turbulence model")
        inlets = [region for region in self.regions if region.role == "inlet"]
        if any(region.velocity_profile is not None for region in inlets) and (
            self.turbulence_model != "none"
        ):
            raise ValueError("Velocity profiles are currently qualified only for laminar flow")
        outlets = [region for region in self.regions if region.role == "outlet"]
        if len(inlets) == len(outlets) == 1:
            inlet, outlet = inlets[0], outlets[0]
            if inlet.axis == outlet.axis and inlet.axis is not None:
                axis = "xyz".index(inlet.axis)
                assert inlet.coordinate_mm is not None and outlet.coordinate_mm is not None
                assert inlet.velocity_m_s is not None
                if inlet.velocity_m_s[axis] * (outlet.coordinate_mm - inlet.coordinate_mm) <= 0:
                    raise ValueError(
                        "Inlet velocity must point from the inlet plane toward the outlet"
                    )
        return self


class AnalysisOperation(StrictModel):
    id: str = Field(min_length=1, max_length=80)
    name: Literal[
        "mesh.generate",
        "analysis.structural",
        "analysis.thermal",
        "analysis.fluid_internal",
        "optimization.sweep",
        "optimization.minimize",
        "optimization.adjoint",
        "optimization.topology",
    ]
    version: Literal[1] = 1
    arguments: dict[str, object]


class AnalysisRequest(StrictModel):
    workspace_id: str
    source_revision: str
    idempotency_key: str = Field(min_length=1, max_length=200)
    operation: AnalysisOperation
