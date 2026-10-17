# 25 — Engineering inspection and snapshots

Implementation contract v1. Inspection derives evidence from a pinned revision without
changing geometry, history or revision pointers. Blender remains deferred.

`engine_inspect` and `POST /api/inspect` accept workspace, source revision, idempotency
key and one registered operation (`id`, `name`, `version`, `arguments`). Only inspection
operations are accepted; they do not compose inside mutation batches. The registry
declares `read` or `derive` effects. Evidence artifacts belong to the inspected revision;
retries return the same result and conflicting key reuse fails. Historical revisions are
inspectable even after main changes. Inputs resolve only revision-owned objects and
workspace-owned artifacts, never arbitrary filesystem paths.

## Qualified operations

- `inspection.cad_clearance`: two distinct authoritative CAD objects. OpenCASCADE
  minimum-distance and solid-intersection queries report separation in mm, nearest
  points, intersection volume in mm³ and separated/touching/interfering status.
  Containment is interference, not positive clearance. Touching means distance within
  1e-6 mm with intersection volume no greater than 1e-6 mm³. Results are numerical
  evidence at these tolerances, not continuous motion or manufacturing guarantees.
- `inspection.section`: explicit object selection, origin/normal plane and mm units.
  VTK slices canonical millimeter triangles, producing a managed VTP line artifact,
  per-object line lengths and segment counts. An empty section succeeds with explicit
  empty status. CAD uses an explicit tessellation tolerance; mesh uses authoritative
  triangles; fields use OpenVDB extraction and report voxel resolution. These are
  triangle sections, not exact CAD curves or precision wall-thickness certification.
- `inspection.snapshot`: explicit object selection, absolute camera position/focal point/
  up vector, orthographic scale in mm, bounded image dimensions, color/opacity and
  optional clipping plane. PyVista/VTK offscreen rendering produces PNG plus camera,
  conversion, revision and backend metadata. The MCP snapshot alias returns native
  image content alongside that structured result. No image is evidence of structural
  adequacy or numerical clearance.

Triangle preparation never reads derived GLB previews. Native CAD tessellation and
OpenVDB extraction use existing adapters; originals remain unchanged. Conversions record
artifact IDs, backend and resolution. Bound scene selection to 64 objects, triangles to
two million, image edges to 2048 pixels and subprocesses to 120 seconds. Workers must
close plotters and stop on timeout. Missing render dependencies fail explicitly.

Viewer inspection adds object selection/isolation, opacity, fit and orthogonal views,
and a numerical axis-aligned clipping plane in mm. Three.js performs clipping; this
does not alter/export geometry. New revision loads reset object-specific controls and
retain existing complete-scene/stale-load protection. Viewer controls never imply an
engineering measurement.

## Acceptance

Real OpenCASCADE fixtures cover separated, contacting, intersecting and contained boxes
with analytic distances/volumes. Real VTK sections expose a hollow model's inner and
outer boundaries and return known lengths for axis-aligned boxes. Explicit historical
revision inspection, artifact isolation, idempotent retries and failure cleanup leave
geometry/pointers untouched. Real offscreen PNGs have requested dimensions and visible
foreground; fixed cameras, clipping and transparency have recorded metadata and visual
review. Browser tests verify selection, clipping and reset across complete revision loads.

PyVista 0.49.1 and VTK 9.7.1 are pinned in a separate render dependency lock, installed
only in the application `.venv`. Required Linux rendering CI qualifies the EGL/software
offscreen path. macOS Cocoa offscreen qualification is recorded separately; it may
require access to the host graphics session and is not advertised as display-free Linux.
