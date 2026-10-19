# 27 — Manufacturing checks and engineering delivery

Implementation contract v2. Derive immutable results against a pinned revision through
the existing registry; never change source geometry or a revision pointer.

Derived CAD degenerate-triangle cleanup, end/flank cutter placements, sample budgets and
localized wall findings are refined by [38](38-engineering-workflow-reliability.md).

## Manufacturing checks

`manufacturing.check` selects explicit objects and a named/versioned profile with
material, process, machine envelope, build-frame pose and contact tolerance. Supported
process labels are FDM, SLA, SLS, metal powder-bed fusion and CNC milling. FDM retains a
45-degree default overhang threshold; other additive profiles must provide their own
threshold. The threshold is a geometric screen, not a process/material database or
support, distortion or process simulation. Trimesh supplies closure/winding, triangle
areas, normals, bounds, thickness and ray/containment queries. Results report each
object's status, measurement, coverage, affected regions, method and limitations.

Build coordinates have a Z=0 bed and positive XYZ envelope. The build pose transforms
design coordinates to this process frame without changing the design. Downward-facing
surface inclination is compared with the profile's permitted angle from vertical;
bed-contact triangles within tolerance are excluded from unsupported overhang area.
This is a geometric rule with no supports assumed, not a support-generation or process
simulation.

When a profile sets `minimum_wall`, the evaluator uses Trimesh's inward normal-ray
thickness at triangle centroids. It reports the minimum sampled thickness in mm and the
face sample coverage. A sampled undersize is a failure; a passing result requires every
triangle centroid to be checked. This remains a tessellated, discrete screen, not a
continuous analytic minimum or a guarantee below source-mesh resolution. Open meshes,
invalid ray results and incomplete coverage without a detected failure return
`not_evaluated`.

CNC profiles require cutter diameter, cutter access length and one or more normalized
discrete tool-axis directions. For each sampled face centroid whose outward normal
admits an approach, the screen tests centerline and two circumferential cutter radii
against the solid over the declared axial length using Trimesh point containment and ray
queries. Every face centroid must have at least one clear declared direction for a pass;
a detected inaccessible sample fails. Sampling is bounded to 250,000 cutter queries per
scene. This is cutter-size-aware access evidence, not CAM: it does not generate toolpaths
or model holders, fixtures, machine kinematics, cutting forces, stock removal or
continuous cutter collision. A profile's material name is descriptive; it is not
validated against a material database.

The overall status is fail if any evaluated rule fails, `not_evaluated` if required
evidence is missing or a passing finding has partial coverage, otherwise pass for the
declared profile rules and reported sampling only. A pass is not a blanket process
certification.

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

Real-library fixtures cover known supported/unsupported additive overhangs, envelope
failures, analytically known wall thickness and incomplete sampling, cutter-diameter-aware
CNC access on a pocket, unsupported inputs, profile validation and correct build-frame
handling. Reopen mesh exports and
inspect units/transforms/volume; native STEP exports preserve multiple named components.
Verify ZIP/manifest checksums, dependency presence, exact revision identity, workspace
isolation, unsupported mesh/field STEP rejection, idempotent replay and failure cleanup.

The engineering lock adds BSD-licensed lxml and NetworkX solely for the established
Trimesh 3MF XML/scene writer. Rtree 1.4.1 (MIT) supplies the spatial index used by
Trimesh's ray queries and thickness evaluator. Native STEP continues to run in the
isolated OpenCASCADE environment.
