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
- `solution_adequacy` passes only for the declared spatial quantities when convergence, conservation and mesh adequacy pass. Any failed numerical check makes it fail. Missing mesh evidence remains `not_evaluated`. Transient spatial studies can establish spatial stability, but overall transient adequacy remains `not_evaluated` without separate temporal evidence; failed inner convergence or balance still fails it. Turbulence wall resolution, modeling assumptions, constitutive validity, local singularities and operating-condition suitability are outside this numerical pass.
- Optional minimum/maximum quantity limits produce separate `requirement_checks` and `requirement_satisfaction`, scoped to **only** those supplied limits. No supplied limits means `not_evaluated`. A limit pass is not design approval and does not override inadequate numerical evidence.

SU2 FDS accepts explicit `spatial_order: 1|2`, default 2. First order disables MUSCL; second order enables it with the requested existing slope limiter. No automatic fallback changes accuracy. The angled branch fixture improves all-equation residual convergence from the former second-order/1,000-iteration run to a converged explicitly requested first-order/2,500-iteration run at unchanged −8 target. Its intentionally coarse mesh **still fails mass balance** and must report failed solution adequacy. This fixture qualifies honest convergence improvement and rejection of inadequate flow, not an engineering-approved branching design. Independent VTK port-surface integration checks native SU2 flux units/signs.

## Recovery and acceptance

Use existing MCP/HTTP analysis and Celery job entry points. Recommend queued execution for studies. Cancellation is checked during and between levels, stops the owned native process and prevents publication. Live polling renews the attempt lease; stale tokens and cancelled attempts cannot renew it. Worker loss still expires normally. A failed later level retains diagnostic inputs/logs, never publishes a partial selected solution, and allows correction/retry under the existing evidence transaction rules. Enforce the existing 256 MiB delivery budget while accumulating levels.

Required acceptance:

1. Real three-mesh axial/thermal runs meet 200 MPa / 400 K analytical expectations, pass balance and stability, retain all levels and select finest results. HTTP and idempotent replay preserve revision identity and package checksums.
2. Real four-mesh bending agrees with the beam reference within 5%, has two final successive changes within 2%, and passes force/moment balance.
3. Real fluid refinement retains all SU2 inputs/histories and rejects quantities that change beyond the requested tolerance. The angled branch tests both the original nonconverged case and explicitly converged first-order case, independently checks port integration and rejects failed mass balance.
4. Stable values cannot hide nonconvergence, imbalance, repeated element counts, changed runtime/source identity, insufficient levels or nonfinite arithmetic. Single-mesh/transient completion never creates a false adequacy pass.
5. A real later-level mesh-budget failure publishes diagnostics without partial solution artifacts; cancellation/failure orchestration and attempt-lease renewal preserve recovery semantics.

Native tests run in the existing required Linux analysis CI job; local native results do not imply the remote job passed. Full production-design validation still requires appropriately chosen observables, boundary/material/model evidence and any necessary temporal, turbulence or component-local qualification.

Native SU2 configuration and output semantics follow the pinned [configuration template](https://github.com/su2code/SU2/blob/v8.5.0/config_template.cfg), [incompressible output](https://github.com/su2code/SU2/blob/v8.5.0/SU2_CFD/src/output/CFlowIncOutput.cpp), and [surface-flow output](https://github.com/su2code/SU2/blob/v8.5.0/SU2_CFD/src/output/CFlowOutput.cpp).

## Local qualification record · 2026-10-17

The full regression run passed 440 tests with native analysis, OpenCASCADE, OpenVDB, offscreen rendering and Redis jobs required. After the final evidence/contract additions, the complete affected analysis, job, contract and verification suites passed 72 tests against the final code, including real solver/Redis/MCP execution. The current repository collects 449 tests; these two run counts overlap and must not be added as distinct tests. Ruff formatting/lint and strict mypy passed. Viewer source was unchanged; a separate viewer build/browser run was not repeated for this slice. Remote Linux CI has not been inferred from these local runs.
