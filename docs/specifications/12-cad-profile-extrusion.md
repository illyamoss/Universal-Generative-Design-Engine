# 12 — Closed-profile CAD extrusion

Status: accepted implementation slice v1. Native geometry, STEP/GLB interchange,
failure recovery, and MCP execution passed in the qualified macOS ARM64 worker.
Extends the existing OpenCASCADE worker and revision/artifact path.

## Contract

- `geometry.cad_extrude`, version 1, backend `opencascade`.
- Arguments: `profile` is 3–128 unique `[x, y]` vertices in traversal order,
  `height` is finite and in `(0, 10000]`, and `unit` is `mm`. Coordinates are
  finite and in `[-5000, 5000]`. The last edge closes back to the first vertex;
  do not repeat the first vertex. Clockwise and counterclockwise outlines work.
- The profile lies in the XY plane at Z=0 and extrudes along +Z. Concave profiles
  are supported. Holes, curved edges, draft, and arbitrary extrusion axes are
  outside this operation's current contract.
- OpenCASCADE builds the closed wire, planar face, and prism. Its native validity
  checks reject self-intersections, degenerate faces, and invalid solids. Edges
  with endpoints coincident within 1e-6 mm are rejected through native point
  queries; the worker does not silently repair or simplify the supplied profile.
- Output is one `opencascade_brep` object with editable STEP, derived GLB, native
  volume/bounds and backend versions. STEP round-trip, preview settings (0.1 mm
  linear / 0.5 rad angular deflection), 120-second timeout, revisions, and
  idempotency follow the existing CAD solid path. The workspace object budget
  and composition behavior follow [13](13-multiple-objects-and-placement.md).
- Invalid profiles return `invalid_input`; unexpected native/process failures
  return `backend_failure`. Both preserve the accepted revision and artifacts.
  Generic MCP execution uses the existing registry; the primitive alias excludes
  this profile operation.

Example arguments:

```json
{
  "backend": "opencascade",
  "profile": [[0, 0], [20, 0], [20, 5], [5, 5], [5, 10], [0, 10]],
  "height": 5,
  "unit": "mm"
}
```

## Acceptance criteria

1. Native rectangle, reversed-winding rectangle, concave L-profile, and translated
   triangle fixtures match independent analytic volumes and bounds within 1e-6
   mm³ / mm. The example above has area 125 mm² and volume 625 mm³.
2. STEP reload retains validity/measurements; GLB is watertight with matching
   volume/bounds after conversion to metres. Both artifacts remain retrievable
   after reopening the workspace. Idempotent replay returns the same revision.
3. Self-intersecting, collinear, repeated-vertex, near-coincident-edge, non-finite,
   out-of-budget, and incorrect-unit/backend inputs fail without publication.
   A corrected retry can use a failed attempt's key and original revision.
4. An MCP client discovers the exact schema, creates an extrusion via
   `engine_execute`, and inspects its revision and native measurements.
5. The OpenCASCADE CI job requires these real-library fixtures; missing workers
   fail that job rather than qualifying through skipped tests.
