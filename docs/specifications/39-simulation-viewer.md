# 39 — Interactive simulation results

Implementation contract · 2026-10-19. Extends inspection/viewer, analysis and motion
contracts without replacing any geometry, graphics or numerical library.

## Accepted results

`GET /api/workspaces/{workspace}/revisions/{revision}/simulations` lists successful
field/mesh and motion evidence for that exact source revision, plus queued analysis states.
`.../simulations/{execution}/{operation}?frame=N` returns a native field surface or
motion trajectory. Cross-workspace, stale revision, failed execution and invalid frame
requests fail explicitly. Read-only presentation does not create design revisions.

PyVista/VTK extracts and triangulates native solver boundaries and maps point fields.
Coordinates remain SI meters; quantities retain their recorded units and component names.
The browser validates connectivity, finite data, field lengths and revision identity.
The existing 100,000-cell / 250,000-point native analysis limits apply. Archive access
reads only a declared frame, rejects missing/ambiguous members and limits member size to
100 MB; it never extracts archive paths into a project.

Existing result artifacts work without migration. CalculiX defaults to retaining native
increment fields; callers may disable this for storage-sensitive studies. SU2 reports the
actual retained volume files with native time indexes, including sparse output. Existing
packages/verification budgets still apply; no missing physical steps are fabricated.

## Live, provisional fields

The analysis application registers its active workspace, revision, execution and process
while native work is running. Queued sessions also carry the owning attempt token. The
viewer polls every two seconds; the native worker checks for newly completed field files
every second. Steady SU2 writes overwriteable volume output at most every 50 iterations;
transient output retains every requested step when needed for verification, otherwise
at most every 50 steps. Laminar adjoint preparation preserves its existing restart cadence.

An isolated worker thread reads complete native CalculiX FRD field sets or SU2 volume
files using existing field recovery/meshio. It writes provisional VTK and metadata through
atomic replacement. Partial/nonfinite/incomplete files are ignored; the previous complete
preview remains. No interpolation or solver calculation is implemented in this path.

These frames are labeled **LIVE / provisional**, never accepted evidence, convergence,
mesh adequacy or design approval. Process death, cancellation, superseded attempts and
session termination remove eligibility. Application cleanup removes the live registration;
provisional files are excluded from accepted delivery packages. Meshing and runs too fast
to produce an intermediate file transition directly to published results. Solver throughput
and native output cadence determine update speed; this is not a hard real-time solver.

## Viewer behavior

A compact floating Simulation panel shares the existing viewport and navigation style.
A new running study opens it automatically; users can close it. Other right-side panels
remain mutually exclusive. No document reload, camera reset or geometry revision occurs.

The card contains a list of revision-owned simulations and one Run/Stop action per
row. It has no field/component selectors, display options, timeline, speed selector or
numerical legend. Empty, queued and error states remain explicit; provisional rows are
labeled Live (provisional). Names expose execution identity and qualification on hover.

Run displays retained results, automatically playing time-dependent fields or Chrono
motion at their native timing. It does not submit a new solver job or invent analysis
settings. Static results remain displayed until Stop. Stop restores original transforms
and visibility; running another row switches atomically through the same cleanup path.
No simulation is selected merely by opening the card.

The viewer automatically selects stress, temperature, pressure, displacement or the
first available native channel, in that order. Multi-component quantities use magnitude;
this is not an inferred engineering criterion such as von Mises stress. Native quantity,
units, per-frame range and qualification remain in the active row's hover details.
Technical channel selection and inspection remain available through MCP artifacts.
A scientific Three.js lookup table colors the surface. Invalid fields fail visibly.

Field playback shows retained native increments only. Chrono motion uses Three.js
translation/quaternion interpolation between native poses; sampled collision checks do
not certify intermediate poses. Running a provisional row follows newly published native
previews. Revision/workspace changes or removal of a selected provisional study restore
design geometry; obsolete responses cannot replace a newer run. No camera reset or
viewport resize occurs. The browser caches at most three field frames and disposes
replaced surfaces, timers and original-state references.

## Acceptance evidence

Native VTK tetrahedron fixtures verify topology, SI scaling and field values; retained
archive fixtures verify time/frame identity. Cross-workspace reads, invalid indices,
cancelled attempts and removed sessions are rejected. Real CalculiX axial stress and
20-increment dynamics, SU2 transient fields and Chrono motion pass the same viewer data
path. A real SU2 test observes provisional fields before solver completion. Browser tests
exercise the minimal list, Run/Stop, time playback, live updates, motion, restoring design and an
unchanged viewport. Three.js interpolation is checked against an independent rigid pose.

Not included: volume ray marching, internal interpolated sections, streamline integration,
continuous collision certification, real-time solver control, or an optimization dashboard.
