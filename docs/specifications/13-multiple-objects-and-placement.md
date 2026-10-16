# 13 — Multiple objects and CAD placement

Status: accepted implementation slice v1. Real native geometry, recovery, viewer
logic, and Chromium browser acceptance checks passed. Extends the existing
registry, native worker, snapshots, and viewer without introducing a new scene
or geometry framework.

## Contract

- Existing creation operations append an object, preserving every existing
  object and artifact reference. A workspace supports at most 64 objects.
  This initial slice accepts one operation; [18](18-atomic-operation-batches.md) subsequently adds atomic batches.
- `document.set_width` finds its Manifold box by object ID and updates only that
  object, including in a mixed mesh/CAD workspace.
- Root parameter names are scoped as `<object_id>.<parameter>`. Legacy unscoped
  aliases for the first object's parameters remain readable and update with that
  object; adding/editing other objects cannot overwrite them. Older snapshots
  need no migration: existing fields remain readable and scoped values are added
  as an object is created or edited.
- Applied operation records are retained in order and identify their output
  object. Operation IDs must be unique within a revision's history. This is not
  yet a dependency graph or a general parametric rebuild implementation in this slice; [16](16-parametric-rebuilds.md) adds bounded parameter-driven rebuilds.
- `geometry.cad_translate`, version 1: `object_id`, optional backend
  `opencascade`, and `translation: {value: [dx, dy, dz], unit: "mm"}`. Components
  are finite and in `[-10000, 10000]`. This is a relative translation, applied
  through OpenCASCADE to the object's managed STEP source. Resulting coordinates
  must remain within `[-10000, 10000]` mm (1e-6 mm tolerance).
- Translation retains the object's ID, label, and source shape kind, but creates
  new STEP/GLB artifacts and native world-space measurements. Placement is baked
  into those artifacts; the viewer does not apply a second transform. Subsequent
  translations load the accepted STEP result, preserving earlier placements.
- Missing/cross-workspace objects return `not_found`; a mesh target returns
  `unsupported_operation`; invalid quantities/budgets return `invalid_input`.
  Worker failures preserve the entire accepted scene. Existing revision
  conflict/idempotency behavior applies.
- The viewer validates workspace/revision responses and loads every object's
  preview into one Three.js group. A scene is replaced only after all previews
  load successfully. Failure reports that the previous revision remains visible.
  Obsolete/failed/replaced groups release geometry, materials, and textures;
  superseded HTTP requests are cancelled. No partial scene becomes current.

## Acceptance

1. Create multiple real Manifold objects, edit the second box, reopen snapshots,
   and verify unaffected objects, artifact bytes, parameter ownership, history,
   and first-object compatibility aliases.
2. Compose mesh and real OpenCASCADE objects; translate a CAD box by
   `[30,-10,5]` mm and then `[-5,0,0]`. Its volume stays 1000 mm³ and final bounds
   are `[25,-10,5]`–`[45,0,10]` within 1e-6 mm; STEP reload and metre-scaled GLB
   agree. Original and sibling assets remain unchanged.
3. Reject missing/foreign/mesh targets, non-finite/wrong-unit/out-of-budget
   translations, duplicate operation IDs, and excessive object counts without
   publishing a revision. An interrupted placement can retry safely.
4. Viewer logic tests cover all-object loading, response validation, failed-load
   cleanup, and disposal of shared resources. Playwright loads two real previews,
   rejects partial loading, and verifies superseded requests cannot replace the
   selected scene. Browser tests and logic tests are executable in CI.

## Test dependencies

Vitest supplies viewer logic tests and Playwright supplies browser acceptance;
both are development-only, pinned in the viewer manifest/lock. They add no
production runtime or geometry implementation.

The viewer's Vite and TypeScript ESLint pins were updated within their existing
major versions to address concrete advisories discovered during test setup.
