"""The small, explicit registry of implemented operations."""

from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from typing import Any, Literal

from pydantic import BaseModel

from design_engine.analysis_contracts import (
    FluidArguments,
    MeshArguments,
    StructuralArguments,
    ThermalArguments,
)
from design_engine.assembly_contracts import (
    AssemblyMotionArguments,
    ConfigureAssemblyArguments,
    DefineAssemblyArguments,
)
from design_engine.cad_contracts import (
    CadChamferArguments,
    CadCircularArrayArguments,
    CadConeArguments,
    CadFilletArguments,
    CadLinearArrayArguments,
    CadMirrorArguments,
    CadOffsetArguments,
    CadSewArguments,
    CadShellArguments,
    CadSplitArguments,
    CadSweepArguments,
    CadTorusArguments,
    CadTrimArguments,
)
from design_engine.contracts import (
    MAX_BATCH_OPERATIONS,
    MAX_DESIGN_PARAMETERS,
    MAX_WORKSPACE_OBJECTS,
    MAX_WORKSPACE_POINTERS,
    PARAMETRIC_REBUILD_TIMEOUT_SECONDS,
    BoxArguments,
    CadBooleanArguments,
    CadBoxArguments,
    CadCylinderArguments,
    CadExtrudeArguments,
    CadLoftArguments,
    CadRevolveArguments,
    CadRotateArguments,
    CadSphereArguments,
    CadTranslateArguments,
    CompareRevisionsRequest,
    CylinderArguments,
    ForkArguments,
    PromoteArguments,
    SetParameterArguments,
    SetWidthArguments,
    SphereArguments,
)
from design_engine.delivery_contracts import ExportArguments, ManufacturingArguments
from design_engine.import_contracts import CadImportArguments
from design_engine.inspection_contracts import (
    AssemblyInterferenceArguments,
    ClearanceArguments,
    ResultOverlayArguments,
    ResultSnapshotArguments,
    SectionArguments,
    SnapshotArguments,
)
from design_engine.mesh_field_contracts import (
    CadToMeshArguments,
    CalibratedLatticeArguments,
    FieldBooleanArguments,
    FieldFromMeshArguments,
    FieldLatticeArguments,
    FieldOffsetArguments,
    FieldReinitializeArguments,
    FieldSphereArguments,
    FieldToMeshArguments,
    MeshBooleanArguments,
    MeshImportArguments,
    MeshToCadArguments,
)
from design_engine.optimization_contracts import (
    AdjointArguments,
    MinimizeArguments,
    SweepArguments,
    TopologyArguments,
)
from design_engine.parameter_bindings import input_schema
from design_engine.project_contracts import (
    AppearanceArguments,
    ConfigureObjectArguments,
    GroupArguments,
    InstanceArguments,
    ObjectMetadata,
    ObjectReferenceArguments,
    PlaceInstanceArguments,
)


@dataclass(frozen=True)
class OperationDefinition:
    name: str
    version: int
    input_model: type[BaseModel]
    backend: str = "manifold3d"
    representation: str = "manifold_mesh"
    effect: Literal["read", "derive", "mutate"] = "mutate"
    qualification_status: Literal["verified", "unverified", "unsupported"] | None = None
    qualification_reason: str | None = None

    def capability(self) -> dict[str, Any]:
        qualification: dict[str, Any] = {"status": self.qualification_status or "verified"}
        if self.qualification_reason is not None:
            qualification["reason"] = self.qualification_reason
        if self.backend == "openmdao/scipy":
            expected = {"openmdao": "3.45.1", "scipy": "1.18.1"}
            try:
                installed = {name: version(name) for name in expected}
            except PackageNotFoundError:
                qualification.update(
                    status="unverified",
                    reason="Install the optimization extra to enable OpenMDAO studies",
                )
            else:
                qualification["backend_versions"] = installed
                if installed != expected:
                    qualification.update(
                        status="unverified",
                        reason="Optimization dependencies differ from the qualified versions",
                    )
        if self.backend == "pyvista":
            try:
                installed = {name: version(name) for name in ("pyvista", "vtk")}
            except PackageNotFoundError:
                qualification = {
                    "status": "unverified",
                    "reason": "Install requirements-render.lock to enable inspection rendering",
                }
            else:
                qualification["backend_versions"] = installed
                if installed != {"pyvista": "0.49.1", "vtk": "9.7.1"}:
                    qualification.update(
                        status="unverified",
                        reason="Installed render versions differ from the qualified lock",
                    )
        if self.backend == "pymoto/vtk":
            expected = {"pymoto": "2.0.1", "pyvista": "0.49.1", "vtk": "9.7.1"}
            try:
                installed = {name: version(name) for name in expected}
            except PackageNotFoundError:
                qualification.update(
                    status="unverified",
                    reason="Install the optimization extra for pyMOTO and VTK topology support",
                )
            else:
                qualification["backend_versions"] = installed
                if installed != expected:
                    qualification.update(
                        status="unverified",
                        reason="Topology dependencies differ from the qualified versions",
                    )
        if self.name in {"document.create_instance", "document.place_instance"}:
            qualification["qualified_scope"] = (
                "Rigid CAD/mesh placements; field conversion and detachment before joint-controlled motion are explicit prerequisites"
            )
        if self.name == "artifact.export":
            try:
                installed_delivery = {name: version(name) for name in ("lxml", "networkx")}
            except PackageNotFoundError:
                qualification = {
                    "status": "unverified",
                    "reason": "Install requirements-engineering.lock for qualified 3MF export",
                }
            else:
                qualification["writer_dependencies"] = installed_delivery
                if installed_delivery != {"lxml": "6.1.3", "networkx": "3.7"}:
                    qualification.update(
                        status="unverified",
                        reason="Delivery writer dependencies differ from the qualified lock",
                    )
        if self.backend in {"gmsh", "calculix"}:
            qualification["qualified_scope"] = (
                "CAD structural analysis: oriented isotropic/orthotropic/general anisotropic elasticity, bonded planar solid plies, published Hashin composite damage, hyperelasticity/plasticity, native pressure and histories, large deformation, damped implicit/explicit dynamics, dissimilar frictional contact, thermal conductance and steady/transient thermal expansion; fully prescribed support face; model-specific evidence"
                if self.name == "analysis.structural"
                else "single CAD solid; tetra10 mesh or DC3D10 steady isotropic conduction"
            )
            if self.name == "analysis.structural":
                qualification["material_load_contract"] = (
                    "docs/specifications/32-engineering-materials-completion.md"
                )
                qualification["material_load_native_tests"] = [
                    "tests/test_engineering_materials.py",
                    "tests/test_material_completion.py",
                    "tests/test_composite_damage.py",
                ]
                qualification["composite_damage_image"] = (
                    "ugde-analysis:gmsh4.15.2-ccx2.21-su2.8.5.0-hashin1"
                )
                qualification["adequacy_limits"] = (
                    "Contact, transient and large-deformation runs retain native convergence and requested refinement comparisons without a general conservation/solution-adequacy certificate; continuum Hashin damage does not imply discrete delamination cracks or fatigue"
                )
            qualification["runtime"] = {
                "image": "ugde-analysis:gmsh4.15.2-ccx2.21-su2.8.5.0",
                "platform": "linux/amd64",
                "gmsh": "4.15.2",
                "calculix": "2.21",
                "availability": "checked at execution",
                "default_maximum_elements": 100000,
                "default_maximum_nodes": 250000,
                "default_native_timeout_seconds": 180,
                "memory_mib": 2048,
            }
            qualification["execution_modes"] = ["bounded_synchronous", "celery_redis_job"]
        if self.backend == "gmsh/su2":
            qualification.update(
                status="verified",
                qualified_scope=(
                    "internal fluid volumes with named planar ports; branching and parallel passages; "
                    "per-inlet velocity and per-outlet gauge pressure; laminar or SA/SST "
                    "incompressible RANS; steady or dual-time transient flow; no-slip walls"
                ),
                verification={
                    "reference_case": "square duct; real SU2 checks for SA, SST, transient, branches and parallel channels",
                    "reference": "fully developed square-duct Darcy friction factor f_D Re = 56.91",
                    "pressure_drop_relative_tolerance": 0.4,
                    "default_residual_target_log10": -8,
                    "residual_scope": "all active pressure, velocity and turbulence equations",
                    "gradient_methods": ["GREEN_GAUSS", "WEIGHTED_LEAST_SQUARES"],
                    "wall_sizing": "optional native Gmsh Distance/Threshold isotropic refinement; no wall-y-plus certification",
                    "branch_qualification": (
                        "smooth rectangular inlet; steady laminar second-order Wang-limited FDS; "
                        "three meshes pass 1% mass balance and 2% pressure/velocity stability at -12 residual target; "
                        "original coarse uniform-inlet case still fails adequacy"
                    ),
                    "inlet_profiles": "optional native SU2 rectangular biquadratic profile; steady laminar only",
                    "transient_temporal_case": (
                        "native time-step study detects an unstable peak and failed mass balance; "
                        "overall adequacy fails"
                    ),
                    "native_tests": [
                        "tests/test_analysis.py::test_internal_duct_flow_matches_square_duct_pressure_drop",
                        "tests/test_analysis.py::test_internal_flow_turbulence_models",
                        "tests/test_analysis.py::test_internal_flow_transient_time_domain",
                        "tests/test_analysis.py::test_transient_time_step_refinement_rejects_unstable_unbalanced_solution",
                        "tests/test_analysis.py::test_branched_internal_flow_supports_multiple_ports",
                        "tests/test_analysis.py::test_internal_flow_accepts_multiple_fluid_volumes",
                        "tests/test_analysis.py::test_wall_refinement_reduces_surface_edges_and_preserves_domain",
                        "tests/test_analysis.py::test_smooth_inlet_branch_has_conservation_and_mesh_adequacy",
                        "tests/test_analysis.py::test_native_inlet_profile_values_and_incompatible_wall_recovery",
                    ],
                },
                runtime={
                    "image": "ugde-analysis:gmsh4.15.2-ccx2.21-su2.8.5.0",
                    "platform": "linux/amd64",
                    "gmsh": "4.15.2",
                    "su2": "8.5.0",
                    "availability": "checked at execution",
                    "default_maximum_elements": 100000,
                    "default_maximum_nodes": 250000,
                    "default_native_timeout_seconds": 180,
                    "memory_mib": 2048,
                },
                execution_modes=["bounded_synchronous", "celery_redis_job"],
            )
        if self.backend == "openmdao/su2":
            qualification.update(
                native_tests=[
                    "tests/test_optimization.py::test_su2_ffd_adjoint_gradient_matches_centered_finite_difference",
                    "tests/test_optimization.py::test_queued_su2_adjoint_optimization_publishes_refined_mesh_evidence",
                ],
                status=self.qualification_status or "unverified",
                reason=self.qualification_reason,
                implemented_scope=(
                    "steady laminar internal-flow DRAG, LIFT, SIDEFORCE, MOMENT_X/Y/Z and FORCE_X/Y/Z objectives or coefficient constraints using SU2 FFD mesh control points"
                ),
                qualified_scope=(
                    "pinned steady laminar DRAG FFD fixture passes centered finite differences and queued three-mesh confirmation; additional coefficients and constraint gradients are implemented but lack their own derivative fixtures; turbulent/transient flow and arbitrary CAD-parameter gradients remain unsupported"
                ),
                runtime={
                    "image": "ugde-analysis:gmsh4.15.2-ccx2.21-su2.8.5.0",
                    "platform": "linux/amd64",
                    "su2": "8.5.0",
                    "autodiff": "reverse mode enabled",
                    "native_timeout_seconds": 600,
                    "availability": "checked at execution",
                },
            )
        if self.backend == "pymoto/vtk":
            qualification.update(
                status=self.qualification_status or "unverified",
                reason=self.qualification_reason,
                qualified_scope=(
                    "3D linear-static compliance SIMP topology optimization for one closed CAD solid, "
                    "one measured isotropic elastic material, planar zero supports and nodal forces; "
                    "density filter and volume fraction enforced; exported voxel field and faceted STEP"
                ),
                adequacy_limits=(
                    "Solver convergence and mesh-refinement adequacy of the optimized candidate, stress limits and manufacturing checks are not evaluated automatically"
                ),
                native_tests=[
                    "tests/test_topology_optimization.py::test_pymoto_simp_produces_feasible_density_and_closed_cad"
                ],
            )
        if self.name.startswith("analysis."):
            qualification["numerical_verification"] = {
                "mesh_refinement": "explicit sequence of at least three decreasing mesh sizes",
                "stability": "two successive comparisons of declared quantities within tolerances",
                "checks": ["solver_convergence", "global_conservation", "mesh_stability"],
                "transient_time_refinement": (
                    "fluid only; increasing integer factors preserve physical duration; "
                    "temporal adequacy is reported separately"
                ),
                "transient_solution_adequacy": ("requires both spatial mesh and temporal studies"),
                "single_mesh_adequacy": "not_evaluated",
                "scope": "selected spatial/time quantities; no automatic design approval",
                "native_tests": [
                    "tests/test_analysis.py::test_production_refinement_preserves_evidence_and_checks_design_limits",
                    "tests/test_analysis.py::test_production_cantilever_refinement_matches_beam_reference",
                    "tests/test_analysis.py::test_fluid_refinement_retains_all_meshes_and_rejects_unstable_quantities",
                    "tests/test_analysis.py::test_transient_time_step_refinement_rejects_unstable_unbalanced_solution",
                ],
            }
        return {
            "version": self.version,
            "effect": self.effect,
            "backend": self.backend,
            "representation": self.representation,
            **qualification,
            "limits": {
                "workspace_objects": MAX_WORKSPACE_OBJECTS,
                "batch_operations": MAX_BATCH_OPERATIONS,
                "workspace_pointers": MAX_WORKSPACE_POINTERS,
                "named_parameters": MAX_DESIGN_PARAMETERS,
                "parametric_modeling_operations": None,
                "parametric_rebuild_timeout_seconds": PARAMETRIC_REBUILD_TIMEOUT_SECONDS,
            },
            "object_metadata_schema": ObjectMetadata.model_json_schema(),
            "input_schema": self.input_model.model_json_schema()
            if self.effect != "mutate"
            or self.name == "document.set_parameter"
            or self.name.startswith("revision.")
            else input_schema(self.input_model.model_json_schema()),
        }


ADVANCED_CAD_MODELS: dict[str, type[BaseModel]] = {
    "geometry.cad_cone": CadConeArguments,
    "geometry.cad_torus": CadTorusArguments,
    "geometry.cad_sweep": CadSweepArguments,
    "geometry.cad_fillet": CadFilletArguments,
    "geometry.cad_chamfer": CadChamferArguments,
    "geometry.cad_shell": CadShellArguments,
    "geometry.cad_offset": CadOffsetArguments,
    "geometry.cad_linear_array": CadLinearArrayArguments,
    "geometry.cad_circular_array": CadCircularArrayArguments,
    "geometry.cad_mirror": CadMirrorArguments,
    "geometry.cad_split": CadSplitArguments,
    "geometry.cad_trim": CadTrimArguments,
    "geometry.cad_sew": CadSewArguments,
}
CAD_CREATIONS = {"geometry.cad_cone", "geometry.cad_torus", "geometry.cad_sweep"}


OPERATIONS = {
    ("inspection.result_snapshot", 1): OperationDefinition(
        "inspection.result_snapshot",
        1,
        ResultSnapshotArguments,
        backend="pyvista",
        representation="analysis_evidence",
        effect="derive",
    ),
    ("inspection.result_overlay", 1): OperationDefinition(
        "inspection.result_overlay",
        1,
        ResultOverlayArguments,
        backend="pyvista/vtk/trimesh",
        representation="analysis_evidence",
        effect="derive",
    ),
    ("mesh.generate", 1): OperationDefinition(
        "mesh.generate",
        1,
        MeshArguments,
        backend="gmsh",
        representation="analysis_evidence",
        effect="derive",
    ),
    ("analysis.structural", 1): OperationDefinition(
        "analysis.structural",
        1,
        StructuralArguments,
        backend="calculix",
        representation="analysis_evidence",
        effect="derive",
    ),
    ("analysis.thermal", 1): OperationDefinition(
        "analysis.thermal",
        1,
        ThermalArguments,
        backend="calculix",
        representation="analysis_evidence",
        effect="derive",
    ),
    ("analysis.fluid_internal", 1): OperationDefinition(
        "analysis.fluid_internal",
        1,
        FluidArguments,
        backend="gmsh/su2",
        representation="analysis_evidence",
        effect="derive",
    ),
    ("optimization.sweep", 1): OperationDefinition(
        "optimization.sweep",
        1,
        SweepArguments,
        backend="openmdao/scipy",
        representation="design_parameters+analysis_evidence",
        effect="derive",
    ),
    ("optimization.minimize", 1): OperationDefinition(
        "optimization.minimize",
        1,
        MinimizeArguments,
        backend="openmdao/scipy",
        representation="design_parameters+analysis_evidence",
        effect="derive",
    ),
    ("optimization.adjoint", 1): OperationDefinition(
        "optimization.adjoint",
        1,
        AdjointArguments,
        backend="openmdao/su2",
        representation="ffd_mesh+adjoint_evidence",
        effect="derive",
        qualification_status="verified",
        qualification_reason=(
            "Pinned SU2 8.5.0 DRAG FFD gradients pass centered finite differences within 5%; "
            "additional SU2 force/moment adjoints are implemented but not independently gradient-qualified"
        ),
    ),
    ("optimization.topology", 1): OperationDefinition(
        "optimization.topology",
        1,
        TopologyArguments,
        backend="pymoto/vtk",
        representation="voxel_density+faceted_step+analysis_evidence",
        effect="derive",
        qualification_status="verified",
        qualification_reason=(
            "Real pyMOTO 2.0.1 SIMP/MMA and VTK threshold extraction pass a static cantilever fixture; "
            "OpenCASCADE 8.0.1 sews the threshold surface into round-tripped faceted STEP solids"
        ),
    ),
    ("manufacturing.check", 1): OperationDefinition(
        "manufacturing.check",
        1,
        ManufacturingArguments,
        backend="trimesh",
        representation="manufacturing_evidence",
        effect="derive",
    ),
    ("artifact.export", 1): OperationDefinition(
        "artifact.export",
        1,
        ExportArguments,
        backend="trimesh/opencascade",
        representation="delivery_evidence",
        effect="derive",
    ),
    ("inspection.assembly_interference", 1): OperationDefinition(
        "inspection.assembly_interference",
        1,
        AssemblyInterferenceArguments,
        backend="opencascade",
        representation="cad_assembly",
        effect="read",
    ),
    ("inspection.assembly_motion", 1): OperationDefinition(
        "inspection.assembly_motion",
        1,
        AssemblyMotionArguments,
        backend="projectchrono/opencascade",
        representation="assembly_motion_evidence",
        effect="derive",
        qualification_status="verified",
        qualification_reason=(
            "PyChrono 10.0.0 rigid-body dynamics with exact OpenCASCADE B-Rep collision checks "
            "at every declared motion sample; between-sample continuous collision is not claimed"
        ),
    ),
    ("assembly.define", 1): OperationDefinition(
        "assembly.define",
        1,
        DefineAssemblyArguments,
        backend="opencascade",
        representation="cad_assembly",
    ),
    ("assembly.configure", 1): OperationDefinition(
        "assembly.configure",
        1,
        ConfigureAssemblyArguments,
        backend="opencascade",
        representation="cad_assembly",
    ),
    ("inspection.cad_clearance", 1): OperationDefinition(
        "inspection.cad_clearance",
        1,
        ClearanceArguments,
        backend="opencascade",
        representation="opencascade_brep",
        effect="read",
    ),
    ("inspection.section", 1): OperationDefinition(
        "inspection.section",
        1,
        SectionArguments,
        backend="pyvista",
        representation="inspection_evidence",
        effect="derive",
    ),
    ("inspection.snapshot", 1): OperationDefinition(
        "inspection.snapshot",
        1,
        SnapshotArguments,
        backend="pyvista",
        representation="inspection_evidence",
        effect="derive",
    ),
    **{
        (name, 1): OperationDefinition(
            name, 1, model, backend="opencascade", representation="opencascade_brep"
        )
        for name, model in ADVANCED_CAD_MODELS.items()
    },
    ("geometry.cad_loft", 1): OperationDefinition(
        "geometry.cad_loft",
        1,
        CadLoftArguments,
        backend="opencascade",
        representation="opencascade_brep",
    ),
    ("geometry.cad_revolve", 1): OperationDefinition(
        "geometry.cad_revolve",
        1,
        CadRevolveArguments,
        backend="opencascade",
        representation="opencascade_brep",
    ),
    ("revision.fork", 1): OperationDefinition(
        "revision.fork",
        1,
        ForkArguments,
        backend="application",
        representation="design_document",
    ),
    ("revision.promote", 1): OperationDefinition(
        "revision.promote",
        1,
        PromoteArguments,
        backend="application",
        representation="design_document",
    ),
    ("revision.compare", 1): OperationDefinition(
        "revision.compare",
        1,
        CompareRevisionsRequest,
        backend="application",
        representation="design_document",
        effect="read",
    ),
    ("document.set_parameter", 1): OperationDefinition(
        "document.set_parameter",
        1,
        SetParameterArguments,
        backend="application",
        representation="design_document",
    ),
    ("geometry.cad_rotate", 1): OperationDefinition(
        "geometry.cad_rotate",
        1,
        CadRotateArguments,
        backend="opencascade",
        representation="opencascade_brep",
    ),
    ("geometry.cad_boolean", 1): OperationDefinition(
        "geometry.cad_boolean",
        1,
        CadBooleanArguments,
        backend="opencascade",
        representation="opencascade_brep",
    ),
    ("geometry.cad_translate", 1): OperationDefinition(
        "geometry.cad_translate",
        1,
        CadTranslateArguments,
        backend="opencascade",
        representation="opencascade_brep",
    ),
    ("geometry.cad_extrude", 1): OperationDefinition(
        "geometry.cad_extrude",
        1,
        CadExtrudeArguments,
        backend="opencascade",
        representation="opencascade_brep",
    ),
    ("geometry.box", 1): OperationDefinition("geometry.box", 1, BoxArguments),
    ("geometry.cad_box", 1): OperationDefinition(
        "geometry.cad_box",
        1,
        CadBoxArguments,
        backend="opencascade",
        representation="opencascade_brep",
    ),
    ("geometry.cad_sphere", 1): OperationDefinition(
        "geometry.cad_sphere",
        1,
        CadSphereArguments,
        backend="opencascade",
        representation="opencascade_brep",
    ),
    ("geometry.cad_cylinder", 1): OperationDefinition(
        "geometry.cad_cylinder",
        1,
        CadCylinderArguments,
        backend="opencascade",
        representation="opencascade_brep",
    ),
    ("geometry.sphere", 1): OperationDefinition("geometry.sphere", 1, SphereArguments),
    ("geometry.cylinder", 1): OperationDefinition("geometry.cylinder", 1, CylinderArguments),
    ("geometry.cad_import", 1): OperationDefinition(
        "geometry.cad_import",
        1,
        CadImportArguments,
        backend="opencascade",
        representation="opencascade_brep",
    ),
    ("geometry.mesh_import", 1): OperationDefinition(
        "geometry.mesh_import",
        1,
        MeshImportArguments,
        backend="manifold3d",
        representation="manifold_mesh",
    ),
    ("geometry.cad_to_mesh", 1): OperationDefinition(
        "geometry.cad_to_mesh",
        1,
        CadToMeshArguments,
        backend="opencascade",
        representation="manifold_mesh",
    ),
    ("geometry.mesh_to_cad", 1): OperationDefinition(
        "geometry.mesh_to_cad",
        1,
        MeshToCadArguments,
        backend="opencascade/manifold3d/openvdb",
        representation="opencascade_brep",
    ),
    ("geometry.field_reinitialize", 1): OperationDefinition(
        "geometry.field_reinitialize",
        1,
        FieldReinitializeArguments,
        backend="openvdb",
        representation="openvdb_level_set",
    ),
    ("geometry.field_offset", 1): OperationDefinition(
        "geometry.field_offset",
        1,
        FieldOffsetArguments,
        backend="openvdb",
        representation="openvdb_level_set",
    ),
    ("geometry.field_lattice_calibrated", 1): OperationDefinition(
        "geometry.field_lattice_calibrated",
        1,
        CalibratedLatticeArguments,
        backend="openvdb",
        representation="openvdb_level_set",
    ),
    ("geometry.mesh_boolean", 1): OperationDefinition(
        "geometry.mesh_boolean", 1, MeshBooleanArguments, backend="manifold3d"
    ),
    ("geometry.field_sphere", 1): OperationDefinition(
        "geometry.field_sphere",
        1,
        FieldSphereArguments,
        backend="openvdb",
        representation="openvdb_level_set",
    ),
    ("geometry.field_from_mesh", 1): OperationDefinition(
        "geometry.field_from_mesh",
        1,
        FieldFromMeshArguments,
        backend="openvdb",
        representation="openvdb_level_set",
    ),
    ("geometry.field_boolean", 1): OperationDefinition(
        "geometry.field_boolean",
        1,
        FieldBooleanArguments,
        backend="openvdb",
        representation="openvdb_level_set",
    ),
    ("geometry.field_to_mesh", 1): OperationDefinition(
        "geometry.field_to_mesh",
        1,
        FieldToMeshArguments,
        backend="openvdb",
        representation="manifold_mesh",
    ),
    ("geometry.field_lattice", 1): OperationDefinition(
        "geometry.field_lattice",
        1,
        FieldLatticeArguments,
        backend="openvdb",
        representation="openvdb_level_set",
    ),
    ("document.set_width", 1): OperationDefinition("document.set_width", 1, SetWidthArguments),
}

for _name, _model in (
    ("document.create_group", GroupArguments),
    ("document.configure_object", ConfigureObjectArguments),
    ("document.create_instance", InstanceArguments),
    ("document.place_instance", PlaceInstanceArguments),
    ("document.detach_instance", ObjectReferenceArguments),
    ("document.delete_object", ObjectReferenceArguments),
    ("appearance.set", AppearanceArguments),
):
    OPERATIONS[(_name, 1)] = OperationDefinition(
        _name, 1, _model, backend="document", representation="design_document"
    )
