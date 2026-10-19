# Universal Generative Design Engine

Revision 0.10 · 2026-10-19 · Implementation specification; capabilities remain unverified until tested.

Implementation follows [engineering standards](../engineering-standards.md); repository agents also follow [AGENTS.md](../../AGENTS.md).

The current engineering material/load contract is [engineering material and load completion](32-engineering-materials-completion.md).

The current design exploration contract is [OpenMDAO design optimization](30-design-optimization.md).

Detailed contracts: [design document and revisions](01-design-document.md), [operations and MCP](02-operation-contracts.md). They refine this baseline; backend integration, inspection/delivery and analysis specs follow when their implementation slices need them.

Subsystem specifications: [geometry and CAD](03-geometry-backends.md), [inspection and viewer](04-inspection-and-viewer.md), [assemblies, physics and optimization](05-assemblies-physics-and-optimization.md), and [manufacturing and export](06-manufacturing-and-export.md). The [first vertical slice](07-first-vertical-slice.md), [Manifold primitive expansion](08-primitive-expansion.md), [OpenCASCADE worker qualification](09-opencascade-worker-qualification.md), [precision CAD box](10-precision-cad-box.md), [precision CAD sphere/cylinder](11-cad-sphere-cylinder.md), [closed-profile CAD extrusion](12-cad-profile-extrusion.md), [multiple objects and CAD placement](13-multiple-objects-and-placement.md), [CAD booleans](14-cad-booleans.md), [CAD rotation](15-cad-rotation.md), [parameter-driven rebuilds](16-parametric-rebuilds.md), [design alternatives](17-design-alternatives.md), [atomic operation batches](18-atomic-operation-batches.md), [CAD profile revolution](19-cad-profile-revolution.md), [CAD profile lofts](20-cad-profile-lofts.md), [advanced CAD](21-advanced-cad.md), [mesh/field modeling](22-mesh-field-modeling.md), [physical lattices and distance fields](23-physical-lattices-and-field-distance.md), [managed STEP import](24-managed-step-import.md), [engineering inspection](25-engineering-inspection.md), [prescribed CAD assemblies](26-prescribed-cad-assemblies.md), [manufacturing/delivery](27-manufacturing-and-delivery.md), [meshing/linear analysis/jobs](28-meshing-and-linear-analysis.md), and [analysis verification](29-analysis-verification.md) sequence the first implementation boundaries. These specs preserve the complete product scope while sequencing implementation.

## 1. Purpose and boundaries

An external agent designs industrial parts, engineered freeform shapes, lattices and mechanical assemblies through MCP. It evaluates engineering physics, explores alternatives, inspects results, and delivers traceable manufacturing geometry and technical reports. A minimal orbital viewer shows the same design and results.

Retain precision and freeform engineering geometry, primitives, sweeps, lofts, arrays, blends, shells, fillets/chamfers, fastener features, variable-density Gyroid/Schwarz P/Diamond lattices, assemblies and joints, structural/thermal/fluid analysis, adjoint optimization, manufacturing checks, and mesh/STEP exports. Breadth comes from composing operations and integrating established libraries. Support is reported per verified capability. The product is industrial engineering software; Blender, character creation, sculpting, rigs and artistic animation are excluded. This revision supersedes earlier artistic requirements; the original specification remains historical context.

**Build integration, never replacement geometry, graphics or engineering algorithms.** Project code handles contracts, state, parameters, operation composition, adapters, jobs, provenance, and verification. Geometry, meshing, collision/constraint solving, physics, optimization, interpolation, and reconstruction algorithms belong to established libraries. Thin native bindings and declarative feature/field recipes are allowed. Additional libraries fill demonstrated gaps without replacing the specified stack.

## 2. Fixed stack and simple deployment

| Responsibility | Library/service |
| --- | --- |
| Sparse fields and level-set operations | OpenVDB; thin C++ bindings where Python coverage is insufficient; see [mesh/field contract](22-mesh-field-modeling.md) |
| Mesh solids and booleans | Manifold C++, maintained Python binding `manifold3d` |
| Precision CAD, curves/surfaces, import/export | OpenCASCADE through `pythonocc-core` |
| Structural and thermal physics | CalculiX |
| Fluid physics and supported adjoints | SU2 |
| Experiment execution and optimization | OpenMDAO with compatible established drivers |
| Library-backed SIMP topology optimization | pyMOTO, with VTK surface extraction and OpenCASCADE B-Rep transfer |
| Engineering snapshots and field processing | PyVista/VTK |
| Interactive viewer | Three.js/WebGL2, GLTFLoader, OrbitControls |
| API, protocol, jobs | FastAPI, official MCP SDK, Celery/Redis |
| Solver meshing — supplemental | Gmsh, with solver-specific export adapters and qualification |

Start with one application, isolated native worker processes, SQLite metadata, and filesystem artifacts on a single host. Redis is a broker/cache. Use Linux worker containers and pin library/build versions. Browser assets use HTTP; MCP uses the same application services through the official SDK. Add hosted access control only when deploying beyond the local user. No microservices, custom plugin framework, or generic distributed workflow platform. Imported assets must not execute embedded scripts.

The project structure and scoped MCP focus contract is [37](37-project-structure-and-context.md).
Interactive field results, provisional live previews and motion playback follow
[simulation viewer](39-simulation-viewer.md).
Runtime readiness, full-cycle motion and modeling corrections follow
[engineering workflow reliability](38-engineering-workflow-reliability.md).

## 3. One design document

A workspace stores a versioned design document containing:

- **Intent:** engineering use, reference assets, measurable acceptance criteria, objectives, hard constraints, keep-out envelopes, preserved regions, mating interfaces, manufacturing profile, and verification status.
- **Parameters:** named, unit-aware values and simple arithmetic expressions; use an established restricted expression evaluator, not executable scripts. Dependencies must be acyclic. Geometric constraint solving, if required, uses an existing solver.
- **Operations:** typed library-backed actions referencing earlier named results. Updating a parameter rebuilds dependent operations in order; start with full dependent rebuilds, optimize caching only when needed.
- **Objects/assemblies:** geometry references, collections/instances, local frames, technical appearance and cameras, physical materials, named interfaces and mechanical joints. Appearance settings do not imply physical properties.
- **Evidence:** measurements, analysis definitions/results, exports, backend versions, tolerances, and source revisions.

Scenes declare scale and units; adapters preserve them. Default engineering lengths are millimeters in a right-handed Z-up frame. Every adapter converts explicitly to its solver or file convention, including meters and frame conversion for GLB. Ambiguous or inconsistent units fail validation.

Mutations use an expected revision and idempotency key. Validate in a temporary revision, then commit atomically; failures preserve the accepted design. Revisions support **fork, compare, and promote** using ordinary parent references and a current-revision pointer. No automatic branch merging is required. Comparison reports selected metrics and constraint status.

A reusable recipe is simply a parameterized operation list with named outputs/interfaces, stored as a file. Imported components can be instanced with transforms. Novel compositions are allowed; recipes are not restricted to a predefined catalog. Fastener recipes use sourced, versioned dimensions and explicit fit/manufacturing allowances.

## 4. Small, extensible operation interface

Maintain a code-owned registry mapping operation names to typed schemas and adapter functions. Discovery returns parameter/result schemas, units, compatible representations, limits, and examples. New operations require an adapter and tests, not a new subsystem. Do not dynamically expose arbitrary native methods or executable code.

MCP exposes discovery, execution, inspection, rendering, and job/revision management. Execution accepts one operation or a bounded batch with named intermediate references. Batches validate dependencies before running and publish one accepted revision only on success. Long batches return a job ID. Keep every original `engine_*` tool as a thin convenience wrapper over this same registry; do not duplicate logic or treat that list as the capability ceiling.

Required operation families:

| Family | Required coverage |
| --- | --- |
| Import/reference | STEP assemblies through OpenCASCADE XDE; glTF and supported engineering mesh formats and reference data; preserve units, transforms, names, source provenance, and validation findings |
| Construction | Points, lines, arcs, spline curves, reference planes/axes, wires and profiles, supported surface construction; explicit closure and orientation |
| Modeling | Primitives, extrusion, revolution, sweep, loft, transform, mirror, split/trim, offset, booleans, smooth blend, shell, fillet/chamfer, sewing, arrays and lattices |
| Reuse/edit | Parameters, feature updates, recipes, component instances and named attachment interfaces |
| Inspect | Parts, features, bounds, dimensions, volume, distance/clearance, validity and constraint status |
| Engineering | Materials, assembly/joint configuration, interference, meshing, analysis, experiment/optimization, manufacturing checks and export |
| Lifecycle | Workspace/revision inspection, fork/compare/promote, job status/cancel and artifact retrieval |

Every call identifies its workspace and source revision. Results report revision, operation/job ID, artifacts, measurements, warnings, and stable error codes. Unsupported operations return the reason and supported alternatives; never silently change requested accuracy or algorithm. Semantic feature names and geometric queries select faces/regions; ambiguous selections fail rather than binding to an arbitrary changed face.

## 5. Representation rules

Keep B-Rep, mesh and field data in their native authoritative representation. Engineering surfaces may be open where explicitly supported; solid operations, manufacturing and analysis enforce their own closure and validity requirements. Precision interfaces remain OpenCASCADE geometry. Derived previews never replace design or analysis geometry. Conversions preserve originals and report losses.

| Request | Route |
| --- | --- |
| Precision features, CAD surfaces and B-Rep booleans | OpenCASCADE |
| Solid mesh booleans | Manifold with validated inputs and checked outputs |
| Volumetric booleans, blends and lattices | OpenVDB and qualified library-backed field evaluation |
| Field → mesh | OpenVDB extraction, followed by mesh checks |
| B-Rep → mesh/field; mesh → field | Existing library conversion APIs; explicit error/resolution settings |
| Mesh/field → faceted B-Rep | Qualified OpenCASCADE sewing with source-volume/bounds error gates; no analytic surface or feature recovery |
| Mixed-representation operation | Choose a supported common representation explicitly; retain originals and report conversion error |

Conversions record source revision, resolution/tolerance, backend and validity. Hybrid interfaces carry named mating regions and alignment/clearance checks. An assembled preview is not proof of a joined, watertight solid; exports and simulations requiring one must validate actual closure/connectivity.

Field sign convention is negative inside. Boolean min/max and exponential soft-min semantics do not guarantee an exact distance field; use library reinitialization when needed. Soft-min sharpness is positive and has inverse-length units. Smooth blending is distinct from an exact-radius fillet. Lattices specify cell size, orientation, clipping and calibrated density/thickness interpretation. All evaluation uses existing library facilities; unsupported evaluators require a supplemental library, not a new kernel.

Set explicit tolerance, extent, memory, voxel/triangle and runtime budgets. Reject infeasible requests with diagnostics. Any reduced-resolution preview is labeled. Sweep/loft profiles, frames, correspondence and self-intersection behavior are explicit.

## 6. Assemblies, physics and design exploration

Assemblies retain separate parts, transforms and fixed/revolute/slider/ball joints with frames and limits. Optional closure constraints and rigid-body motion delegate to Project Chrono; CAD mass properties and exact B-Rep clearance/intersection checks at every reported motion sample use OpenCASCADE. Revision-pinned trajectory evidence reports constraint residuals and sampling coverage. Inter-sample collision freedom and collision response are not claimed; no custom solver.

**Analysis pipeline:** immutable design revision → validated materials, loads, boundaries/contacts → Gmsh mesh with preserved region/boundary labels → quality checks and solver export → CalculiX/SU2 → convergence/physical checks → library-based field mapping and results.

Gmsh is the default mesher, not a guarantee that every geometry or boundary-layer requirement is supported. Verify element types, labels, units and solver-format conversion. Unsupported cases remain explicit. Materials include isotropic and supported anisotropic/laminate configurations with orientation, stacking and temperature data as needed. Solver capability records name verified material/element/analysis combinations.

**Exploration has three explicit modes:**

1. Parameter sweeps and supplied candidate lists through OpenMDAO experiments, including alternative parts/materials/configurations evaluated as separate candidates.
2. Derivative-free optimization through a compatible existing driver, with variable-type and constraint support verified before execution.
3. Adjoint/gradient optimization through OpenMDAO with solver-supported sensitivities and a qualified geometry-to-solver derivative path.

Each mode declares variables, bounds, objectives, constraints, budget and stopping conditions. Discrete choices and topology changes are not assumed differentiable. Do not silently substitute another method for an adjoint request. SU2 coefficient adjoints use its FFD derivatives; native derivative qualification is fixture-specific. Linear-static isotropic SIMP topology optimization uses pyMOTO; candidates still require independent adequacy and manufacturing checks. Independently reanalyze every final candidate.

Process success, convergence, mesh adequacy, temporal adequacy and requirement satisfaction are separate result fields. Explicit mesh and transient time-step studies retain every level and compare declared quantities with convergence/conservation evidence; numerical passes are scoped as specified in [29](29-analysis-verification.md). Constraints are pass/fail/not-evaluated with evidence; changed inputs invalidate dependent evidence. No screenshot substitutes for numerical checks.

## 7. Inspection and output

PyVista/VTK supplies technical snapshots with absolute camera/framing settings, sections, clipping, isolation, transparency and feature annotations. Return MCP image content plus revision/camera metadata. Use canonical scene adapters and a tested headless backend. The external agent controls bounded inspect → measure → modify loops. Technical presentation records camera, units, resolution and backend version.

The full-screen Three.js viewer is a view-only real-time preview of the same revision, with orbital controls, technical appearance, a system-matched gray background, no grid or ground shadow, and studio lighting. Borderless glass project, model and revision controls follow the system theme without a manual toggle; two-finger trackpad orbit and Shift + two-finger pan complement pinch zoom; part selection shares explicit context with MCP; revision and load/error feedback remain unobtrusive. Inspection and engineering fields retain revision-pinned API/MCP artifacts; the Simulation panel presents native fields, retained time frames and motion directly, with provisional updates during native solving. See [39](39-simulation-viewer.md). GLB custom attributes use underscore semantics such as `_STRESS`; field artifacts retain scalar quantities with units, normalization and load-case metadata. Invalid/stale/missing fields look distinct from low values. Qualify the 60 FPS target against a declared hardware/scene budget.

Manufacturing checks use named FDM, SLA, SLS, metal powder-bed fusion or CNC profiles and Trimesh geometry queries. Minimum-wall and cutter-access checks report sample coverage; overhang thresholds are declared profile rules, not universal guarantees. Results state measurements, affected regions, methods and limitations.

Export technical images, analysis reports and GLB for viewing. Export STL/3MF through existing writers for manufacturing meshes, and STEP for valid OpenCASCADE geometry. Delivery packages preserve native authority, dependencies, provenance, transforms and units. A hybrid package contains precision STEP and engineered meshes plus interface metadata. A requested single mesh/field STEP solid requires a qualified reconstruction library; otherwise fail that export explicitly. Never omit geometry or present disconnected interface surfaces as a closed solid.

## 8. Reliability and acceptance

Celery jobs track queued/running/succeeded/failed/cancelled states, source revision, logs and artifacts. Bound retries and resources; cancellation stops native subprocesses. Worker crashes and retries cannot corrupt or duplicate accepted changes. Publish outputs atomically. Replay must match measured results within declared tolerances under pinned environments; cross-platform bit equality is not required.

Build in working slices: native adapters and state → engineering geometry/import/edit with MCP/viewer → inspection and assemblies → manufacturing/delivery → meshing and structural/thermal/fluid analysis → optimization. For each slice, add only its schemas, adapters and representative tests.

Acceptance requires:

- An imported component can be used to design a mating part; named parameters rebuild dependent geometry and retain intended constraints.
- A novel operation recipe can be saved/reused; a candidate can be forked, compared and promoted without losing the original.
- Numerical shape measurements, geometry validity and import/export units/transforms meet declared fixture tolerances, including mixed-representation conversions.
- Section views and numerical inspection expose internal geometry; all artifacts and results identify their revision.
- Create and revise a mechanical assembly through MCP, configure joints, check interference/clearance and inspect internal geometry without losing part identity.
- Package a mixed CAD/mesh/field engineering design with units, placements and dependencies; reopen the package and verify geometry and provenance.
- Solvers pass reference/analytical cases and mesh-refinement checks; derivative paths pass numerical comparisons before adjoint claims.
- Invalid geometry, ambiguous selections, unsupported combinations, stale results, worker failures and retries produce correct state and diagnostics.

Before accepting each numerical capability, pin its dependencies and establish an independent expected result and justified error threshold. The capability registry distinguishes verified, unverified and unsupported cases. Larger missing capabilities—specialized physics, full organic CAD reconstruction, general topology optimization and coupled kinematics—are added through established libraries and focused qualification, not speculative infrastructure.

## References

- [Original scope and tool names](../reference/original-master-specification.md)
- [OpenVDB bindings](https://www.openvdb.org/documentation/doxygen/python.html), [Manifold](https://manifoldcad.org/docs/html/)
- [OpenCASCADE modeling](https://www.occt3d.com/dev/doc/overview/html/occt_user_guides__modeling_algos.html), [STEP/XDE](https://occt3d.com/dev/doc/overview/html/occt_user_guides__step.html)
- [Gmsh](https://www.gmsh.info/doc/texinfo/gmsh.html), [CalculiX](https://www.dhondt.de/), [SU2](https://su2code.github.io/docs_v7/Execution/)
- [OpenMDAO experiments](https://openmdao.org/newdocs/versions/latest/features/building_blocks/drivers/doe_driver.html), [derivatives](https://openmdao.org/newdocs/versions/latest/theory_manual/total_derivs_theory.html)
- [PyVista sections](https://docs.pyvista.org/examples/01-filter/slice.html), [MCP images](https://py.sdk.modelcontextprotocol.io/servers/media/), [glTF](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html)
