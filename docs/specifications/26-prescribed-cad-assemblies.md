# 26 — Prescribed CAD assemblies

Implementation contract v1. Adds explicit part frames, tree joints and absolute prescribed
configurations through the existing registry. Uses OpenCASCADE transformations only;
there is no new kinematic, constraint or dynamics solver.

`assembly.define` selects 2–16 distinct existing CAD objects, one root, named attachment
frames per part and a connected directed tree of fixed, revolute, slider or ball joints.
Each child has exactly one parent. Missing frames, duplicate IDs, loops, disconnected
parts, incompatible representations and invalid limits fail before native work.

Frames have a millimeter origin and axis-angle orientation in degrees, expressed in the
coordinate system of the selected source STEP artifact. Joint motion is relative to the
parent attachment frame: revolute rotates about local Z; slider translates along local Z;
ball uses ordered local X, Y, Z rotations (`Rx * Ry * Rz` acting on column vectors). Ball coordinates are bounded Euler coordinates,
not a singularity-free orientation parameterization. Fixed joints have zero motion.
Scalar/vector positions and lower/upper bounds declare mm, deg or dimensionless units
appropriate to their type. All prescribed positions must satisfy their declared limits.

OpenCASCADE composes world parent pose, parent attachment frame, prescribed motion and
inverse child attachment frame. The worker returns matrices; the existing native CAD
writer applies each matrix to its immutable reference STEP, validates/reloads results,
and produces standard preview artifacts. Parts remain separate objects with stable IDs.
The root has an explicit absolute pose. Configurations always start from reference
artifacts, never repeatedly transform previous output and accumulate drift.

`assembly.configure` updates joint positions and/or the root pose against that definition.
Definitions, reference artifact IDs, current part artifact IDs, joint positions and world
transforms remain in the revision's assembly metadata. Defining/configuring publishes
all affected parts and metadata in one revision, with the existing idempotency, pointer
and batch guarantees. Other scene objects remain untouched. Re-defining explicitly
replaces the assembly definition using the current selected geometry. CAD edits that
invalidate a configured part cause `dependency_error` on subsequent configuration;
re-define frames against the edited geometry rather than applying stale attachments.

Current qualification is for CAD parts and open kinematic trees. Closed-loop solving,
coupled dynamics, mesh/field part placement and continuous collision guarantees remain
unsupported. `inspection.assembly_interference` checks every part pair (up to 120 pairs) at the
pinned configuration with native CAD distance/intersection queries. An optional
`minimum_clearance` in mm defaults to zero: touching is allowed, positive-volume
interference is a failure. The result reports each pair and the overall pass/fail,
source artifacts and explicit discrete-configuration coverage; no evidence artifact
or design revision is needed. Stale assembly definitions reject this query.
Separate configurations can also be inspected with exact CAD clearance against
the resulting immutable revisions. Snapshots and the viewer show actual placed parts.

Acceptance: analytic fixtures verify all four joint types, nested parent transformations,
root movement, attachment offsets, unit/limit rejection, independent reconfiguration
without accumulated transforms, stale-part rejection, atomic failure and original source
preservation. Exact interference inspection verifies an intentionally overlapping pose.
All advertised transforms run through the locked real OpenCASCADE environment.
