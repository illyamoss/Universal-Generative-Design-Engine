# 05 — Assemblies, physics and optimization contract

Status: implementation contract v1; prescribed CAD tree assemblies and exact configuration interference checks are implemented in [26](26-prescribed-cad-assemblies.md). Initial single-solid isotropic static elasticity, steady conduction, Gmsh tetrahedral meshing and Celery/Redis analysis jobs are implemented in [28](28-meshing-and-linear-analysis.md). Internal SU2 analysis includes named multi-port branching passages, laminar/SA/SST models and steady/dual-time transient operation. Explicit mesh-refinement studies, global conservation checks and scoped numerical adequacy/quantity limits are implemented in [29](29-analysis-verification.md). Optimization and broader material/contact/dynamic models remain unimplemented. Depends on specs [01](01-design-document.md), [02](02-operation-contracts.md), [03](03-geometry-backends.md), and [06](06-manufacturing-and-export.md) for final checks/exports. This scope retains CalculiX, SU2 and OpenMDAO.

## Assemblies

An assembly references distinct parts/assets, local transforms, named attachment frames and joints. Required joint declarations: fixed, revolute, slider and ball, with frames, limits and configuration. Evaluate prescribed configurations using library transforms. A solver for closed loops, dynamics or continuous collision is an additional established-library integration and is not implied by storing joint metadata.

Interference reports identify component pair, configuration, requested clearance/tolerance, measured overlap or minimum distance, method and evidence. Discrete motion samples state the interval/poses checked; they cannot claim continuous collision freedom. Work limits bound part count and checks.

## Analysis jobs

An immutable source revision and analysis definition identify geometry/region selections, physical materials, coordinate frames, loads, boundary conditions, contacts, solver mode/options, mesh controls and requested outputs. Appearance materials do not supply physical properties. Validate dimensionally and against the recorded capability matrix before dispatch.

Pipeline: native geometry → Gmsh preparation with named physical groups → mesh-quality and label checks → CalculiX or SU2 input → isolated solver process → convergence/result parsing → qualified field mapping to preview. Retain original geometry and mesh artifacts; each result pins both. Gmsh is an additional mesher, not a solver and not a guarantee every geometry is meshable. Preserve boundary/region identity throughout.

CalculiX capabilities include qualified structural and thermal cases, supported element types, isotropic or supported anisotropic/laminate definitions, orientations, contacts/loads and constraints. SU2 capabilities include qualified fluid cases, domain, fluid properties, boundary/turbulence conditions and supported solver modes. Publish supported combinations only after fixture qualification; never imply all material/model/element combinations work together.

Result state distinguishes queued/running, execution outcome, convergence, mesh adequacy and engineering criteria. Failure includes solver log artifact and stage. A converged result is not automatically physically adequate. Check analytical/reference cases, balance/conservation properties where applicable, and mesh refinement. Stress or fluid fields map with quantity, units, region, load case, interpolation method and mesh provenance. Changed geometry, loads, material or solver settings create a different analysis identity; old results remain historical.

## Exploration and adjoints

OpenMDAO coordinates declared model components and drivers; it does not provide missing solver or geometry derivatives. Every run declares a candidate parameterization, bounds/units, objective, hard constraints, driver/method, stopping criteria and evaluation budget.

Support parameter sweeps/candidate sets first, then qualified derivative-free drivers for supported variable types, and gradient/adjoint paths only where geometry, meshing and solver sensitivities exist and are tested. SU2 and CalculiX capabilities are configuration-specific. Topology changes, remeshing and booleans are not assumed differentiable. General topology optimization requires a compatible existing integration.

An adjoint request either runs a qualified adjoint path or returns unsupported. Never silently substitute finite differences or a different optimizer. Compare derivatives against numerical checks on small fixtures. Re-run the selected candidate independently with the final mesh/solver settings and report constraint evidence; optimization convergence alone is not acceptance.

## Acceptance

- **P1:** known joint configurations meet analytic transforms; limit violations fail; collision reports match known cases and state sampling limits.
- **P2:** solver meshes retain named loads/boundaries and units; unsupported or poor-quality meshes fail before misleading solver output.
- **P3:** CalculiX and SU2 reference cases meet declared numerical tolerances and mesh-refinement criteria in qualified worker images.
- **P4:** failed, cancelled, retried and restarted solver jobs leave no partial accepted result and remain tied to source revision.
- **P5:** sweep and candidate comparison report actual evaluations and constraint status; driver limitations reject unsupported variable types.
- **P6:** adjoint only appears as supported when end-to-end derivatives pass checks; final candidate has independent reanalysis evidence.
