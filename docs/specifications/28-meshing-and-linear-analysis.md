# 28 — Solver meshes and linear engineering analysis

Implementation contract v2. Extend the existing operation registry and immutable evidence
publication with `mesh.generate`, `analysis.structural`, `analysis.thermal` and
`analysis.fluid_internal`. Optional mesh-refinement studies and scoped numerical adequacy
evidence follow [29](29-analysis-verification.md).

Runtime readiness, coplanar boundary centroids and measured mesh rejection diagnostics
follow [38](38-engineering-workflow-reliability.md).

The expanded structural contract is [32 — engineering material and load completion](32-engineering-materials-completion.md). It supersedes the initial structural restrictions below only for its explicit supported routes.

## Qualified input geometry

One authoritative CAD solid, closed Manifold mesh, or OpenVDB level-set solid per request.
CAD remains the precision route. Meshes and fields pass the bounded and error-checked faceted
reconstruction in [23](23-physical-lattices-and-field-distance.md), then Gmsh imports STEP and
explicitly scales engine mm/Z-up to SI meters/Z-up. The original mesh/field remains authoritative
and the conversion loss is included in analysis evidence. All routes generate quadratic tetrahedra,
evaluate
signed Jacobian/condition quality using native queries, and preserves named physical
body/boundary groups. Meshio performs established mesh and Abaqus/CalculiX interchange;
project code writes only material, boundary, loading and output cards. No custom mesher,
element formulation, linear solver, stress recovery or field interpolation.

Named boundary regions select complete axis-aligned planar CAD faces by coordinate and
tolerance in mm, with an explicit expected face count. For a faceted reconstruction,
`expected_faces: 0` selects all matching coplanar facets and fails when none match. Empty/
ambiguous selections fail.
Node sets include shared-edge nodes. Conflicting prescriptions on a shared node fail.
Reject multiple/disconnected volumes, unsupported representations, nonpositive Jacobians,
quality below the requested threshold and requests exceeding resource budgets.

Structural: static, small-displacement isotropic elasticity, C3D10 elements; one complete
boundary face must prescribe all displacement components to exclude rigid-body modes.
More general support combinations require later qualification. Modulus Pa,
Poisson ratio, prescribed displacement mm and optional total nodal forces N. Total nodal
forces divide equally among selected nodes; this is explicitly a nodal loading convention,
not pressure/consistent surface traction. Thermal: steady isotropic conduction, DC3D10,
conductivity W/(m K), prescribed temperature K and optional total nodal heat W. Other
surfaces are naturally unloaded/insulated. Contacts, dynamics, nonlinear/anisotropic
materials, radiation/convection and coupled thermomechanics are not qualified here.

Internal fluid analysis treats the supplied CAD, mesh, or field solid as a fluid volume,
not as a solid obstacle. This meaning is declared by the user; the engine does not infer
porous flow from a structural lattice. One or more connected or separate CAD volumes can be meshed together. Each volume
must have at least one named inlet and outlet. Gmsh selects planar boundary faces either by
an axis-coordinate plane or a point and normal, so ports may be angled and passages may
curve or branch. Any number of named ports can be declared. Each inlet carries its own
normal velocity; each outlet carries its own gauge pressure. Remaining external faces are
no-slip walls. Inputs use kg/m³, Pa·s, m/s and Pa; geometry is converted from mm to m.

SU2 runs incompressible laminar Navier–Stokes or RANS with Spalart–Allmaras (SA) or SST
turbulence. The turbulent inlet ratio is specified per inlet; SST also takes turbulence
intensity. Runs can be steady or dual-time transient. A transient request supplies physical
time step, number of physical steps and inner iterations; SU2 writes each requested step,
the final fields become the selected result artifact, and the step files remain in the
evidence package. Initial velocity can be supplied for transient startup; absent an
override, laminar startup begins at rest and turbulent startup uses the first inlet velocity
to initialize SU2's turbulence scale. Pressure, velocity and available SA/SST fields retain
their native point values and SI units for inspection. Solver completion, residual
convergence and engineering adequacy remain separate result states. A completed run that
misses its configured residual target is reported as `not_converged`; all active equation
residuals are retained. `spatial_order` explicitly selects first/second-order FDS (default
second); the solver never silently changes accuracy. One run does not establish mesh
adequacy or validate a production design.

Transient verification can explicitly refine the physical time step while preserving the
requested total duration. Time-observable reductions can select the final, minimum or maximum
declared spatial quantity across saved steps. Overall transient adequacy requires both a spatial
mesh study and a temporal study, each with its own stable evidence.

The implementation does not impose a straight-passage, single-volume, single-inlet,
single-outlet or axis-alignment restriction. Boundary ports must be planar CAD faces, and
the present SU2 path covers constant-density incompressible laminar/SA/SST flow.
Compressible, multiphase, thermal-coupled, porous-media, rotating-frame and moving-mesh
models still require their own supported solver configurations. These are library capability
choices, not substitutes implemented in project code.

## Evidence and limits

Pin Gmsh, CalculiX, Python/native dependencies and the worker image/build manifest. Run
without network, with bounded CPU/memory/time and managed input/output mounts. Retain
mesh, node/element/boundary identities, solver deck/logs/native results and parsed field
artifacts. Distinguish execution success, solver completion, mesh quality and requirement
satisfaction. Mesh refinement adequacy remains `not_evaluated` for a single production
run; passing a mesh-quality test does not prove solution accuracy. No automatic design
approval is inferred from convergence. Results pin source revision and settings; edits
never retarget historical evidence. Publication/replay reuse existing transactions.

Mesh requests declare positive integer `maximum_elements` and `maximum_nodes`, defaulting
to 100,000 and 250,000. Fluid requests declare `solver_timeout_seconds`, defaulting to 150;
the containing native task has at least 30 seconds additional preparation time (180 by
default). Requested limits are retained in evidence. The container and supervising process
use the same selected deadline; cancellation remains active throughout. Native workers
retain 2 CPUs and 2 GiB; increasing a mesh budget does not guarantee a mesh fits memory.
Adjoint tasks retain their existing additional stage allowance. Mesh size and thresholds
are explicit. Unsupported requests fail before misleading output. Solver failure retains diagnostics without publishing partial success.

Mesh generation, structural and thermal analysis accept closed mesh and field/lattice sources
through the same faceted reconstruction gate. OpenVDB extraction and Manifold closure validation
precede the OpenCASCADE transfer; the original mesh/field remains authoritative. Internal fluid
analysis also accepts a mesh or field when the caller explicitly treats that closed shape as the
fluid volume and declares planar inlet/outlet ports. Faceted boundary regions set
`expected_faces: 0` to select every matching coplanar triangle. The engine does not infer lattice
material behavior, supports, ports or porous flow from geometry.

## Acceptance

- Reopen native meshes/decks and verify SI coordinates, positive quality, named boundary
  sets, element ordering and exact source identity.
- An axial bar with known modulus/displacement reproduces stress, strain and reaction;
  a steady heated bar reproduces linear temperatures and Fourier heat flux. Repeat with
  finer meshes; compare against independent analytic expectations.
- Check a bending fixture under refinement before claiming bending accuracy.
- A straight square duct reproduces the fully developed laminar pressure-drop reference
  within 40%; verify named boundary markers, finite SI pressure/velocity fields and
  pressure-residual convergence from the real SU2 worker.
- Real SU2 worker cases execute both SA and SST, retain finite model-specific turbulence
  fields with units, and execute transient steps with the requested output time identity.
- A fused, angled T-passage selects two pressure outlets and an inlet from the real CAD,
  executes with SU2 and produces finite outward branch flow. Its residual state is reported
  honestly; the reference fixture does not qualify as converged until its tolerance passes.
- Two disconnected parallel fluid solids in one STEP object retain separate mesh volumes and
  solve through shared named inlet/outlet marker groups in the real SU2 worker.
- Invalid/ambiguous boundaries, missing constraints, conflicting shared-node conditions,
  unsupported geometry and solver failures preserve the design and permit safe retries.
- Public HTTP/MCP handlers delegate to the same registry/service and artifacts remain
  workspace-scoped. Native qualification is mandatory in CI; skipped tests do not qualify.

References: [Gmsh API](https://gmsh.info/doc/texinfo/gmsh.html),
[CalculiX 2.21 manual](https://www.dhondt.de/ccx_2.21.pdf),
[meshio](https://github.com/nschloe/meshio), [SU2 execution](https://su2code.github.io/docs_v7/Execution/),
and [SU2 incompressible boundary conditions](https://su2code.github.io/docs_v7/Markers-and-BC/),
[SU2 turbulence models](https://su2code.github.io/docs_v7/Physical-Definition/),
[SU2 time-domain solving](https://su2code.github.io/docs_v7/Solver-Setup/), and
[SU2 solution fields](https://su2code.github.io/docs_v7/Custom-Output/).
Gmsh and CalculiX are GPL native programs;
meshio is MIT licensed. Keep their isolated worker and redistribution/license notices
explicit; do not embed a replacement numerical implementation in the application.

## Technical result views

`inspection.result_snapshot` extends the existing PyVista snapshot path with a solved
analysis execution ID, selected object, field and component. Resolve accepted evidence in
the same workspace and exact source revision; reject stale/mismatched/unsolved sources.
Report native component descriptors explicitly (stress: SXX, SYY, SZZ, SXY, SYZ, SZX).
Render native nodal values with SI quantity/component labels, converting coordinates alone to mm
for the existing camera contract. VTK handles surface extraction/clipping and scalar
mapping. Record actual visible field range and display range separately. Solver-generated
nodal stress/flux recovery is identified as such; native integration-point outputs remain
available. Native MCP image aliases reuse this handler. The browser can request a
revision-pinned colored surface overlay through `inspection.result_overlay`; VTU fields remain
the authoritative numerical result and the GLB overlay is disposable derived evidence.

## Queued execution

Use the specified Celery/Redis stack with SQLite as durable job metadata on the existing
single host. Analysis submission returns a job ID; status identifies queued, running,
succeeded, failed or cancelled, source revision, attempts and accepted result. Requests
validate units/representations before queueing. Submission keys detect changed payloads.
A broker publication failure retains a failed job that can be explicitly retried.

Claim jobs transactionally with an attempt token and bounded lease. Late acknowledgments
and bounded redelivery recover worker crashes; a stale worker cannot publish after a new
attempt claims the job. Cancellation is authoritative in SQLite, polled by the adapter
and checked in the evidence publication transaction. It stops the owned native container
and prevents cancelled publication. Container-side wall-time limits cover a killed worker.
Keep retries bounded to three claimed attempts; explicit retries apply only to failed or lease-expired jobs. Repeating submission repairs
a queued record whose broker publication was interrupted; duplicate delivery remains safe.
Successful result publication and terminal job state commit together. Broker duplicates
cannot create duplicate accepted results. A queued cancelled task becomes a no-op.

Qualify the real broker/worker, cancellation and restart/redelivery paths; mocks cover
only narrow races that cannot reliably be scheduled in an integration test. No custom
scheduler, distributed workflow framework or general task plugin system is introduced.

## Qualification record

Local real-library acceptance covers axial tension and steady conduction at 5 and 2.5 mm
mesh sizes, and cantilever bending at 10, 5 and 2.5 mm. Reference stress/heat-flux tolerances
are 3e-5 relative (ASCII FRD precision); reaction/heat balance tolerance is 1e-5 relative.
The slender-beam comparison allows 5% for 3D clamp/shear differences and requires less
than 2% change between the two finest meshes. These fixture checks do not certify an
arbitrary production mesh. Actual worker/broker tests cover duplicate delivery, broker
outage/retry, queued/running cancellation, stale publication and abrupt worker loss;
restart tests deliberately advance the bounded lease before replaying broker delivery.
Real SU2 worker tests pass the straight-duct pressure-drop reference, retain SA/SST fields,
complete laminar and SST transient steps, execute an angled branch with outward flow while
reporting its second-order residual as not converged, and solve parallel disconnected
channels. The explicitly requested first-order branch configuration now reaches the
unchanged all-equation −8 target, but its coarse mesh fails the added native mass-balance
check and is rejected as numerically inadequate. The earlier full local suite passed
419 tests with native analysis, OpenVDB, rendering and Redis job checks required. New
refinement, balance, recovery and branch qualification is recorded in
[29](29-analysis-verification.md).
The Linux CI pipeline is configured as a required native qualification job; its remote
result is not implied by local tests.

Native field presentation and default retention of CalculiX increments follow [39](39-simulation-viewer.md).
