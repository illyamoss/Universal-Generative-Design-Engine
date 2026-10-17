# 04 — Engineering inspection and viewer contract

Status: implementation contract v6. The Three.js viewer displays current geometry with complete-scene loading, runtime response validation and resource cleanup. Revision-pinned PyVista sections/snapshots and engineering inspection operations follow [25](25-engineering-inspection.md). Solved-field PyVista snapshots and colored GLB result surfaces remain available through the API. The browser is now a view-only, full-screen preview with one theme button and no inspection controls. It loads a workspace from the URL fragment and keeps a small revision/status label. Depends on [01](01-design-document.md), [02](02-operation-contracts.md) and [03](03-geometry-backends.md).

## Technical presentation

Three.js/WebGL2 loads derived GLB through GLTFLoader and uses OrbitControls. The preview displays complete engineering parts and assemblies, frames their bounds, and supports pointer orbit, pan and zoom. PyVista/VTK supplies technical snapshots, sections and analysis-field visualization through established library APIs. Do not implement a renderer or replace numerical inspection with screenshots.

The browser scene occupies the full viewport. A quiet gray background, Z-up camera-following repeating grid well below the design, blurred variance shadows, environment reflections and softbox lighting provide depth and spatial awareness. These are rasterized WebGL lighting and shadow techniques, not physically traced rays. Light is the default theme; a small accessible toggle persists light/dark preference locally. Middle-mouse orbit, Shift+middle-mouse pan, cursor-centered wheel zoom and F-to-frame supplement left-drag orbit and right-drag pan. The grid stays anchored in world space while its extent follows the camera; atmospheric fading conceals its edge. A compact workspace dropdown lists, creates, selects and renames workspaces; the active workspace name and revision status remain unobtrusive. Workspace ID comes from `#<workspace-id>`; changing the fragment loads the new revision. The interface uses local system font stacks and no external assets.

The viewer checks the active workspace revision at a short interval and atomically replaces the displayed scene when the main revision changes. It retains the prior complete scene while the new revision loads, ignores stale responses, and releases obsolete GPU resources. A revision refresh in the same workspace preserves the camera position and orbit target exactly; only loading a workspace for the first time or switching workspaces frames the design automatically. Clipping planes may be adjusted to keep the refreshed scene visible without changing the camera pose. Viewer default finishes replace generated neutral GLB materials; explicitly authored imported GLB materials remain intact. A viewer finish is presentation only and does not assert physical material properties.

Native CAD, mesh and field artifacts remain authoritative. Preview conversions declare tolerances, units, coordinate conventions and losses. Formal GLB interchange uses meters and Y-up; the internal viewer transport follows its explicitly declared engine convention. Appearance materials do not imply physical properties.

Snapshots record source revision, absolute camera, resolution, conversion tolerances and backend version. Return MCP image content with the same revision metadata. Qualify the actual offscreen rendering backend; missing graphics support fails explicitly. Asynchronous scene loads must never replace a newer selection with stale results.

Engineering result artifacts identify scalar/vector quantity, units, selected component, visible field range, analysis execution and source revision. Native result mapping uses qualified VTK facilities and GLB writing uses Trimesh. Missing, invalid and stale results remain errors and never appear as low values. The view-only browser does not request or display result overlays; technical results remain available through inspection artifacts.

## Acceptance

- **V1:** display all parts of a mixed engineering scene with correct transforms and explicit unit conversions.
- **V2:** pointer orbit, pan and zoom preserve authoritative geometry and revision identity; camera framing fits complete scenes at desktop and narrow viewport sizes.
- **V3:** section and snapshot artifacts identify their source revision and conversion tolerances; empty sections are explicit.
- **V4:** failed/stale asynchronous loads preserve the current displayed scene and release obsolete rendering resources.
- **V5:** technical screenshots agree with independent bounds, clearance and section measurements within declared tolerances.
- **V6:** result artifacts reopen as GLB with known field ranges, nonconstant colors, matching geometry bounds and stale-revision rejection. Technical inspection exposes quantity/component/unit/range without changing the design.
- **V7:** the full-scene viewer fills desktop and mobile viewports with only a small theme toggle and no forms or control panels. Gray environment, ground grid and soft shadows preserve legibility; load and error status never obscure the model.
- **V8:** workspace names persist across reloads and can be changed in the viewer; users can create and switch workspaces. A changed main revision appears without page reload while stale asynchronous loads cannot replace a newer scene, and same-workspace refreshes preserve the camera position and orbit target.

The current field scale uses VTK's built-in lookup table and reports its numeric range. The result artifact is derived evidence, not geometry and not a design revision.

Blender, character creation and artistic authoring are outside the industrial engineering scope.
