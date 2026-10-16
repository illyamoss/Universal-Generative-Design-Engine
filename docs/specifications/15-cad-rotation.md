# CAD rotation

Status: accepted and verified on the qualified macOS ARM64 OpenCASCADE worker.

`geometry.cad_rotate` v1 rotates one existing OpenCASCADE object using the native rigid transform. Arguments: `object_id`, optional `backend: "opencascade"`, dimensionless `axis: [x,y,z]`, `pivot: {value: [x,y,z], unit: "mm"}`, and `angle: {value: number, unit: "deg"}`. Axis and pivot are in the current world frame; positive angles follow the right-hand rule. Axis components are finite in [-1,1] with at least one component of magnitude >= 1e-6; OpenCASCADE normalizes the axis. Angles are finite in [-360,360], including zero. Pivot coordinates and resulting world bounds must remain within [-10000,10000] mm.

Apply rotation to the source revision's managed STEP, preserving object identity, label, primitive, siblings, source artifacts and immutable history. Record axis, pivot and angle explicitly. Placement is baked into STEP and GLB, like translation; successive operations act in order on the current geometry. Rotation itself adds no editable feature graph or separate viewer transform. Parameter-driven replay is subsequently defined in [16](16-parametric-rebuilds.md).

Missing targets return `not_found`; non-CAD targets return `unsupported_operation`; invalid inputs or out-of-budget geometry return `invalid_input`. Worker failures return `backend_failure`. Failures publish no revision or artifacts and permit correction/retry under existing idempotency rules. Native validity, positive volume, solid count and STEP round-trip checks remain mandatory.

Acceptance: real native box rotations about origin and offset pivots, negative angles and non-unit/non-cardinal axes have independently known bounds and invariant volume; GLB is watertight and uses meters. Ordered rotation/translation preserves siblings and source bytes, survives reopen/replay, and a failed child process permits retry. Invalid axes, units, targets and excessive world bounds leave the source revision unchanged. Registry discovery exposes the typed contract through MCP's existing generic operation path.
