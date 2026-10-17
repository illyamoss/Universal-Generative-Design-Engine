# 28 — Solver meshes and linear engineering analysis

Implementation contract v1. Extend the existing operation registry and immutable evidence
publication with `mesh.generate`, `analysis.structural`, `analysis.thermal` and
`analysis.fluid_internal`.

## Qualified boundary

One authoritative, single-solid CAD object per request. Gmsh imports STEP and explicitly
scales engine mm/Z-up to SI meters/Z-up. It generates quadratic tetrahedra, evaluates
signed Jacobian/condition quality using native queries, and preserves named physical
body/boundary groups. Meshio performs established mesh and Abaqus/CalculiX interchange;
project code writes only material, boundary, loading and output cards. No custom mesher,
element formulation, linear solver, stress recovery or field interpolation.

Named boundary regions select complete axis-aligned planar CAD faces by coordinate and
tolerance in mm, with an explicit expected face count. Empty/ambiguous selections fail.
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

Internal fluid analysis treats one CAD solid as the fluid volume, not as a solid obstacle.
Gmsh generates linear tetrahedra and exact axis-aligned inlet/outlet face groups. The named
planes share an axis and have distinct coordinates; inlet velocity is normal to that axis
and points toward the outlet. Every remaining external face is a no-slip wall. SU2 solves
steady, incompressible, laminar Navier–Stokes flow with constant density and dynamic
viscosity, a prescribed uniform inlet velocity and pressure outlet. Outlet pressure is
gauge pressure. Inputs use kg/m³, Pa·s, m/s and Pa; geometry is converted from mm to m.
Pressure and velocity are retained as point fields in the result artifact and can be
inspected through the existing snapshot and field-overlay operations.

The verified envelope is a single straight axis-aligned internal passage. Branching,
curved, rotating or moving passages; turbulence, compressibility, multiphase flow, thermal
coupling, porous media and transient analysis are unsupported. A completed solve that
misses the configured pressure-residual threshold is reported as not converged. One run
does not establish mesh adequacy or validate a production design.

## Evidence and limits

Pin Gmsh, CalculiX, Python/native dependencies and the worker image/build manifest. Run
without network, with bounded CPU/memory/time and managed input/output mounts. Retain
mesh, node/element/boundary identities, solver deck/logs/native results and parsed field
artifacts. Distinguish execution success, solver completion, mesh quality and requirement
satisfaction. Mesh refinement adequacy remains `not_evaluated` for a single production
run; passing a mesh-quality test does not prove solution accuracy. No automatic design
approval is inferred from convergence. Results pin source revision and settings; edits
never retarget historical evidence. Publication/replay reuse existing transactions.

Bound meshes to 100,000 volume elements and 250,000 nodes; native tasks to 180 seconds,
2 CPUs and 2 GiB. Mesh size and thresholds are explicit. Unsupported requests fail before
misleading output. Solver failure retains diagnostics without publishing partial success.

## Acceptance

- Reopen native meshes/decks and verify SI coordinates, positive quality, named boundary
  sets, element ordering and exact source identity.
- An axial bar with known modulus/displacement reproduces stress, strain and reaction;
  a steady heated bar reproduces linear temperatures and Fourier heat flux. Repeat with
  finer meshes; compare against independent analytic expectations.
- Check a bending fixture under refinement before claiming bending accuracy.
- A straight square duct reproduces the fully developed laminar pressure-drop reference
  within 40%; verify the named inlet/outlet/wall markers, finite SI pressure/velocity fields
  and pressure-residual convergence from the real SU2 worker.
- Invalid/ambiguous boundaries, missing constraints, conflicting shared-node conditions,
  unsupported geometry and solver failures preserve the design and permit safe retries.
- Public HTTP/MCP handlers delegate to the same registry/service and artifacts remain
  workspace-scoped. Native qualification is mandatory in CI; skipped tests do not qualify.

References: [Gmsh API](https://gmsh.info/doc/texinfo/gmsh.html),
[CalculiX 2.21 manual](https://www.dhondt.de/ccx_2.21.pdf),
[meshio](https://github.com/nschloe/meshio), [SU2 execution](https://su2code.github.io/docs_v7/Execution/),
and [SU2 incompressible boundary conditions](https://su2code.github.io/docs_v7/Markers-and-BC/).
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
The full local suite passed 399 tests, with final field/MCP checks run additionally.
The Linux CI pipeline is configured as a required native qualification job; its remote
result is not implied by local tests.
