# 05 — Assemblies, physics and optimization contract

Status: prescribed CAD tree assemblies and exact configuration interference checks are implemented in [26](26-prescribed-cad-assemblies.md). Initial single-solid isotropic static elasticity, steady conduction, Gmsh tetrahedral meshing and Celery/Redis analysis jobs are implemented in [28](28-meshing-and-linear-analysis.md). Internal SU2 analysis includes named multi-port branching passages, laminar/SA/SST models and steady/dual-time transient operation. Explicit mesh-refinement studies, global conservation checks, steady laminar wall-compatible inlet profiles and a passing three-mesh angled-branch numerical case are implemented in [29](29-analysis-verification.md). OpenMDAO sweeps and bounded continuous COBYLA optimization are implemented. SU2 FFD adjoints include force/moment coefficient objectives and constraints; native gradient qualification remains fixture-specific to DRAG. Confirmed SU2 fluid-domain shapes transfer to faceted STEP B-Reps. pyMOTO supplies a 3D linear-static isotropic SIMP topology route with VTK threshold extraction and OpenCASCADE STEP transfer; candidate stress/mesh adequacy and manufacturing checks remain separate. Oriented orthotropic materials, planar bonded solid laminates, pressure, isotropic plasticity, geometric nonlinearity, implicit dynamics, frictionless same-material contact and steady thermomechanical coupling are implemented with scoped native qualification in [31](31-engineering-materials-and-loads.md). General anisotropy, published progressive composite damage, hyperelasticity, frictional/dissimilar-material contact, damped implicit/explicit dynamics, histories and transient thermal coupling extend that implementation in [32](32-engineering-materials-completion.md). See [30](30-design-optimization.md). Depends on specs [01](01-design-document.md), [02](02-operation-contracts.md), [03](03-geometry-backends.md), and [06](06-manufacturing-and-export.md) for final checks/exports. This scope retains CalculiX, SU2 and OpenMDAO.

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

Parameter sweeps and continuous COBYLA use existing independent parametric CAD values. SU2 adjoints use a steady-laminar FFD parameterization, with additional force/moment coefficient responses and hard constraints; the native derivative fixture currently qualifies DRAG only. A separate pyMOTO integration performs compliance SIMP topology optimization for linear-static isotropic cases. Both return revision-pinned evidence and do not promote the design. Topology changes, remeshing and booleans are not assumed differentiable. See [30](30-design-optimization.md) for the exact supported combinations and limits.

SU2 adjoints use its FFD shape parameterization and discrete reverse-mode derivatives; they do not differentiate arbitrary CAD feature parameters or mutate the source STEP revision. A confirmed boundary mesh can be transferred as faceted STEP, without parametric feature history. Never silently substitute finite differences or a different optimizer. Re-run the selected candidate independently with the final mesh/solver settings and report adequacy evidence; optimization convergence alone is not acceptance. SIMP output likewise requires independent structural and manufacturing checks before use.

## Acceptance

- **P1:** known joint configurations meet analytic transforms; limit violations fail; collision reports match known cases and state sampling limits.
- **P2:** solver meshes retain named loads/boundaries and units; unsupported or poor-quality meshes fail before misleading solver output.
- **P3:** CalculiX and SU2 reference cases meet declared numerical tolerances and mesh-refinement criteria in qualified worker images.
- **P4:** failed, cancelled, retried and restarted solver jobs leave no partial accepted result and remain tied to source revision.
- **P5:** sweep and candidate comparison report actual evaluations and constraint status; driver limitations reject unsupported variable types.
- **P6:** SU2 DRAG FFD adjoints pass native derivative comparison and mesh-refinement fixtures; additional coefficients are implemented but await independent derivative fixtures.
- **P7:** pyMOTO SIMP runs a real static cantilever fixture, enforces the material-volume constraint within tolerance and transfers a closed VTK isosurface through OpenCASCADE into faceted STEP.
