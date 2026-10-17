# 30 — OpenMDAO design exploration

Status: parameter sweeps and bounded continuous derivative-free optimization are implemented through OpenMDAO. Adjoint optimization remains explicitly unsupported until geometry, meshing and solver sensitivities form a qualified derivative path. This spec refines section 6 of the [master specification](master-specification.md).

## Contract

Submit `optimization.sweep` or `optimization.minimize` through the existing queued analysis job API or MCP tool. Requests pin a workspace revision and authoritative CAD object; name an existing independent design parameter, its unit, and candidate values or bounded continuous range; declare an existing analysis operation, a declared verification quantity as objective, response constraints with matching units, and an evaluation budget. Sweeps accept 1–4 variables with 2–8 values each and evaluate their Cartesian product. Continuous variables accept 1–4 bounded values and use OpenMDAO `ScipyOptimizeDriver` with COBYLA, scaled to each declared interval. The driver stops at a 1% normalized design-range tolerance or the evaluation budget, whichever comes first. The maximum driver budget is 24 evaluations.

The nested analysis must explicitly request at least three decreasing mesh sizes. Transient fluid studies also request time-step refinement. Responses must be declared analysis verification quantities so each reported value has its existing solver, unit, tolerance and adequacy evidence. A response constraint's unit must exactly match that quantity's declared unit.

## Candidate lifecycle and evidence

Each candidate is rebuilt in an isolated temporary engine by changing its declared parameters on a forked revision, then evaluated through the selected native analysis adapter. The source revision and main pointer remain unchanged. Failed analyses and candidates that fail solution adequacy or hard constraints are infeasible; they remain in the report with failure details. The optimizer may report an unsuccessful termination when its budget is exhausted, even when it found an incumbent. The report preserves both driver termination and candidate feasibility.

Select the best feasible candidate according to the requested objective direction, then independently rerun it and compare its objective against the declared numerical tolerance. Mark it `best_candidate_confirmed` only if the confirmation remains feasible and stable. No feasible candidate or failed confirmation produces no selected candidate. Persist the report and solver packages as revision-pinned evidence; enforce a 256 MiB aggregate evidence limit.

COBYLA is continuous and derivative-free; it does not make discrete, topology-changing or generally non-smooth design changes valid. This first route optimizes only independent scalar parameters that already drive supported parametric rebuild history. No automatic bounds, constraint relaxations, method substitution or design promotion occur. The user can inspect and promote a candidate through the existing revision lifecycle.

Adjoint requests return `unsupported_operation`; they never fall back to COBYLA or finite differences. The current SU2 build disables automatic and direct differentiation, and the end-to-end derivative chain is not qualified. Add an adjoint route only after real sensitivity checks against independent numerical comparisons over the full geometry-to-solver path.

## Acceptance

- Real OpenMDAO tests exercise explicit DOE candidates and COBYLA against independent analytic objectives, with observed evaluation counts inside the declared driver budget.
- A qualified native integration sweep rebuilds a parameterized CAD part, runs mesh-refined analyses through the isolated solver, enforces a unit-bearing response limit, confirms the selected candidate, and leaves the source revision unchanged.
- Invalid parameters, mismatched units, unverified responses, inadequate analyses, worker failures, cancellation, and absent OpenMDAO dependencies fail with actionable job evidence and no partial design mutation.
- The adjoint registry entry and execution endpoint report unsupported with the qualification reason.

## Dependency and method references

OpenMDAO provides DOE drivers and the SciPy optimizer wrapper used here: [DOE drivers](https://openmdao.org/newdocs/versions/latest/features/building_blocks/drivers/doe_driver.html), [ScipyOptimizeDriver](https://openmdao.org/newdocs/versions/latest/features/building_blocks/drivers/scipy_optimize_driver.html). The application pins OpenMDAO 3.45.1 and SciPy 1.18.1 in its optional `optimization` extra and engineering lock.
