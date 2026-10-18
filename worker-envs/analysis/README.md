# Qualified analysis worker

The application stays in the repository `.venv`. This isolated Linux/amd64 worker uses
Gmsh 4.15.2, CalculiX 2.21, SU2 8.5.0 with reverse-mode automatic differentiation,
meshio 5.3.5 and NumPy 2.2.6 under Python 3.12. It includes `SU2_CFD_AD`, `SU2_DOT_AD`
and `SU2_DEF`. The pinned
Gmsh SDK has no Linux arm64 wheel; Apple Silicon runs this image through Docker's amd64
support. The supplemental Linux OpenCASCADE lock supports the required CI pipeline;
its platform run is checked by CI rather than assumed from the macOS qualification.
Qualification applies to these versions and the bounded cases in specs 28–30. Internal flow
covers one or more fluid volumes, named planar multi-ports/branches, laminar/SA/SST models and steady/dual-time transient flow with no-slip walls. The new shape-adjoint path is limited to steady laminar internal-flow drag with user-declared SU2 FFD control points. It preserves the source CAD revision and returns the optimized solver mesh; it does not claim CAD-parameter gradients. See specs [28](../../docs/specifications/28-meshing-and-linear-analysis.md), [29](../../docs/specifications/29-analysis-verification.md), and [30](../../docs/specifications/30-design-optimization.md) for qualification and residual-versus-physical-adequacy boundaries. Other CFD models remain unsupported.

```sh
uv pip install --python .venv/bin/python -r requirements-engineering.lock
docker build --platform linux/amd64 -t ugde-analysis:gmsh4.15.2-ccx2.21-su2.8.5.0 worker-envs/analysis
UGDE_REQUIRE_OCC=1 UGDE_REQUIRE_ANALYSIS=1 .venv/bin/pytest -q tests/test_analysis.py tests/test_optimization.py
```

`os-packages-amd64.lock` pins every Debian package; the Python lock has hashes. Retained
runtime evidence includes actual versions, OS inventory and worker/source checksums.
Requalify updates deliberately. Native work runs offline with resource limits and an
independent 600-second container watchdog (the host retains a 180-second limit for ordinary
analysis runs; direct/adjoint/projection evaluations have a 600-second host limit). No system Python installation is modified.

For queued analysis, run the specified broker and worker on the same host/data directory:

```sh
docker run --name ugde-redis -p 127.0.0.1:6379:6379 -v ugde-redis:/data \
  redis:7.2@sha256:46f15cf64fdef63e483dcda99e74e3d51c017b1175547b6bb874152ee2391aad \
  redis-server --appendonly yes
UGDE_DATA_DIR=.data UGDE_BROKER_URL=redis://127.0.0.1:6379/0 \
  .venv/bin/celery -A design_engine.workers.analysis_tasks:app worker \
  --pool=solo --concurrency=1 --queues=analysis
```

Use the same `UGDE_DATA_DIR`/`UGDE_BROKER_URL` for the API. Redis is loopback-only in this
local deployment. SQLite retains durable job state/results; Celery handles delivery.
Submission/status/cancel/retry use `/api/jobs` or their MCP aliases. `/api/analyze` remains
a bounded synchronous convenience. Three attempts, late acknowledgments and attempt
leases prevent duplicate/stale publication. Cancellation polls at 250 ms; container cleanup
and publication guards enforce it. These jobs currently cover analysis only.

Gmsh, CalculiX and SU2 remain separate native programs in this worker; retain their
upstream distribution notices when shipping images. meshio and NumPy carry their upstream
MIT/BSD notices.
Celery/Kombu and the Redis client have their upstream BSD/MIT licenses; the pinned Redis
7.2 server retains its BSD license. Additional physics models need new qualification.

Optional `verification` on the existing analysis arguments runs an explicit mesh sequence; use the ordinary queued interface for long studies. Every level retains native evidence, and the finest mesh supplies the selected field artifact. Live solver polling renews the attempt lease between and during levels. The existing watchdog/memory/node/element budgets apply to each native run; the 256 MiB delivery limit applies to the complete study. Failed/cancelled studies publish no accepted partial solution. A numerical adequacy pass covers the declared spatial quantities and global checks only; transient time-step and turbulence wall-resolution qualification remain separate.

## Optional published composite damage runtime

Build after the base image, from the pinned native source and licensed vendored UMAT:

```sh
docker build --platform linux/amd64 -t ugde-analysis:gmsh4.15.2-ccx2.21-su2.8.5.0-hashin1 worker-envs/analysis/composite
UGDE_REQUIRE_OCC=1 UGDE_REQUIRE_ANALYSIS=1 .venv/bin/pytest -q tests/test_engineering_materials.py tests/test_material_completion.py tests/test_composite_damage.py
```

`hashin_3d` selects this image; other materials retain the base image. Set
`UGDE_COMPOSITE_IMAGE` only to an intentionally provisioned equivalent. The pinned BSD-3-Clause
Hashin source, license, citation, compiler package lock and CELENT ABI bridge are in
`composite/`; the bridge delegates all damage integration to the published model.
See [material/load completion](../../docs/specifications/32-engineering-materials-completion.md)
for public parameters, native qualification and model/evidence boundaries.
