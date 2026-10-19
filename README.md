# Universal Generative Design Engine

An MCP-first industrial design and engineering system. An AI agent can create and revise
structured CAD projects, inspect parts and assemblies, run supported engineering studies,
compare design alternatives, and prepare traceable delivery packages. A real-time 3D viewer
shows the current or selected historical revision.

The engine coordinates established geometry and solver libraries; it does not implement its
own geometry kernel, mesher, physics solver, or optimization algorithm. It is intended for
industrial engineering, not artistic or character modeling.

## The viewer

![Live light-theme preview of the FPV drone-frame project](docs/images/viewer-light.jpg)

The viewer is a view-only WebGL preview. It follows accepted project revisions without a page
reload, keeps the camera steady during same-project updates, and offers a searchable model
tree, part selection, focus context, appearance, and revision history.

| Part browser and selected-part context | Dark theme |
| --- | --- |
| ![Named project structure and selected-part card](docs/images/viewer-part-selection.jpg) | ![The same live design in the dark theme](docs/images/viewer-dark-selection.jpg) |

![The revision-history panel showing retained project versions](docs/images/viewer-version-history.jpg)

**Viewer controls:** two-finger trackpad scrolling orbits, Shift + two fingers pans, and pinching or Alt + scrolling zooms. Left-drag/MMB orbit and right-drag/Shift+MMB pan also work. `F` frames the
selection or design, `C` isolates the selected part, `X` toggles X-ray, `Escape` clears focus,
and `?` opens keyboard and mouse help. In X-ray mode, click repeatedly at the same spot to
cycle through overlapping parts, including enclosed components. Model and History open as floating side panels; the
borderless glass interface follows the system light/dark theme automatically. The grid is removed; the light background is RGB (237,237,237) and dark is (26,26,26).

### Simulation in the viewer

New MCP simulation results appear and play once automatically, including live provisional frames. The latest saved simulation also starts when its workspace opens. To inspect another saved simulation, select it in **Simulation**, then press **Play**. **Pause** holds
its current position; the timeline seeks to a retained sample, and playback speed ranges
from 0.25× to 4× using a segmented control. Manual playback loops; automatic playback holds the final frame after one pass. **Stop** restores the original model. The glass playback controls follow
the system theme. Result channels are chosen automatically; units, ranges and qualification
remain available on hover. Playback uses saved results; new solver analyses are configured
and submitted through MCP.

New analyses open the panel automatically. Complete native field frames update during a
solve while the live row is active, without reloading the page or moving the camera.
Pause and manual selections survive ordinary polling. These rows are labeled **Live (provisional)**; published results appear in the list.
Meshing and short solves may finish before
an intermediate frame is available. Update speed depends on solver output and computation;
the viewer does not make expensive simulations compute in real time. Old studies without
retained increments show their final state. Run `./start.sh --analysis` to start the analysis
services alongside the app; native solver and rendering dependencies must be provisioned.

Fields remain pinned to their source revision. Displaying a result does not certify its
convergence, physical accuracy or mesh adequacy. See the [simulation viewer contract](docs/specifications/39-simulation-viewer.md).

## What the system does

Projects are workspaces with named parts, groups, instances, appearance metadata, and
immutable revisions. Geometry operations are validated against typed contracts, then
published atomically. Each revision records the operations and source artifacts needed to
understand or reproduce the design. AI agents use MCP for structured actions; people use the
viewer to follow the result.

### Implemented capability areas

| Area | What is implemented |
| --- | --- |
| **Project structure** | Named workspaces; groups and named/colorized parts; linked component instances; a searchable model tree; part details; explicit viewer selection/focus context; immutable revision history, branches, comparison, preview, and promotion. |
| **Precision CAD** | OpenCASCADE-based solid features including primitives, profile extrusion/revolution/loft, sweeps, transforms, booleans, fillets, chamfers, shells/offsets, arrays, mirrors, splits/trims, and sewing. CAD solids keep native STEP geometry and derived viewer meshes. |
| **Mesh and implicit geometry** | Manifold-backed mesh solids and booleans; OpenVDB level sets, sharp/smooth field operations and conversions; Gyroid and Schwarz lattices, including calibrated physical thickness/density and local density grading. Supported mesh imports include STL, OBJ, PLY, and GLB. |
| **Imports and inspection** | Managed STEP assembly import with names, hierarchy and placements; part and feature queries; dimensions and measurements; CAD clearance, assembly interference, sections, snapshots, and revision-pinned analysis evidence. |
| **Assemblies** | Separate CAD parts with named attachment frames and fixed, revolute, slider, or ball joints; optional closed-loop constraints; prescribed configurations; Chrono motion evidence and collision/clearance checks at declared sample times. |
| **Engineering analysis** | Gmsh meshing; CalculiX structural and thermal analyses; SU2 internal-flow analyses; materials and loads including supported anisotropic/laminate, contact, nonlinear, dynamic, and thermal-coupling routes. Analysis artifacts retain revision identity, native inputs, fields, and diagnostics. |
| **Exploration and optimization** | OpenMDAO parameter sweeps and derivative-free optimization; a bounded SU2 FFD adjoint route; and library-backed pyMOTO SIMP topology optimization with a faceted STEP transfer. Candidates are evaluated as evidence and do not silently replace the source design. |
| **Manufacturing and delivery** | Profile-based manufacturing checks and export to STEP, STL, 3MF, GLB, or a managed package with units, checksums, and revision dependencies. |

These areas describe implemented routes, not universal support for every combination of
geometry, material, load, solver, or manufacturing process. The live capability catalog is
the authority for the installed backends and operation schemas.

## Engineering evidence and current limits

The engine separates “the solver ran” from “the result is adequate for this design.” A single
analysis does not establish mesh adequacy. A verification study compares caller-declared
quantities over an explicit mesh sequence; transient studies can also compare time-step
refinement. Reports preserve convergence, conservation, mesh quality, adequacy, and requested
design-limit checks as separate findings. No result certifies a design or substitutes for an
engineer's review.

Known qualification boundaries include:

- Branching-flow and turbulent/transient fixtures exercise the native solvers, but the
  documented branch and turbulent cases still fail conservation or adequacy checks. A
  successful run for another setup does not establish an adequate result for those cases.
- SU2 adjoint sensitivities are qualified against finite differences for the DRAG response
  in the documented steady laminar FFD path. Other implemented coefficient paths need their
  own derivative qualification. The topology-optimized STEP is faceted and needs independent
  structural and manufacturing assessment.
- Manufacturing profiles include additive geometry checks, sampled minimum-wall evaluation,
  and CNC end/flank cutter-access screening. Reports expose coverage; these checks do not
  generate CAM toolpaths or certify a complete manufacturing process.
- Composite, contact, nonlinear, dynamic, and coupled-thermal options use native solver
  models, but adequacy remains specific to the requested materials, loads, mesh, and evidence.

Read the capability and result records for each run; do not infer support from the feature
list alone. Unsupported operations and representation conversions should fail explicitly.

## Quick start

### Requirements

- Python 3.14
- `uv`
- Node.js 24 (the viewer's CI runtime)
- Native CAD, field, rendering, or solver workers only for the capabilities that need them

Create the application environment in the repository. Python packages belong in `.venv`; the
native workers use their own locked, isolated environments.

```sh
python3.14 -m venv .venv
uv pip sync --python .venv/bin/python requirements-engineering.lock
uv pip install --python .venv/bin/python --no-deps -e .
npm ci --prefix viewer
```

Start both the API/MCP server and viewer from the project folder:

```sh
./start.sh
```

Keep the terminal open and press **Ctrl+C** to stop both services. The launcher prints the
viewer, MCP, and API documentation URLs. It checks dependencies and ports before starting;
if either service exits, it stops the other. It never terminates an existing server or
automatically installs dependencies. Native solvers and queued-analysis services retain
their separate setup described below.

To also run physics and queued optimization with the provisioned solver image:

```sh
./start.sh --analysis
```

This prepares the pinned local Redis service and starts the analysis worker. If the API
and viewer are already running, use `./start.sh --workers` in another terminal instead.
Docker Desktop/service must be running and the solver image must already be built.
Redis remains running after exit to preserve queue state. Check actual readiness through
MCP `engine_get_runtime_status`, HTTP `/api/runtime`, or:

```sh
.venv/bin/python -m design_engine.adapters.runtime
```

Docker discovery also covers standard macOS installation paths for desktop hosts with a
restricted PATH; `UGDE_DOCKER` explicitly selects a CLI. Qualification and runtime readiness
are separate findings.

If the default ports are occupied, stop the existing servers or choose another pair:

```sh
UGDE_API_PORT=8001 UGDE_VIEWER_PORT=5174 ./start.sh
```

The viewer proxy follows the selected backend port. An MCP client must use the corresponding
MCP URL printed by the launcher. `UGDE_DATA_DIR` still controls project storage. The launcher
resolves its own project folder, so it can also be invoked by absolute path.

Alternatively, start the API/MCP server and viewer in separate terminals:

```sh
.venv/bin/uvicorn design_engine.api.server:app --host 127.0.0.1 --port 8000
```

```sh
npm run dev --prefix viewer
```

The local viewer is at `http://127.0.0.1:5173/`; the MCP Streamable HTTP endpoint is
`http://127.0.0.1:8000/mcp/`. The FastAPI documentation is at `http://127.0.0.1:8000/docs`.
The service binds to loopback for local use. Project state defaults to `.data/`, which is
ignored by Git; set `UGDE_DATA_DIR` to use another local data directory.

### Connect an MCP client

Add `http://127.0.0.1:8000/mcp/` as a **Streamable HTTP** MCP server in the client. The server
exposes typed tools over the same application services used by the HTTP API. There is no
separate tool implementation or model-specific geometry logic.

For a new design, use this sequence:

1. Call `engine_get_capabilities` to discover operations, schemas, units, representations,
   backend requirements, and current qualification status.
2. Call `engine_initialize_workspace` with an idempotency key and a project name.
3. Build or modify the design through `engine_execute`. Use named outputs, object metadata,
   explicit units, an expected source revision, and an idempotency key; compose dependent
   mutations in one atomic batch where useful.
4. Read `engine_get_project_context`, `engine_get_model_tree`, and `engine_get_part` to ground
   later edits in the current project structure and part identities. When editing “this part,”
   use the viewer's explicit selection context and its revision-pinned selection token.
5. Use `engine_inspect`, analysis/optimization tools, and delivery operations against the
   intended revision. Long-running work uses jobs; inspect job status and its evidence before
   relying on the result.
6. Open the viewer with the workspace ID in its URL fragment, for example
   `http://127.0.0.1:5173/#<workspace-id>`, to follow the design.

Mutations use revision guards and publish atomically. A stale revision, ambiguous target,
unsupported conversion, or unavailable backend is an error to resolve—not a reason to guess a
part or silently switch algorithms. See the [prompting manual](docs/prompting-manual.md) for
how to describe design intent, constraints, part edits, and engineering studies to an agent.

## Architecture

```text
MCP client / browser viewer
            │
     FastAPI + MCP SDK
            │
 typed operation registry and application services
            │
   adapters, managed artifacts, isolated workers
            │
OpenCASCADE · Manifold · OpenVDB · Gmsh · CalculiX · SU2 · OpenMDAO · pyMOTO · Chrono
```

- **Application:** Python contracts, units, revisions, parameters, operation composition,
  validation, provenance, job lifecycle, and delivery.
- **Geometry and engineering:** thin adapters around the selected native libraries. Native
  handles stay in their owning adapters/workers; the engine stores managed artifacts and
  typed metadata rather than large geometry payloads in MCP messages.
- **Persistence:** SQLite metadata plus revision-owned files under `.data/` by default.
  Celery/Redis provide queued analysis execution when that optional service is configured.
- **Viewer:** TypeScript, Three.js, WebGL2, and GLTFLoader render derived GLB previews. Native
  CAD/mesh/field artifacts remain authoritative; the viewer is not an editor or an analysis
  approval surface.

## Optional native services

The quick start runs the application and viewer. Capabilities backed by native libraries need
their qualified worker environment. They are intentionally isolated from the application
virtual environment:

| Capability | Runtime / setup guide |
| --- | --- |
| OpenCASCADE CAD and STEP | Locked worker environments in [`worker-envs/opencascade/`](worker-envs/opencascade/) |
| OpenVDB fields and lattices | Locked worker and native binding in [`worker-envs/openvdb/`](worker-envs/openvdb/) |
| CalculiX, SU2, Gmsh, optimization, queued studies | Linux/amd64 analysis image and worker in [`worker-envs/analysis/README.md`](worker-envs/analysis/README.md); queued jobs also need Redis and a Celery worker |
| Project Chrono assembly dynamics | Locked worker in [`worker-envs/chrono/`](worker-envs/chrono/) |
| PyVista/VTK snapshots and field inspection | Optional render dependencies in `requirements-engineering.lock` and the corresponding inspection specification |

The server's capability discovery reports what the active configuration can run. Missing
workers do not trigger a hidden substitute implementation.

## Development and checks

The executable style and architecture rules live in
[`docs/engineering-standards.md`](docs/engineering-standards.md). The GitHub Actions workflow
is configured for pushes and pull requests and includes Python format/lint/type checks,
backend tests, viewer format/lint/type/build/browser checks, and dedicated real-library jobs
for CAD, fields, and analysis. A workflow definition is not evidence that a remote run passed;
check the run result in GitHub.

Common local gates:

```sh
.venv/bin/ruff format --check src tests worker-envs/opencascade worker-envs/openvdb worker-envs/chrono worker-envs/analysis/worker.py
.venv/bin/ruff check src tests worker-envs/opencascade worker-envs/openvdb worker-envs/chrono worker-envs/analysis/worker.py
.venv/bin/mypy src
.venv/bin/pytest -q
npm run format:check --prefix viewer
npm run lint --prefix viewer
npm test --prefix viewer
npm run build --prefix viewer
npm run test:browser --prefix viewer
```

Native integration tests require the relevant locked worker and should be run with its
`UGDE_REQUIRE_*` flag so a missing backend cannot silently turn a required qualification into
a skip. See the workflow and subsystem setup guide for the exact environment.

## Documentation map

- [Engineering agent system prompt](docs/engineer-system-prompt.md) — copyable MCP design
  instructions covering mechanical design quality, structured projects, visual refinement,
  engineering evidence, and evaluation scenarios.
- [Master specification](docs/specifications/master-specification.md) — product scope, stack,
  design-document model, trust boundaries, and required behavior.
- [Engineering standards](docs/engineering-standards.md) — implementation, testing, and
  environment rules.
- [Prompting manual](docs/prompting-manual.md) — practical agent prompting for the completed
  engine.
- [MCP operations contract](docs/specifications/02-operation-contracts.md) — tool envelope,
  revision rules, errors, jobs, retries, and artifact behavior.
- [Project structure and context](docs/specifications/37-project-structure-and-context.md) —
  part names, groups, instances, focus tokens, and project reads.
- [Viewer contract](docs/specifications/04-inspection-and-viewer.md) — camera, themes,
  selection, X-ray, model tree, live refresh, and revision history.
- [Subsystem specifications](docs/specifications/) — detailed geometry, import, assembly,
  manufacturing, analysis, verification, material, and optimization contracts.

The original user specification is retained as historical context at
[`docs/reference/original-master-specification.md`](docs/reference/original-master-specification.md).
