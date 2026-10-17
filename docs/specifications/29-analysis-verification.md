# 29 — Mesh refinement and numerical solution evidence

Extends the existing structural, thermal and internal-fluid operations from [28](28-meshing-and-linear-analysis.md). No new solver, mesher, numerical recovery algorithm or execution framework. Gmsh, CalculiX, SU2, NumPy and VTK retain their existing responsibilities.

## Request and comparison

Each analysis accepts optional `verification`:

```json
{
  "mesh_sizes_mm": [10, 5, 2.5, 1.25],
  "balance_relative_tolerance": 0.01,
  "balance_absolute_tolerances": {"N": 1e-10, "N·m": 1e-10},
  "quantities": [{
    "name": "tip_z",
    "field": "DISP",
    "component": 2,
    "reduction": "minimum",
    "unit": "m",
    "relative_tolerance": 0.02,
    "absolute_tolerance": 1e-8,
    "minimum": -0.000022,
    "maximum": -0.000018
  }]
}
```

Transient SU2 adds an explicit time-step sequence and an optional reduction over physical time:

```json
{
  "time_step_refinement_factors": [1, 2, 4],
  "quantities": [{
    "name": "peak_pressure",
    "field": "Pressure",
    "unit": "Pa",
    "reduction": "maximum",
    "time_reduction": "maximum",
    "relative_tolerance": 0.02
  }]
}
```

Factors start at 1 and strictly increase. Each run divides the requested physical time step by
its factor and multiplies the number of steps by that factor, preserving the same simulated
duration. `time_reduction` is `final` (default), `minimum` or `maximum`; the spatial reduction
still applies within each saved step. Report the selected physical step and time. Every temporal
level is archived under `temporal/level_NNN/`. The sequence is only valid for transient fluid
analysis. With both studies requested, mesh refinement runs at the original step size, then
time-step refinement runs on the finest requested mesh.

Temporal adequacy uses the same absolute/relative observable comparison and requires two final
successive passing comparisons. It also requires increasing factors, unchanged mesh/source/runtime,
identical physical duration, converged inner residuals and passing conservation at every level.
This is stability evidence for the declared time observables; it is not an extrapolated error
bound. Spatial and temporal adequacy remain separate. A transient solution passes overall only
when both are established. Either missing study leaves overall transient adequacy
`not_evaluated`; a failed study or solver/conservation check makes it fail.

The optional mesh sequence has at least three strictly decreasing positive sizes; the first equals the operation's `size_mm`. Omitting it runs one mesh with quantity/limit checks. Quantities have unique names and select an available nodal field, zero-based component or `"magnitude"`, global minimum/maximum, and that field's exact reported unit. NumPy performs component/magnitude reductions. Magnitude is an absolute scalar value or Euclidean three-vector norm; tensor-component norms are rejected and must not masquerade as von Mises or another stress invariant. Unsupported fields, units and components fail explicitly. Quantity bounds and absolute differences use the declared field unit; relative differences are dimensionless. There is no conversion of requested tolerances or change of solver method.

All levels analyze the same authoritative STEP bytes, revision, materials, loads, boundaries and solver settings. Only mesh size changes. Each level gets an isolated native run with the existing timeout/memory/element limits. Retain every request, native mesh/deck, solver history/log, fields, runtime inventory, exact executed worker script and source checksum under `refinement/level_NNN/` in the ordinary checksummed delivery package. Selected top-level mesh, input and field artifacts are from the finest requested level. Original study arguments remain intact. Source/worker/library/OS runtime identity must match across levels.

Compare successive quantities using `abs(fine - coarse) <= absolute_tolerance + relative_tolerance * max(abs(coarse), abs(fine))`; zero/zero is zero relative change. Mesh adequacy passes only when element counts strictly increase, the final **two** successive comparisons pass for every declared quantity, and every level meets solver-convergence and conservation checks with a consistent source/runtime identity. Report measured changes and allowed differences. This is evidence of stability of selected quantities on the requested mesh sequence, not a Richardson/GCI estimate, asymptotic-range proof or global error bound. Singular stress maxima and unresolved small features can fail; no automatic smoothing, coarsening or alternate quantity is substituted.

## Solution and requirements evidence

Keep process success, solver completion, residual convergence, mesh quality, mesh adequacy, solution adequacy and requirement satisfaction separate:

- CalculiX must complete its supported linear static/steady step without errors. Reports identify this convergence method; no unsupported nonlinear residual certification is inferred.
- Sum CalculiX nodal force/heat-flow output for global balance; structural runs also sum native nodal force moments about the origin using NumPy. Output units are N, N·m or W. These are global checks, not elementwise error estimators.
- SU2 retains every active pressure, velocity and selected turbulence equation residual. Steady convergence requires all active residuals at or below `residual_target_log10` (default −8). Transient completion retains its existing `time_domain_completed` state and separately reports the final inner residuals for **every** physical step; completion alone cannot imply converged inner steps.
- SU2's native `MARKER_ANALYZE` integrations supply signed per-port mass flows in kg/s. SU2's convention is positive inward. Check global mass balance and intended net port directions; transient evidence includes a balance for each physical step. These marker integrals measure the exported physical flow, so residual convergence can coexist with a failed conservation check. The current check is global across volumes, not a separate balance certificate for each disconnected component.
- Balance scale is half the Euclidean norm of the componentwise sums of absolute contributions. Require absolute imbalance <= the unit-specific absolute tolerance + relative tolerance × scale. Default relative tolerance is 1%; absolute defaults are 1e-10 N/N·m/W and 1e-12 kg/s. Inputs key absolute tolerances by unit; reports include net, scale, convention and thresholds. Zero throughput is not accepted as valid inlet/outlet flow.
- `solution_adequacy` passes only when convergence, conservation and mesh adequacy pass for the declared spatial quantities. Transient solutions also require the requested temporal study. Any failed numerical check makes it fail; missing spatial or temporal evidence remains `not_evaluated`. Turbulence wall resolution, modeling assumptions, constitutive validity, local singularities and operating-condition suitability are outside this numerical pass.
- Optional minimum/maximum quantity limits produce separate `requirement_checks` and `requirement_satisfaction`, scoped to **only** those supplied limits. No supplied limits means `not_evaluated`. A limit pass is not design approval and does not override inadequate numerical evidence.

SU2 FDS accepts explicit `spatial_order: 1|2`, default 2. First order disables MUSCL; second order enables it with the requested existing slope limiter. No automatic fallback changes accuracy. The angled branch fixture improves all-equation residual convergence from the former second-order/1,000-iteration run to a converged explicitly requested first-order/2,500-iteration run at unchanged −8 target. Its intentionally coarse mesh **still fails mass balance** and must report failed solution adequacy. This fixture qualifies honest convergence improvement and rejection of inadequate flow, not an engineering-approved branching design. Independent VTK port-surface integration checks native SU2 flux units/signs.

## Explicit flow mesh and gradient controls

Fluid requests optionally accept `wall_refinement` with `size_ratio` strictly between 0 and 1,
positive `transition_distance_mm`, and `sampling` from 2 to 1000 (default 100). Gmsh's native
Distance field samples the selected no-slip wall surfaces; a Threshold background field
requests `size_mm * size_ratio` at the sampled wall, increasing to `size_mm` at the declared
transition distance. Native sampling and tetrahedral meshing determine the actual sizes;
these are sizing targets, not guaranteed edge lengths. The region selections, units, quality
checks and resource budgets remain in force. No wall refinement is applied unless requested.
A spatial study keeps the ratio and physical transition distance fixed while decreasing
`size_mm`, so both wall and bulk sizing targets decrease. This is isotropic tetrahedral
refinement, not a prismatic boundary-layer mesh or a wall-y-plus certificate.

`gradient_method` explicitly selects SU2 `GREEN_GAUSS` (existing default) or
`WEIGHTED_LEAST_SQUARES`. The requested method and wall sizing are retained in measurements,
request archives and native configurations/worker source. They never change automatically
on failure and do not relax residual, balance or adequacy tolerances. A single run still
cannot pass mesh adequacy. Adjoint runs inherit the same explicit primal configuration.

Acceptance: a real Gmsh/SU2 duct comparison preserves analytic domain volume/bounds, retains
both requested reconstruction methods and produces shorter surface edges and more volume
elements with wall refinement. Invalid ratios, distances, sampling and methods fail at the
contract boundary. Existing coarse branch and transient rejection cases remain valid;
these controls alone do not qualify an adequate branching or turbulent design.

Native sizing follows [Gmsh Distance and Threshold fields](https://gmsh.info/doc/texinfo/gmsh.html#Mesh-size-fields).

## Recovery and acceptance

Use existing MCP/HTTP analysis and Celery job entry points. Recommend queued execution for studies. Cancellation is checked during and between levels, stops the owned native process and prevents publication. Live polling renews the attempt lease; stale tokens and cancelled attempts cannot renew it. Worker loss still expires normally. A failed later level retains diagnostic inputs/logs, never publishes a partial selected solution, and allows correction/retry under the existing evidence transaction rules. Enforce the existing 256 MiB delivery budget while accumulating levels.

Required acceptance:

1. Real three-mesh axial/thermal runs meet 200 MPa / 400 K analytical expectations, pass balance and stability, retain all levels and select finest results. HTTP and idempotent replay preserve revision identity and package checksums.
2. Real four-mesh bending agrees with the beam reference within 5%, has two final successive changes within 2%, and passes force/moment balance.
3. Real fluid refinement retains all SU2 inputs/histories and rejects quantities that change beyond the requested tolerance. The angled branch tests both the original nonconverged case and explicitly converged first-order case, independently checks port integration and rejects failed mass balance.
4. A real transient study preserves physical duration, fixes mesh identity, reports peak-time evidence and rejects unstable quantities, changed runtime/source, nonconverged inner steps or failed balance. The current native duct fixture is expected to fail temporal stability and mass balance; this qualifies rejection, not a passing transient design. Spatial and temporal orchestration can be combined without mixing their comparison basis.
5. Stable values cannot hide nonconvergence, imbalance, repeated element counts, changed runtime/source identity, insufficient levels or nonfinite arithmetic. Single-mesh/transient completion never creates a false adequacy pass.
6. A real later-level mesh-budget failure publishes diagnostics without partial solution artifacts; cancellation/failure orchestration and attempt-lease renewal preserve recovery semantics.

Native tests run in the existing required Linux analysis CI job; local native results do not imply the remote job passed. Full production-design validation still requires appropriately chosen observables, boundary/material/model evidence and any necessary temporal, turbulence or component-local qualification.

Native SU2 configuration and output semantics follow the pinned [configuration template](https://github.com/su2code/SU2/blob/v8.5.0/config_template.cfg), [incompressible output](https://github.com/su2code/SU2/blob/v8.5.0/SU2_CFD/src/output/CFlowIncOutput.cpp), and [surface-flow output](https://github.com/su2code/SU2/blob/v8.5.0/SU2_CFD/src/output/CFlowOutput.cpp).

## Local qualification record · 2026-10-17

The preceding analysis-verification slice passed 440 tests in the broader regression run. For this temporal extension, all 82 affected native analysis, job, contract and adequacy tests passed in 252.74 seconds, including real SU2, Redis and MCP execution. After the final baseline-archive adjustment, the 39 contract/orchestration tests and the real transient SU2 case passed again. That transient fixture preserves duration and mesh identity but fails the declared pressure-stability check and mass balance, so it does not qualify an adequate transient design. Ruff formatting/lint, strict mypy and the diff whitespace check passed. Viewer source was unchanged; its build/browser checks were not repeated. Remote Linux CI has not been inferred from these local runs.


## Flow mesh-control qualification · 2026-10-18

The real native duct wall-refinement comparison passes: surface-edge median decreases by
more than 25%, volume element count increases, and analytic domain bounds and volume are
preserved. Both SU2 gradient selections execute with the requested native configuration.
This is a sizing/control qualification, not a new passing fluid-adequacy reference.

Exploratory angled-branch runs with weighted least-squares reconstruction at 5, 3 and 2 mm
still fail default mass balance; the 2 mm run converges but has about 24.3% imbalance.
First-order Green–Gauss with a 0.5 wall-size ratio and 2 mm transition distance also fails
balance at 3 and 2.5 mm; its 2 mm run exceeds the existing 150-second solver timeout and
returns diagnostic failure. No tolerances or method are changed in response. An adequate
branching-flow reference and turbulence wall-resolution evidence remain unfinished.

The affected analysis, optimization, contract, verification and job/recovery suites pass
locally with required native dependencies: 99 tests in 571.50 seconds. Ruff formatting,
lint, strict mypy and whitespace checks pass. Viewer code is unchanged; browser/build
checks were not repeated. These local results do not imply remote CI passed.
