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
- `solution_adequacy` passes only when convergence, conservation and mesh adequacy pass for the declared spatial quantities. Transient solutions also require the requested temporal study. SA/SST additionally require declared wall-resolution criteria and passing native SU2 `Y_Plus` evidence at every saved physical step; absent criteria leave adequacy `not_evaluated`. Any failed numerical check makes it fail; missing spatial or temporal evidence remains `not_evaluated`. These checks do not validate turbulence-model assumptions, constitutive validity, local singularities or operating-condition suitability.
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
contract boundary. Isotropic mesh sizing does not create a boundary-layer mesh; a separate
native wall-output check is required for RANS resolution evidence.

## Turbulent wall-resolution and transient flow evidence

SA/SST requests may declare `wall_resolution`:

```json
{
  "treatment": "standard_wall_function",
  "minimum_y_plus": 5,
  "maximum_y_plus": 350
}
```

The worker reads SU2's native `Y_Plus` field on the plotted no-slip wall. It reports raw
minimum/maximum, p05/median/p95 of positive values, evaluated and zero-valued sample counts,
criteria, and steady/transient time scope. Zero values are reported and excluded from band
statistics because SU2 emits them at wall-wall intersection vertices, where no unique wall
normal exists. A declared minimum is checked against positive-sample p05 and the declared
maximum against the maximum positive sample. `standard_wall_function` selects SU2's native
wall treatment; `integrate_to_wall` does not. For transient RANS, the criterion must pass at
every physical step. The bands are caller-declared acceptance criteria, not universal y-plus
limits or turbulence-model validation.

For transient studies that explicitly request only final-time observables, SU2 writes the final
volume field per temporal level while preserving every physical-step residual, mass-balance
record and history. Requests without declared observables preserve the existing per-step volume
outputs. Time-minimum/maximum observables require a volume field at every step. Turbulent wall
resolution output remains per step. The report records the actual final physical time even when
only that final volume field is archived.

Wall-compatible rectangular-biquadratic inlet profiles are accepted for laminar steady or
transient flow. They are fixed in time and sampled on each generated inlet mesh. Turbulent
profile combinations remain unsupported. This enables a controlled laminar start-up benchmark
without changing boundary data automatically.

Native sizing follows [Gmsh Distance and Threshold fields](https://gmsh.info/doc/texinfo/gmsh.html#Mesh-size-fields).

## Recovery and acceptance

Use existing MCP/HTTP analysis and Celery job entry points. Recommend queued execution for studies. Cancellation is checked during and between levels, stops the owned native process and prevents publication. Live polling renews the attempt lease; stale tokens and cancelled attempts cannot renew it. Worker loss still expires normally. A failed later level retains diagnostic inputs/logs, never publishes a partial selected solution, and allows correction/retry under the existing evidence transaction rules. Enforce the existing 256 MiB delivery budget while accumulating levels.

Required acceptance:

1. Real three-mesh axial/thermal runs meet 200 MPa / 400 K analytical expectations, pass balance and stability, retain all levels and select finest results. HTTP and idempotent replay preserve revision identity and package checksums.
2. Real four-mesh bending agrees with the beam reference within 5%, has two final successive changes within 2%, and passes force/moment balance.
3. Real fluid refinement retains all SU2 inputs/histories and rejects quantities that change beyond the requested tolerance. The angled branch tests both the original nonconverged case and explicitly converged first-order case, independently checks port integration and rejects failed mass balance.
4. A laminar duct start-up case passes three time-step levels at 0.01/0.005/0.0025 s over 0.2 s, all-step residual and 1% mass-balance checks, and the square-duct pressure-drop reference within 15%. Its spatial adequacy remains `not_evaluated`; the separate coarse transient rejection fixture remains required.
5. The turbulent duct wall-function study records native y-plus evidence and rejects its fine-mesh levels because they fail the unchanged 1% mass-balance and declared observable-stability checks. This qualifies wall reporting and honest rejection, not a passing turbulent reference. A passing mesh-stable turbulent reference remains unqualified.
6. Stable values cannot hide nonconvergence, imbalance, repeated element counts, changed runtime/source identity, insufficient levels or nonfinite arithmetic. Single-mesh/transient completion never creates a false adequacy pass.
7. A real later-level mesh-budget failure publishes diagnostics without partial solution artifacts; cancellation/failure orchestration and attempt-lease renewal preserve recovery semantics.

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
branching-flow reference remains unfinished; subsequent work records native RANS wall
resolution but does not qualify a passing turbulent design.

The affected analysis, optimization, contract, verification and job/recovery suites pass
locally with required native dependencies: 99 tests in 571.50 seconds. Ruff formatting,
lint, strict mypy and whitespace checks pass. Viewer code is unchanged; browser/build
checks were not repeated. These local results do not imply remote CI passed.


## Qualified smooth-inlet branching flow · 2026-10-18

The initial abrupt uniform-inlet/coarse-mesh branch fixture remains a rejection case.
A second qualification uses the same angled CAD passage and fluid properties with a
wall-compatible declared inlet profile. It does not silently replace the user's boundary
conditions. Arbitrary branching designs still require their own evidence.

`FluidBoundary.velocity_profile` optionally declares a `rectangular_biquadratic` profile:

```json
{
  "velocity_m_s": [2.25, 0, 0],
  "velocity_profile": {
    "center_mm": [0, 5, 5],
    "axis_u": [0, 1, 0],
    "axis_v": [0, 0, 1],
    "half_widths_mm": [5, 5]
  }
}
```

The velocity vector is the **peak** vector when a profile is supplied. The declared scale
is `(1-u²)(1-v²)` in the normalized rectangular frame; its area mean is 4/9 of the peak.
This example therefore has mean speed 1 m/s and prescribed volume flow 1e-4 m³/s through
a 10 mm square. This is boundary data, not an engine-computed fluid solution. NumPy's
polynomial evaluator samples it at Gmsh's actual inlet nodes; SU2's native `inlet.dat`
reader applies the resulting data. Each mesh regenerates its own coordinate-matched input.

Profile axes must be orthonormal and tangent to the selected plane; the center must lie
on that plane. Selected inlet nodes must fit the profile's declared rectangle, and the
profile must vanish where the inlet meets the no-slip wall (dimensionless roundoff
tolerance 1e-8). Invalid frames fail validation; geometry/profile incompatibility fails
meshing with diagnostic artifacts and no partial result. When any inlet uses a profile,
the native file also retains the declared uniform data for other inlets. Profile inputs,
sampling metadata, exact worker source and native file remain in the checksummed package.
The qualified profile scope is steady and transient laminar flow; turbulent profiles and
profile-based adjoint derivatives reject explicitly pending their own qualification.
Existing uniform-boundary turbulent/transient and FFD-adjoint support is unchanged.

The native SU2 `VENKATAKRISHNAN_WANG` limiter is explicitly selectable. A steady initial
velocity is also selectable through the existing `initial_velocity_m_s`; it is an initial
guess, not a boundary condition. The qualification uses second-order FDS, Green–Gauss,
Wang limiting, initial velocity [1,0,0] m/s, CFL 500, residual target -12 and 2,500 maximum
iterations. It requests meshes [0.75,0.65,0.55] mm, 600,000 elements and a 480-second solver
budget. Node, CPU, memory and aggregate evidence limits remain enforced. These settings
are explicit; there is no automatic solver tuning, tolerance relaxation or method fallback.
The ordinary default residual target remains -8. Small SI flow rates can require a
stricter absolute native residual target; residual convergence alone remains insufficient.

Steady runs write volume fields at their final solution instead of overwriting large
volume files every iteration; native history still retains iterations and final fields
remain mandatory. Transient runs retain every volume step when a temporal minimum or maximum
is requested; final-only observables retain the final volume field and the full per-step history.

Acceptance requires all three levels to converge at -12, pass the unchanged 1% mass
balance limit, and pass both final pressure-peak and velocity-peak changes at the unchanged
2% default. Independently integrated VTK port fluxes must match native SU2 marker integrals;
the inlet also matches the analytic 1e-4 kg/s profile flow within 1% for density 1 kg/m³.
Frames, unsupported combinations, file values, invalid resource budgets and incompatible
wall profiles have explicit rejection/recovery tests. The original inadequate case must
continue to fail adequacy. A numerical pass remains scoped to its supplied quantities,
not a global error bound or engineering approval.

Local three-mesh evidence: mass imbalances 0.1270%, 0.0260%, 0.0393%; pressure maxima
49.07994, 48.62466, 48.22812 Pa (successive changes 0.9276%, 0.8155%); velocity maxima
2.28883, 2.27212, 2.27333 m/s (changes 0.7302%, 0.0531%). All selected numerical checks pass.
The final native acceptance rerun passed in 854.76 seconds and reproduced these values.
The affected native analysis/optimization/job regression run passed 99 tests; additional
checks passed 60 contract/verification tests, three native inlet-profile value/recovery
cases and the profile-adjoint rejection case. Ruff formatting/linting and strict mypy
passed. Viewer and unrelated native geometry suites were not rerun for this slice.

Native data format and limiter behavior follow the pinned
[SU2 configuration template](https://github.com/su2code/SU2/blob/v8.5.0/config_template.cfg)
and [native inlet data handling](https://github.com/su2code/SU2/blob/v8.5.0/SU2_CFD/include/solvers/CFVMFlowSolverBase.inl).

## Turbulent and transient qualification · 2026-10-18

`FluidArguments.wall_resolution` selects `integrate_to_wall` or SU2's native
`standard_wall_function` and provides an explicit y-plus band. The analysis worker now records
SU2's native wall field, reports positive-sample p05/median/p95 and maximum plus zero-valued
intersection counts, checks minimum against positive p05 and maximum against the maximum
positive sample, and makes missing/failed RANS wall evidence affect adequacy. For turbulent
transient runs the check covers every physical step. Zero samples remain visible in the report;
only their distribution statistic is excluded because they lie on wall-wall intersection
vertices. This is the measured wall-output evidence, not a boundary-layer mesh generator.

The real SST square-duct mesh study used `[2.5, 2.25, 2.0]` mm, CFL 50, second-order FDS with
the Wang limiter, target residual −6, and the declared y-plus band `[5, 350]`. All three levels
converged and passed that wall band. The coarse level's mass imbalance was 0.56%, while the two
finer levels were 3.46% and 1.40%; the pressure maxima changed 18.24% and 14.48%, and velocity
maxima 6.97% and 6.39%. The study and solution therefore fail adequacy. A mesh-stable, balanced
turbulent reference case remains unqualified; wall evidence or solver exit is not a substitute.

The transient reference is a 100 × 10 × 10 mm laminar duct with a fixed wall-compatible
rectangular-biquadratic inlet, density 1 kg/m³, viscosity 0.0025 Pa·s, and a 0.2 s physical
duration. SU2 passes factors `[1, 2, 4]` at 0.01, 0.005 and 0.0025 s with 400 inner iterations,
CFL 500 and the unchanged −8 residual target. Every physical step converges and has less than
1% mass imbalance; the largest per-step imbalances are 0.863%, 0.877% and 0.884%. Final pressure
and speed maxima change by less than 0.001% over both final successive pairs. The measured inlet
mass flow is 9.348e-5 kg/s against the analytic 1e-4 kg/s profile flow, and the independently
measured inlet/outlet pressure drop is 76.93 Pa against the fully developed square-duct
reference of 71.14 Pa (8.1% difference). This qualifies this fixed-mesh time-step study and its
laminar reference only; `solution_adequacy` correctly remains `not_evaluated` because no spatial
mesh-refinement study was requested.

Explicit final-only temporal observables now archive the final volume solution per level while
preserving all step residual, conservation and solver-history records; the initial volume snapshot
may also be emitted by SU2. Requests for time-minimum/maximum observables and transient requests
without declared observables retain every volume step.
The native tests verify both storage paths, preserve the existing unstable transient rejection
case, validate transient laminar profiles, and ensure a failed turbulent mesh study cannot pass.
The 64 contract/verification tests and seven selected real SU2 cases passed locally. Ruff format,
Ruff lint, strict mypy and whitespace checks passed. Broader job/recovery and the full native
analysis regression suites, viewer checks, and remote CI were not rerun for this slice.
