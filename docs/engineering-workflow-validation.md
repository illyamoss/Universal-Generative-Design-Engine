# Engineering workflow repair evidence

Validated locally on 2026-10-19 against the three design-task reports. Implementation
contract: [38 — Engineering workflow reliability](specifications/38-engineering-workflow-reliability.md).
Existing accepted design geometry was preserved. These results qualify the exercised
routes and cases, not arbitrary mechanisms or manufacturing release.

| Reported problem | Reproduction and result |
| --- | --- |
| Four-bar loses loop closure over a revolution | Corrected Chrono body ordering and joint-stop solver semantics. Replayed the original 16-part assembly for 14,400 solver steps and 73 samples. Maximum translation residual was 7.76e-17 m, orientation residual 1.82e-6 rad; both pass existing tolerances. |
| Motion collision checks fail | The original assembly passes all 8,760 sampled pair checks after the motion correction. Native contact-volume roundoff is normalized within the existing 1e-6 mm³ tolerance. This establishes sampled-pose clearance only. |
| Ordinary plate flanks fail CNC screening | Added outward tangent cutter placement. A real Trimesh plate passes the two-sided screen; the existing narrow-pocket case still rejects an oversized cutter. This remains screening, not a machining program. |
| Manifold derived mesh reports open boundaries | Eight zero-area triangles in the CAD STL were the cause. Removing only degeneracies yields a closed 17,206-triangle mesh. The source B-Rep is unchanged. |
| Minimum wall not evaluated throughout | Increased explicit sampling capacity. Evaluating every manifold triangle centroid finds a minimum sampled wall of 0.116234 mm against the required 2 mm: a genuine design failure. New reports identify the minimum point and undersize faces. Discrete coverage is not an analytic global minimum. |
| Docker/broker unavailable | Added actual runtime discovery/readiness, including standard macOS Docker paths. Verified cached solver image, Docker daemon, Redis and an analysis worker. `./start.sh --analysis` starts all services; `--workers` supports an existing server. |
| Coplanar outlets cannot be distinguished by plane | Added independent centroid selectors and tolerance. Real Gmsh regression distinguishes two coplanar outlets and preserves face-count validation. |
| Complex editable models hit a 32-operation ceiling | Replaced the count ceiling with a 300-second replay budget and existing native watchdogs. More than 40-operation histories rebuild; timeout preserves the accepted revision. |
| Detached fluid cutter might become stale | Independently replayed the actual manifold in an isolated copy: fluid gained 74.494421 mm³ and solid lost 74.494443 mm³ after the same parameter edit. This dependency already worked; a native regression now protects it. |
| Polygonal round passages | Added an explicit analytic circular sweep profile. Native OpenCASCADE quarter-torus volume and bounds pass independent expectations. Existing geometry is not silently remodeled. |

## Remaining design failures

Restoring runtime services allowed the original manifold to reach native meshing. Its
mesh failed the existing quality gate before CFD. No pressure-loss improvement, outlet
balance, mesh-converged result or optimization success is claimed. Numeric mesh-rejection
diagnostics now expose the measured quality and required threshold. A tested alternate
mesh optimization route did not fix this geometry and was not shipped.

The manifold still fails its wall requirement and selected unsupported-overhang check.
Its shoulders and thin regions need a deliberate geometry revision before a trustworthy
flow study. The bracket's original upright/envelope conflict was a design-input issue;
these repairs do not constitute structural qualification or machining release of it.

## Checks performed

- A broad native regression run passed 163 tests across runtime, delivery, parameters,
  advanced assemblies, project structure, batches and advanced CAD.
- Six final focused regressions passed for runtime failure handling, finite revolute
  stops and detached Boolean replay. The real Gmsh coplanar-outlet regression passed
  separately with Docker access; its sandbox-only attempt skipped, rather than qualifying it.
- The existing native square-duct pressure-drop reference and real Redis/worker replay
  and duplicate-delivery regression also passed during this repair.
- Ruff formatting/lint, strict mypy, launcher syntax and whitespace checks passed.
- An isolated `--analysis` launch served the viewer and reported all analysis services
  ready. Its own processes shut down without stopping the persistent broker.
- The existing application's updated runtime endpoint reports queued analysis ready.

Raw local evidence is retained under `.data/reliability/2026-10-19/` (ignored runtime
data). No viewer source changed; no new viewer rendering qualification is claimed.
