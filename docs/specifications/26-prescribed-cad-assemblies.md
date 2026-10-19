# 26 — Prescribed CAD assemblies

Implementation contract v2. Adds explicit part frames, tree joints, optional loop-closing
joints and revision-pinned motion evidence through the existing registry. OpenCASCADE owns
geometry and exact B-Rep queries; Project Chrono owns rigid-body constraints and dynamics.
The application adds no geometry, kinematics or physics solver.

The corrected motor direction, finite/full-circle limit conventions, solver selection and
native bounds pruning are authoritative in [38](38-engineering-workflow-reliability.md).

`assembly.define` selects 2–16 distinct existing CAD objects, one root, named attachment
frames per part and a connected directed tree of fixed, revolute, slider or ball joints.
Each child has exactly one tree parent. Optional `closure_joints` add native constraints
between already placed parts, including links back to the root. Closure frames must meet
within 1e-4 mm; revolute/slider axes must align within 1e-6 rad. Missing frames, duplicate
IDs, disconnected tree parts, incompatible representations, invalid limits or unclosed
initial poses fail before geometry publication. Loop edges do not replace the rooted
placement tree: it supplies a deterministic initial pose for the native dynamics solver.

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

`inspection.assembly_motion` derives immutable JSON evidence from the selected revision.
It requires a positive density for each part (uniform per part), computes mass, center of
mass and inertia through OpenCASCADE, converts geometry frames from millimeters to SI, then
delegates constraints and time integration to PyChrono/Project Chrono 10.0.0. It supports
gravity, constant revolute (`rad/s`) and slider (`m/s`) speed drives, and native fixed,
revolute, slider and spherical constraints with declared joint limits. The root is fixed.
Duration, solver time step and output/collision sample interval are explicit; duration is
at most 10 s, the solver step at most 0.01 s, each run at most 20,000 solver steps and
256 reported samples. The intervals must be exact integer multiples of the time step. The
result includes sampled part transforms,
per-joint and maximum constraint residuals, configured tolerances, solver/backend versions,
and source revision/artifact identities. Density is expressed in kg/m³ and limited to a
physical input range of greater than 0 through 1,000,000 kg/m³.

At every reported motion sample, OpenCASCADE checks every part pair (up to 120 pairs) with
exact B-Rep minimum-distance and Boolean-intersection queries. An optional
`minimum_clearance_mm` defaults to zero: touching is allowed and positive-volume
interference fails. Results include the first sampled interference time, maximum
intersection volume, minimum clearance, checked times, and the number of pair/sample
queries. Collision does not feed forces back into Chrono: this is a kinematic/dynamic
clearance assessment, not contact dynamics. Checks are exact at the reported times only;
collisions between samples and mathematical continuous-collision freedom are not claimed.
Inspections create a revision-pinned trajectory JSON artifact without changing the design
revision. Stale assembly definitions reject the inspection. `assembly.configure` continues
to set absolute tree-joint positions; for a closed loop, the resulting pose is accepted only
when all closure frames still meet.

Acceptance: analytic fixtures verify all four joint types, nested parent transformations,
root movement, attachment offsets, unit/limit rejection, independent reconfiguration
without accumulated transforms, stale-part rejection, atomic failure and original source
preservation. A native four-bar fixture verifies loop closure, moving Chrono trajectories,
constraint residual acceptance, intentional interference detection at every declared
sample, revision provenance and artifact media type. All advertised transforms and motion
run through locked real OpenCASCADE and Project Chrono environments. The qualified scope
does not include collision response, torque-controlled drives, flexible-body dynamics,
mesh/field part placement, collision detection between samples or continuous-collision
guarantees.
