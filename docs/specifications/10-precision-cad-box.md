# 10 — Precision CAD box

Status: accepted implementation slice v1. Adds one public OpenCASCADE-backed
precision solid operation through the existing registry and revision workflow.

## Contract

- Operation: `geometry.cad_box`, version 1, backend `opencascade`, input dimensions
  `(x, y, z)` in millimetres, each finite and in `(0, 10000]`.
- OpenCASCADE constructs and validates the native B-Rep in its isolated worker.
- The accepted object identifies `opencascade_brep` representation and stores an
  immutable STEP artifact as its authoritative editable geometry.
- The same worker meshes the B-Rep to STL using a 0.1 mm linear deflection and
  0.5 rad angular deflection. The application converts that STL to GLB in metres
  for the existing viewer. Preview is derived and is not the editable source.
- Results include native volume and axis-aligned bounds in mm, plus distinct STEP
  and GLB artifact IDs. Existing workspace revision and idempotency rules apply.
- No other CAD operation, conversion route, or new geometry algorithm is implied.

## Acceptance criteria

1. The registry advertises this operation as verified only after the real worker
   integration test passes in the qualified OpenCASCADE environment.
2. A 20 × 10 × 5 mm request produces a valid STEP solid with 1000 mm³ volume and
   bounds `[0,0,0]`–`[20,10,5]` within 1e-6 mm / mm³; STEP reload retains those
   values within the same tolerance.
3. The GLB measures 20 × 10 × 5 mm after conversion to the viewer's metre units.
4. Invalid dimensions and worker failures publish no revision or artifacts; a
   successful idempotent retry returns the original result.
5. MCP capability discovery and generic execution expose the same contract.
