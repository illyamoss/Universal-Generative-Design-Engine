# Universal Generative Design Engine

An MCP-controlled industrial engineering system for precision CAD, engineered meshes and fields, mechanical assemblies, physics, optimization and manufacturing delivery.

- [Prompting manual (fully built engine)](docs/prompting-manual.md)
- [Corrected master specification](docs/specifications/master-specification.md)
- [Design document and revisions](docs/specifications/01-design-document.md)
- [Operations and MCP contracts](docs/specifications/02-operation-contracts.md)
- [Geometry and CAD backends](docs/specifications/03-geometry-backends.md)
- [Engineering inspection and viewer](docs/specifications/04-inspection-and-viewer.md)
- [Assemblies, physics and optimization](docs/specifications/05-assemblies-physics-and-optimization.md)
- [Manufacturing and export](docs/specifications/06-manufacturing-and-export.md)
- [First vertical slice](docs/specifications/07-first-vertical-slice.md)
- [Primitive expansion slice](docs/specifications/08-primitive-expansion.md)
- [OpenCASCADE worker qualification](docs/specifications/09-opencascade-worker-qualification.md)
- [Precision CAD box slice](docs/specifications/10-precision-cad-box.md)
- [Precision CAD sphere and cylinder slice](docs/specifications/11-cad-sphere-cylinder.md)
- [Closed-profile CAD extrusion slice](docs/specifications/12-cad-profile-extrusion.md)
- [Multiple objects and CAD placement slice](docs/specifications/13-multiple-objects-and-placement.md)
- [Precision CAD booleans slice](docs/specifications/14-cad-booleans.md)
- [Precision CAD rotation slice](docs/specifications/15-cad-rotation.md)
- [Parameter-driven rebuilds slice](docs/specifications/16-parametric-rebuilds.md)
- [Design alternatives slice](docs/specifications/17-design-alternatives.md)
- [Atomic operation batches slice](docs/specifications/18-atomic-operation-batches.md)
- [CAD profile revolution slice](docs/specifications/19-cad-profile-revolution.md)
- [CAD profile loft slice](docs/specifications/20-cad-profile-lofts.md)
- [Advanced CAD features](docs/specifications/21-advanced-cad.md)
- [Mesh and field modeling](docs/specifications/22-mesh-field-modeling.md)
- [Physical lattices, mesh interchange and field distance](docs/specifications/23-physical-lattices-and-field-distance.md)
- [Managed STEP import and component reuse](docs/specifications/24-managed-step-import.md)
- [Engineering inspection and snapshots](docs/specifications/25-engineering-inspection.md)
- [Prescribed CAD assemblies](docs/specifications/26-prescribed-cad-assemblies.md)
- [Engineering materials, loads and native qualification](docs/specifications/32-engineering-materials-completion.md)
- [Reusable patterned-pocket operations](docs/recipes/patterned-pockets.json)
- [Engineering standards](docs/engineering-standards.md)
- [Agent instructions](AGENTS.md)
- [Original user specification](docs/reference/original-master-specification.md)

The industrial engineering scope and named engineering technology stack are retained. Custom code is limited to integration, state, contracts, declarative recipes, orchestration, and verification. Numerical and geometry algorithms remain library responsibilities.

Current status: Managed STEP import through OpenCASCADE XDE supports complete solid assemblies or selected components, retaining source files, names, hierarchy and placements while normalizing declared units. See [24](docs/specifications/24-managed-step-import.md) for limits and assembly metadata boundaries. Manifold-backed box, sphere and cylinder creation and mesh Booleans are implemented with authoritative OBJ sources and derived GLB previews. OpenVDB level-set spheres, sharp and exponential smooth field Booleans, mesh-to-field and field-to-mesh conversion, and clipped Gyroid/Schwarz P/Schwarz D lattice recipes are implemented and tested against the real libraries. Grid spacing, lattice thresholds, density gradients, resource caps and CSG approximation semantics are explicit in [spec 22](docs/specifications/22-mesh-field-modeling.md). OpenCASCADE precision CAD includes boxes, spheres, cylinders, closed-profile extrusion/revolution, ruled/smooth polygon-profile lofts, translation, rotation and union/difference/intersection operations. CAD booleans replace the target, consume the tool in the active scene, preserve source assets in history and report disconnected solid counts; empty results leave the scene unchanged. Workspaces hold up to 64 objects and retain applied-operation records and scoped scalar parameters. The viewer loads every object as a complete scene, with failed/stale-load protection and resource cleanup. Advanced CAD adds cones/tori, polyline/spline/arc sweeps, constant-radius fillets, symmetric chamfers, signed shells/offsets, linear/circular arrays, mirrors, plane splits/trims and closed-solid sewing. Geometric selection queries enforce expected match counts; native topology measurements support inspection without unstable indices. CAD solids retain editable STEP artifacts and derived GLB previews with native measurements. Revisions are immutable and worker failures can retry safely. Named unit-aware parameters and arithmetic expressions can drive geometry inputs; parameter edits atomically replay up to 32 modeling operations from the first binding, including downstream placements and booleans. Up to 16 revision pointers support fork, independent edits/rebuilds, stored measurement comparison and promotion/restoration without copying assets. Atomic batches compose up to 16 geometry/parameter operations with named object references and publish one revision only when every step succeeds. Optimization now includes OpenMDAO sweeps and COBYLA, SU2 FFD force/moment coefficient adjoints, and pyMOTO SIMP topology optimization with faceted STEP transfer; native adjoint qualification remains DRAG-specific, and topology candidates still require independent adequacy/manufacturing checks. Selective rebuilds, persistent topology identities and broader manufacturing process checks remain unverified or unimplemented. Engineering sections and offscreen snapshots use explicit conversion tolerances; exact CAD clearance uses native solids. Revision-pinned structural and thermal scalar fields remain available as colored result artifacts with units and numeric ranges through inspection operations; see [viewer contract](docs/specifications/04-inspection-and-viewer.md).

## Local Python environment

Use Python 3.14 in an isolated virtual environment. Install the pinned dependencies and local package:

```sh
python3.14 -m venv .venv
source .venv/bin/activate
uv pip sync --python .venv/bin/python requirements-engineering.lock
uv pip install --python .venv/bin/python --no-deps -e .
npm ci --prefix viewer
```

Start the API/MCP server and viewer in separate terminals:

```sh
.venv/bin/uvicorn design_engine.api.server:app --host 127.0.0.1 --port 8000
npm run dev --prefix viewer
```

MCP connects at `http://127.0.0.1:8000/mcp/`. Use `engine_initialize_workspace`, then `engine_get_capabilities` and `engine_execute` with a `geometry.box` operation. Open the viewer at its local Vite address with `#<workspace-id>` to preview the current GLB. The `/api` HTTP routes expose the same workspace/revision/artifact data to the viewer.

CI runs these gates for each push and pull request, including macOS ARM64 real OpenCASCADE and OpenVDB integration jobs. Python checks: `.venv/bin/ruff format --check src tests worker-envs/opencascade worker-envs/openvdb worker-envs/analysis/worker.py`, `.venv/bin/ruff check src tests worker-envs/opencascade worker-envs/openvdb worker-envs/analysis/worker.py`, `.venv/bin/mypy src`, and `.venv/bin/pytest -q`. Viewer checks: `npm run format:check --prefix viewer`, `npm run lint --prefix viewer`, `npm test --prefix viewer`, `npm run build --prefix viewer`, and `npm run test:browser --prefix viewer`. With the qualified native worker available, `UGDE_REQUIRE_OCC=1 npm run test:browser --prefix viewer` also requires the native CAD multi-solid browser fixture; the macOS native job runs it.

The viewer's development-only test tools are Vitest (MIT) and Playwright (Apache-2.0), pinned in the package lock. Install Chromium once before local browser checks:

```sh
npx --prefix viewer playwright install chromium
npm run test:browser --prefix viewer
```

Browser checks launch an isolated test API/viewer on ports 18000/15173 and store test state under ignored `.data/browser-tests/`.

Native backends will use their separately qualified environments. Local state is stored under `.data/` by default and is ignored by Git.

The isolated OpenCASCADE worker was qualified on macOS ARM64 with a reproducible platform lock. Rebuild it and run its B-Rep/STEP probe with:

```sh
conda create --prefix .data/native-workers/opencascade --file worker-envs/opencascade/conda-osx-arm64.lock
.data/native-workers/opencascade/bin/python worker-envs/opencascade/probe.py
```

The isolated OpenVDB 13.1 worker has a separate Python environment and committed macOS ARM64 explicit lock. Recreate it with `conda create --prefix .data/native-workers/openvdb --file worker-envs/openvdb/conda-osx-arm64.lock`, then run its real-library integration tests with `UGDE_OPENVDB_PYTHON=.data/native-workers/openvdb/bin/python UGDE_REQUIRE_OPENVDB=1 .venv/bin/pytest -q tests/test_mesh_fields.py`.

Physical lattice walls/global density, managed STL/OBJ/PLY/GLB solid imports, CAD tessellation, sign-preserving field reinitialization and distance-gated offsets are specified in [23](docs/specifications/23-physical-lattices-and-field-distance.md). After recreating the locked OpenVDB environment, build its thin native CSG/distance executable before starting the server:

```sh
.data/native-workers/openvdb/bin/python worker-envs/openvdb/build.py
UGDE_REQUIRE_OPENVDB=1 .venv/bin/pytest -q tests/test_mesh_fields.py tests/test_mesh_completion.py
```

The native build requires a C++17 Clang toolchain; its libraries, development headers and clang-format are pinned in the worker lock. Only the ignored worker environment receives compiled binaries.

Engineering inspection uses `engine_inspect` / `POST /api/inspect` for revision-pinned
CAD clearance, triangle section VTP artifacts and offscreen PNG snapshots. The
`engine_snapshot` alias additionally returns native MCP image content. Install the
optional pinned render environment in `.venv` with `uv pip install --python .venv/bin/python
-r requirements-engineering.lock`, then run `UGDE_REQUIRE_RENDER=1 .venv/bin/pytest -q
tests/test_inspection.py`. CAD queries additionally require the locked OCC worker; field
sections require OpenVDB. The browser viewer is a full-screen, view-only real-time preview
with orbit, pan and zoom; inspection controls remain available through API/MCP operations.
See [25](docs/specifications/25-engineering-inspection.md)
for representation/tolerance and graphics-backend limits.

Prescribed CAD assemblies use `assembly.define` and `assembly.configure` in the existing
execution registry. Named attachment frames and fixed/revolute/slider/ball tree joints
place 2–16 separate CAD parts from immutable reference STEP geometry.
`inspection.assembly_interference` checks every part pair at the selected configuration.
See [26](docs/specifications/26-prescribed-cad-assemblies.md) for units, limits, stale
attachments and the boundary between prescribed placement and kinematic solving.

Manufacturing and delivery: revision-pinned FDM closure, envelope and unsupported-overhang checks use named profiles. Unqualified wall-thickness/tool-access rules report `not_evaluated`. STL, 3MF, GLB, native CAD STEP and hybrid packages retain geometry, declared units, checksums and managed revision dependencies. See [27](docs/specifications/27-manufacturing-and-delivery.md). Install the engineering lock for the 3MF writer dependencies. Broader material/contact/nonlinear qualification remains scoped as documented in [31](docs/specifications/31-engineering-materials-and-loads.md) and [32](docs/specifications/32-engineering-materials-completion.md).


Engineering analysis now includes Gmsh quadratic-tetrahedron meshing, CalculiX isotropic
static elasticity and steady conduction for individual CAD solids, plus SU2 internal
incompressible flow over one or more CAD volumes with named multiple/angled ports, branching
and parallel passages, laminar/SA/SST models and steady/transient modes. Revision-pinned
fields, SI units, signed mesh-quality checks and native input/output packages are retained.
Axial-bar, heated-bar, bending and straight-duct references qualify numerical results;
branching, turbulence and transient fixtures exercise the real libraries and report
convergence separately. One run does not establish mesh adequacy or design approval.
Optional verification studies run at least three explicitly requested mesh sizes, retain
all native inputs/results and assess selected-quantity stability, convergence and
conservation. Transient fluid studies can also refine time steps over an unchanged physical
duration and compare final, peak or minimum quantity values across the saved steps. A transient
adequacy pass requires both spatial and temporal evidence. The current real transient fixture
shows step-sensitive pressure peaks and failed mass balance, so it is correctly rejected; no
transient design is yet qualified as adequate. Design limits are checked separately.
The coarse angled branch converges
with explicitly requested first-order FDS but fails mass balance, so it is not reported
as adequate. See [analysis](docs/specifications/28-meshing-and-linear-analysis.md) and
[verification](docs/specifications/29-analysis-verification.md).

Celery/Redis analysis jobs support submission, status, cancellation, bounded retry and
worker-restart recovery with atomic evidence publication. Use `engine_submit_analysis`
(or `engine_run_async_simulation`) and `engine_get_job` / `engine_cancel_job`; HTTP uses
`POST /api/jobs` and its status/cancel/retry routes. The bounded synchronous convenience
is `engine_analyze` / `POST /api/analyze`. `inspection.result_snapshot` and the existing
MCP image aliases show solved fields with units and reject mismatched source revisions.
See the [native worker setup](worker-envs/analysis/README.md). Optimization routes and
their qualification limits are documented in [30](docs/specifications/30-design-optimization.md).
