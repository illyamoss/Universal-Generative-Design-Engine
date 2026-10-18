# 31 — Engineering materials and loads

Historical initial qualification. [32 — material and load completion](32-engineering-materials-completion.md) supersedes the capability restrictions below.

Extends `analysis.structural` in the existing registry, HTTP/MCP and queued execution.
Gmsh performs CAD partitioning and meshing; CalculiX 2.21 performs constitutive integration,
contact, nonlinear equilibrium, implicit dynamics and temperature-displacement solving.
No new solver, material database or geometry authority is introduced. The source revision
and source CAD stay unchanged. This refines the initial restricted structural scope in
[28](28-meshing-and-linear-analysis.md); fluid and standalone thermal contracts are unchanged.

## Materials and bonded laminates

Supply exactly one of the legacy `youngs_modulus_pa`/`poisson_ratio` pair, `material`, or
`laminate`. Legacy requests retain their original meaning.

`material` declares:

- `kind`: `isotropic` or `orthotropic`.
- `youngs_moduli_pa`: E1, E2, E3; `poisson_ratios`: nu12, nu13, nu23;
  `shear_moduli_pa`: G12, G13, G23. All moduli are positive and finite. Orthotropic
  normal compliance must be positive definite. Isotropic constants must agree with
  E, nu and G=E/(2(1+nu)).
- `orientation.axis_1` and `axis_2`: orthonormal vectors in global Z-up coordinates,
  default X/Y. CalculiX defines the right-handed material frame. These orientations
  affect stiffness, not source geometry. The native output stress frame is global.
- Optional `density_kg_m3`, required for dynamics.
- Optional `plastic_curve`: ordered pairs of true `yield_stress_pa` and equivalent `plastic_strain`.
  Starts at zero plastic strain; subsequent strains increase and stresses do not
  decrease. Isotropic materials only, using native incremental plasticity and an
  explicit nonlinear step. No invented carbon-fiber plasticity/failure law.

Carbon-fiber stiffness uses supplied measured orthotropic properties and ply orientations;
there is no universal carbon-fiber preset. This does not predict fiber/matrix damage,
delamination, fatigue or composite failure indices.

`laminate` declares `bottom_z_mm` and ordered `plies`, each with positive `thickness_mm`
and an explicit material including orientation. This first route is a planar, global-Z
solid laminate, perfectly bonded with conforming shared nodes, not a homogenized solid or
shell approximation. The thickness sum must cover the source solid's complete Z extent.
Gmsh/OpenCASCADE fragments the analysis copy at the ply interfaces and generates C3D10
volume elements. Every ply must contain CAD volume; every element belongs to a ply.
Named boundary `expected_faces` refers to faces **after** partitioning (e.g. two axial
faces for a two-ply bar). Request a mesh fine enough to resolve individual plies.
Native material sections and integration-point output preserve ply assignments. Native
FRD nodal stresses average across material interfaces; do not use interface averages as
ply failure stresses. `mesh.vtu` records `ply_index` and the report retains the layup.
Laminate contact and thermal combinations reject until separately qualified.

## Pressure and nonlinear steps

`pressures` contains `{region, pressure_pa}` entries on declared complete planar faces.
Positive pressure acts inward; negative pressure is tensile. The adapter maps complete
six-node tetrahedral faces to documented native P1–P4 labels. CalculiX integrates pressure;
it is never approximated by equally dividing total force among boundary nodes. Under
NLGEOM it is native follower pressure. Existing `forces` keep their equal-share nodal
load convention. Displacements remain mm, pressure/stress Pa and solver length m.

`nonlinear` declares `large_deformation` (default false), initial/minimum/maximum load
increments (defaults .1/1e-6/.1) and `maximum_increments` (default 1000). Require minimum
<= initial <= maximum, all in (0,1]. CalculiX controls iterations and automatic increment
cutbacks. Large-deformation elasticity uses CalculiX's St. Venant–Kirchhoff convention:
linear relation between Green–Lagrange strain and second Piola–Kirchhoff stress; exported
stress is Cauchy stress. This differs from small-strain engineering stress.

## Contact

`contact_object_ids` references additional distinct CAD objects in the **same pinned
revision**; `object_id` is body 0, additional objects are bodies 1 onward. Each source
must contain exactly one solid. Boundary regions specify `body_index` (default 0), so
coincident faces on separate parts remain distinguishable. Source STEP files and their
hashes are archived, including in mesh-refinement levels.

`contacts` declares `slave_region`, `master_region`, and positive `stiffness_pa_m`.
Surfaces must belong to different bodies. This route uses native frictionless
surface-to-surface linear penalty contact with an explicit nonlinear step. It preserves
initial gaps, never silently adjusts geometry, and uses the declared structural material
for all bodies. Users must constrain rigid-body modes and choose/check penalty stiffness
and mesh resolution. Friction, per-body dissimilar materials, thermal contact conductance
and delamination are outside this qualified route.

## Mechanical dynamics

`dynamics` declares positive `time_step_s`, integer `time_steps`, and optional global
`initial_velocity_m_s` (default zero). Every material requires density. Native implicit
`*DYNAMIC,DIRECT` integrates the equation of motion at the requested fixed increments;
existing displacements/loads retain CalculiX's native step loading convention. When
`nonlinear` is also supplied, the fixed physical time schedule replaces its static
load-increment sizes; `large_deformation` and the maximum-increment budget still apply. Initial
velocity is prescribed before the step; it is not a repeatedly imposed velocity BC.
No explicit dynamics, modal solver, damping or arbitrary load-history interface is
advertised by this route. Dynamic thermal coupling rejects.

The adapter checks native `analysis.sta` for every requested physical increment and final
duration. `increments.json` and report `increments` retain the time schedule; `time_unit`
is seconds for dynamics and load factor for static steps. FRD/DAT retain native increment
results; `results.vtu` selects the final fields. Dynamic results do not claim temporal
adequacy or a static-force equilibrium pass. A dedicated energy/momentum and time-step
qualification is still needed for a general dynamic adequacy certificate.

## Steady thermal coupling

`thermal` adds `conductivity_w_mk`, `expansion_per_k`, `reference_temperature_k`, named
`temperatures` in K and optional `heat_loads` in W to the structural request. Native
`*COUPLED TEMPERATURE-DISPLACEMENT,STEADY STATE` solves conduction and thermomechanical
response on the same mesh, using reference initial temperature, isotropic conductivity
and isotropic thermal expansion. Temperature, heat-flux, stress and displacement fields
are retained together; heat balance is checked separately and can fail overall balance.
This does not advertise transient heat capacity, convection, radiation or coupled fluid
heat transfer. Orthotropic stiffness does not imply orthotropic thermal expansion.

## Evidence, failure and acceptance

Keep existing job cancellation, immutable publication, units, mesh quality and refinement
checks. Solver success additionally requires completion of the requested load step or
physical duration from native status records. Failed meshes, nonconvergence or exhausted
increment budgets retain diagnostics and do not publish partial selected fields.

Static nodal sums in reference coordinates are not a valid general certificate for
inertia, contact or large deformation. For those requests conservation and solution
adequacy remain `not_evaluated` rather than borrowing the linear static check. Native
convergence remains visible. Orthotropic/pressure linear cases can use the existing
three-mesh verification route with unchanged balance and stability thresholds.

Required real-library fixtures in `tests/test_engineering_materials.py`:

1. Orthotropic axial extension and a 90-degree material rotation give E1/E2 stiffness.
2. A bonded 0/90 two-ply bar and an eight-ply coupon with 0.125 mm plies give the
   analytical sum of ply axial reactions. Synthetic reference constants are not a
   material datasheet or strength certification.
3. Native pressure on X/Y/Z end faces gives the analytical force and displacement.
4. Bilinear plasticity matches the uniaxial hardening reference away from the clamp.
5. Small and 20% finite extension match the St. Venant–Kirchhoff reference.
6. A 300–400 K bar gives free expansion and blocked axial thermal stress away from
   local transverse restraint; native heat balance passes.
7. Initial-velocity dynamics matches the free-end wave propagation reference before
   clamp reflections arrive and records every requested physical increment.
8. Two bodies close a gap and transmit the expected compressive force; separated
   bodies transmit no adhesive force.
9. Three-mesh orthotropic pressure verification passes conservation and stability.
10. Invalid laminate extent and an exhausted increment budget retain diagnostics,
    preserve the revision and allow a corrected request.

Contract tests reject unstable materials, bad frames, nonfinite data, missing density,
ambiguous model choices, incompatible combinations and invalid body/region references.
Required native analysis CI includes these fixtures; local results never imply remote CI
has passed. Cross-combination and production-design validity require their own evidence.

References: CalculiX [elasticity](https://www.feacluster.com/CalculiX/ccx_2.18/doc/ccx/node260.html),
[contact pairs](https://feacluster.com/CalculiX/ccx_2.18/doc/ccx/node236.html),
[penalty behavior](https://www.feacluster.com/CalculiX/ccx_2.18/doc/ccx/node337.html),
[field output](https://www.feacluster.com/CalculiX/ccx_2.18/doc/ccx/node265.html),
and the pinned [2.21 manual](https://www.dhondt.de/ccx_2.21.pdf).


Local qualification record · 2026-10-18: all 18 material/load native cases passed
(17-case suite in 62.91 seconds, additional thin-ply case in 10.68 seconds); the final
body-index contract was also rechecked with both native contact cases. The affected
analysis/job/optimization regression passed 56 tests in 480.13 seconds, excluding the
previously qualified long smooth-inlet three-mesh fluid case. Contract/verification
checks passed 76 tests. Ruff formatting/linting, strict mypy and diff whitespace checks
passed. Viewer, unrelated geometry suites, and the long fluid acceptance rerun were not
run for this slice. Remote CI status is not inferred from these local runs.
