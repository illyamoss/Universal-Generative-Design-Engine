# 27 — Manufacturing checks and engineering delivery

Implementation contract v1. Derive immutable results against a pinned revision through
the existing registry; never change source geometry or a revision pointer.

## Manufacturing checks

`manufacturing.check` selects explicit objects and a named/versioned FDM profile with
material, build envelope, build-frame pose, contact tolerance and permitted overhang
angle. Established Trimesh geometry queries provide closure/winding, triangle areas,
normals and bounds. Policy comparisons implement the supplied profile, not a geometry
kernel. Report per-object rule findings, affected triangle indices, area and full-mesh
coverage at the recorded conversion resolution.

Build coordinates have a Z=0 bed and positive XYZ envelope. The build pose transforms
design coordinates to this process frame without changing the design. Downward-facing
surface inclination is compared with the permitted angle from vertical; bed-contact
triangles within tolerance are excluded from unsupported overhang area. This is a
geometric rule with no supports assumed, not a support-generation or process simulation.

Minimum-wall and CNC tool-access requests without a qualified evaluator return
`not_evaluated` with a reason. Unknown coverage never produces a global pass. The
overall status is fail if any evaluated rule fails, not_evaluated if required evidence
is missing, otherwise pass for this profile's evaluated rules only. Broader manufacturing
processes remain separate qualifications.

## Export and dependencies

`artifact.export` supports STL, 3MF, GLB, precision STEP and a hybrid engineering ZIP.
Use established library writers. STL/3MF require closed, consistently oriented solids;
STL coordinates are mm and its lack of embedded units is explicit in the manifest.
3MF declares millimeters. Interchange GLB converts mm/Z-up to meters/Y-up. STEP accepts
only authoritative CAD geometry; it does not reconstruct mesh/field surfaces as B-Rep.
XDE writes separate named components and reloading validates count/volume/bounds.

Triangle conversions use the same authoritative geometry preparation as inspection:
explicit CAD deflections, native mesh triangles or OpenVDB extraction with resolution
recorded. OpenVDB-extracted surfaces receive library-backed Trimesh normal normalization
on derived triangles, with affected object IDs recorded; source fields remain unchanged.
Derived viewport GLB never supplies engineering geometry.

Every export returns the requested artifact, a JSON manifest and a ZIP delivery package.
The hybrid artifact is that package itself. Include all selected geometry, source IDs,
checksums, format units/frame, resolution, warnings, the revision document and managed
source/dependency files referenced by the complete pinned revision, including
import/rebuild/assembly history. Unselected revision context is included explicitly to
avoid omitting consumed tools or rebuild inputs; this package is not an automatic
workspace restore. Distinguish
requested outputs from historical dependency/context assets. Never silently omit a
selected object or label a disconnected set as a joined single solid.

Bound selection to 64 objects, meshed scenes to two million triangles and packaged
payloads to 256 MiB. Failures/retries share the existing immutable-evidence transaction
rules. Original source revisions and main/alternative pointers remain unchanged.

MCP aliases `engine_validate_manufacturing` and `engine_export_geometry` delegate to
these registry operations; HTTP uses the same application handlers. Artistic authoring
and asset packaging are outside the industrial engineering scope.

## Acceptance

Real-library fixtures cover known supported/unsupported FDM overhangs, envelope failures,
unknown wall-thickness status and correct build-frame handling. Reopen mesh exports and
inspect units/transforms/volume; native STEP exports preserve multiple named components.
Verify ZIP/manifest checksums, dependency presence, exact revision identity, workspace
isolation, unsupported mesh/field STEP rejection, idempotent replay and failure cleanup.

The engineering lock adds BSD-licensed lxml and NetworkX solely for the established
Trimesh 3MF XML/scene writer. Native STEP continues to run in the isolated OpenCASCADE
environment.
