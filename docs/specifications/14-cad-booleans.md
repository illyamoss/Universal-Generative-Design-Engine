# 14 — Precision CAD booleans

Status: accepted implementation slice v1. Real OpenCASCADE truth-table,
STEP/GLB, dependency recovery, and MCP through-hole fixtures passed in the
qualified macOS ARM64 worker environment.

## Contract

- `geometry.cad_boolean`, version 1. Arguments: `target_id`, `tool_id`, `mode`
  (`union`, `difference`, or `intersection`), optional backend `opencascade`.
  Operands must be distinct OpenCASCADE objects in the request's source revision.
  Difference means target minus tool. Their managed STEP files supply geometry
  and existing placement; no client filesystem paths or implicit conversions.
- OpenCASCADE performs fusion, cut, or common with its existing native defaults.
  No changed fuzzy tolerance, custom Boolean algorithm, or fallback is introduced.
- Success retains the target's ID and label, sets its shape kind to `cad_boolean`,
  publishes new STEP/GLB artifacts and native measurements, and removes the tool
  from the active object list. The result reports `removed_object_ids`. Unrelated
  objects are unchanged. Source artifacts and earlier revisions remain immutable;
  the applied record identifies both input object IDs and native artifact IDs.
- Results contain one or more valid volumetric solids. Disconnected results are
  supported and report `measurements.solid_count`; they are not represented as a
  guaranteed joined solid. Geometry containing free lower-dimensional pieces is
  rejected rather than silently dropping those pieces.
- Empty results and face/edge-only intersections return `empty_result`, preserving
  both operands and the current revision. Invalid input returns `invalid_input`,
  absent/foreign objects return `not_found`, unsupported representations return
  `unsupported_operation`, and unexpected native/process failures return
  `backend_failure`.
- STEP round-trip must preserve native validity, bounds, volume, and solid count.
  Preview generation uses the existing 0.1 mm / 0.5 rad settings. The existing
  120-second worker budget, one-operation request, revision conflict protection,
  and idempotency rules apply. A result can be translated or used in another
  Boolean. This slice does not add mesh/field Boolean routes or a rebuild graph.

Example arguments:

```json
{"target_id": "obj_plate", "tool_id": "obj_cutter", "mode": "difference"}
```

## Acceptance

1. A real-library truth table tests all three modes with overlapping, disjoint,
   face-touching, contained, coincident, and splitting operands. Independent box
   volumes/bounds and expected solid counts match within 1e-6 mm³ / mm. Empty
   outcomes return the declared code without changing either operand.
2. Subtract a radius-3 mm through-cylinder from a 40 × 30 × 5 mm plate. Native
   volume is `6000 - 45π` mm³ and the result is one valid solid. STEP reopens with
   matching measurements; GLB is watertight, contains the through-hole, and has
   matching world-space bounds in metres. Source bytes remain unchanged.
3. Reject equal IDs, missing/foreign operands, mesh operands, and invalid modes
   without publishing state. Missing/corrupt managed sources and interrupted
   workers fail safely; restoring the dependency permits retry with the same key.
4. Reopen/idempotent replay preserves the result, consumed-tool identity, history,
   and siblings. Native translation and a subsequent Boolean accept the result.
5. An MCP client discovers the schema, creates/positions operands, subtracts the
   cutter, and inspects the resulting revision and measurements through the
   existing generic operation path. Required native CI includes these fixtures.
