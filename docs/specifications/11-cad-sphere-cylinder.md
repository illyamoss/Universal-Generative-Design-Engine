# 11 — Precision CAD sphere and cylinder

Status: accepted implementation slice v1. Extends the existing OpenCASCADE
primitive worker with two analytic solids and reuses its STEP/preview workflow.

## Contract

- Operations: `geometry.cad_sphere` (radius) and `geometry.cad_cylinder` (radius,
  height), version 1, backend `opencascade`, all lengths in mm.
- Radius is finite and in `(0, 5000]`; cylinder height is finite and in
  `(0, 10000]`.
- OpenCASCADE constructs and validates each B-Rep in its isolated worker; STEP is
  the editable source and the 0.1 mm / 0.5 rad meshed GLB is a derived preview.
- Sphere center is the origin. Cylinder axis is +Z, centered at the origin in X/Y
  with its bottom at Z=0. Measurements and existing revision/idempotency behavior
  follow the precision CAD box contract.
- No new geometry algorithm or generic primitive framework is introduced.

## Acceptance criteria

1. Capability discovery exposes both registered operations with their exact
   backend and input schemas.
2. A radius-10 mm sphere measures `4πr³/3` and bounds `[-10,-10,-10]`–
   `[10,10,10]`; a radius-10 mm, height-20 mm cylinder measures `πr²h` and bounds
   `[-10,-10,0]`–`[10,10,20]`. Native volume and STEP round-trip agree within 1e-6.
3. Downloaded STEP artifacts are non-empty and both GLB previews have 20 mm
   extents on all three axes in viewer metres.
4. Invalid inputs and worker errors leave the accepted revision and artifacts
   unchanged.
5. The required OpenCASCADE CI job runs both operations against the real worker.
