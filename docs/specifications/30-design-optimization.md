# 30 — Design optimization

Status: OpenMDAO parameter sweeps and bounded continuous COBYLA optimization are implemented. SU2 coefficient adjoints support steady laminar internal flow and FFD mesh variables; the pinned native gradient qualification remains DRAG-only. Confirmed SU2 shapes are transferred to faceted OpenCASCADE STEP. A 3D linear-static SIMP topology route uses pyMOTO, VTK and OpenCASCADE. This spec refines section 6 of the [master specification](master-specification.md).

## Parameter studies

Submit `optimization.sweep`, `optimization.minimize`, `optimization.adjoint` or `optimization.topology` through the queued analysis job API or MCP tool. Requests pin a workspace revision and authoritative CAD object. Sweeps evaluate 1–4 existing independent parameters with 2–8 values each. Continuous minimization uses OpenMDAO `ScipyOptimizeDriver` with COBYLA. Candidate analyses preserve their declared units, constraints and adequacy evidence; the source revision is not mutated or promoted.

## SU2 discrete adjoints

`optimization.adjoint` supports steady laminar internal flow and 1–8 distinct SU2 FFD control-point displacements. Supported force/moment coefficient responses are `DRAG`, `LIFT`, `SIDEFORCE`, `MOMENT_X/Y/Z` and `FORCE_X/Y/Z`. A request may minimize or maximize one coefficient and constrain up to twelve other coefficients. Coefficient constraints use unit `1`. Direct flow histories and the SU2 discrete-adjoint solve compute each requested response and its own gradient; OpenMDAO SLSQP receives these exact derivatives from `SU2_CFD_AD` and `SU2_DOT_AD`. Missing or nonfinite gradients stop the driver; there is no finite-difference or derivative-free fallback.

The flow analysis exposes `reference_area_m2`, `moment_reference_length_m` and `moment_reference_point_m` so force and moment coefficients have explicit normalization and reference coordinates. The default reference area and moment length are one square meter and one meter, with the origin at global zero; engineering requests should set values for their actual design.

The request supplies an axis-aligned FFD box in meters using SU2's eight-corner order; each design variable declares its `(i,j,k)` control point, unit displacement direction, initial value and meter bounds. The nested flow case must request at least three decreasing mesh sizes. Candidate evaluations use the finest declared mesh. The proposed candidate is rerun on every requested mesh; mesh quality, solver convergence, mass balance, every requested coefficient's successive changes, hard constraints and objective repeatability are checked before selection. The default relative mesh-change tolerance is 5%.

The pinned native centered finite-difference and queued three-mesh fixtures qualify only the DRAG coefficient path. Other force/moment gradients and coefficient constraints are implemented but remain unqualified until each response has an independent native derivative comparison. Turbulent, transient, inlet-profile, CalculiX and arbitrary CAD-feature adjoints remain unsupported. Every run still needs design-specific convergence, conservation and mesh-refinement evidence.

A confirmed deformed SU2 fluid-domain boundary can be sewn by OpenCASCADE and transferred to a faceted STEP B-Rep. This is an editable triangulated boundary with no original parametric feature history; the result represents the optimized fluid-domain volume, not the surrounding material part. A failed sewing or STEP round-trip is reported as a transfer failure. The source CAD and revision remain unchanged.

## Library-backed topology optimization

`optimization.topology` uses pyMOTO's SIMP compliance formulation, density filter and MMA optimizer on a voxelized 3D CAD solid. It accepts one measured isotropic material, linear-static nodal forces, planar zero-displacement supports, a target material volume fraction, voxel spacing, filter radius, density contour threshold and iteration limit. The required support and load voxels remain solid. The request's existing structural element/node limits cap the voxel domain.

The operation exports the optimized density field as VTI and the threshold surface as an OpenCASCADE faceted STEP B-Rep. pyMOTO performs voxelization, elastic analysis, sensitivities and optimization; VTK extracts the threshold surface; OpenCASCADE sews and validates the resulting solids. The reported SIMP compliance is an optimization response. The exported shape's independent CalculiX mesh adequacy, stress criteria, fatigue and manufacturing checks are `not_evaluated`; reanalyze and inspect the result before engineering use. The source revision is never changed or automatically promoted.

The topology route does not currently accept orthotropic/anisotropic or laminate materials, nonzero prescribed displacements, pressure, contact, nonlinear/dynamic/thermal cases, fluid loads, or nonplanar region selectors. Its STEP faces are triangulated, with no feature history. It reports unsupported combinations explicitly rather than substituting a different optimization method.

## Candidate lifecycle and evidence

Failed analyses and candidates that fail requested adequacy or hard constraints cannot be selected. Optimization reports retain driver status, candidate feasibility, response quantities, gradients, library versions and source revision. Packages preserve solver inputs, meshes, density fields, shape transfers and diagnostics under the 256 MiB evidence limit. Results are revision-pinned evidence, not design mutations.

No optimizer silently changes the requested method. OpenMDAO coordinates the design loop but does not supply missing derivatives or numerical adequacy. The capability registry records the native scope of each backend and checks runtime dependency versions.

## Acceptance

- Real OpenMDAO tests exercise explicit DOE candidates, COBYLA, exact objective derivatives and distinct exact constraint gradients against independent analytic functions.
- A native SU2 fixture checks DRAG FFD sensitivity against centered finite differences and confirms a selected design across the requested mesh sequence. Additional coefficients need their own derivative fixtures before being considered qualified.
- A real pyMOTO/VTK fixture verifies finite positive compliance, an achieved material fraction within 1% of target, closed threshold geometry, OpenCASCADE STEP round-trip, packaged VTI/STEP artifacts and an unchanged source revision.
- Invalid load regions, unsupported structural models, rigid-body mechanisms, over-budget voxel domains, cancellation, backend failures and invalid STEP conversions produce actionable failures without partial design mutation.

## Dependency and method references

OpenMDAO provides DOE drivers and the SciPy optimizer wrapper: [DOE drivers](https://openmdao.org/newdocs/versions/latest/features/building_blocks/drivers/doe_driver.html), [ScipyOptimizeDriver](https://openmdao.org/newdocs/versions/latest/features/building_blocks/drivers/scipy_optimize_driver.html). SU2 documents [multi-objective shape design](https://su2code.github.io/tutorials/Multi_Objective_Shape_Design/) and reverse-mode [adjoint FFD workflows](https://su2code.github.io/tutorials/Coupled_RHT_Adjoint/). pyMOTO provides the [SIMP compliance example](https://pymoto.readthedocs.io/en/latest/auto_examples/topology_optimization/ex_compliance.html) and [voxel-domain API](https://pymoto.readthedocs.io/en/latest/modules.html). pyMOTO is pinned to 2.0.1; OpenMDAO 3.45.1, SciPy 1.18.1, PyVista 0.49.1 and VTK 9.7.1 are pinned in the optional optimization extra and engineering lock.
