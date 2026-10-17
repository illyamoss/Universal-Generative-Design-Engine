# 04 — Engineering inspection and viewer contract

Status: implementation contract v4. The Three.js viewer displays current geometry with complete-scene loading, runtime response validation and resource cleanup verified by logic and Chromium tests. Revision-pinned PyVista sections/snapshots and viewer isolation, opacity, clipping and camera controls follow [25](25-engineering-inspection.md). Solved-field PyVista snapshots and colored GLB result surfaces are available for qualified linear analyses. The browser can request and display a revision-pinned field overlay; native result mapping uses VTK surface extraction and lookup tables, and GLB writing uses Trimesh. The viewer uses a compact responsive inspection panel, workspace entry and revision/status badge around the full-screen real-time scene. Depends on [01](01-design-document.md), [02](02-operation-contracts.md) and [03](03-geometry-backends.md).

## Technical presentation

Three.js/WebGL2 loads derived GLB through GLTFLoader and uses OrbitControls. It displays engineering parts and assemblies, framing, selection, isolation, opacity and clipping. Keep loading/error feedback and engineering legends minimal. PyVista/VTK supplies technical snapshots, sections and analysis-field visualization through established library APIs. Do not implement a renderer or replace numerical inspection with screenshots.

The browser scene occupies the full viewport while workspace/revision status and controls use restrained overlay panels. The inspection panel remains independently scrollable on narrow or short viewports. The interface uses local system font stacks and does not require an external font or asset service to load.

Native CAD, mesh and field artifacts remain authoritative. Preview conversions declare tolerances, units, coordinate conventions and losses. Formal GLB interchange uses meters and Y-up; the internal viewer transport follows its explicitly declared engine convention. Appearance materials do not imply physical properties.

Snapshots record source revision, absolute camera, resolution, conversion tolerances and backend version. Return MCP image content with the same revision metadata. Qualify the actual offscreen rendering backend; missing graphics support fails explicitly. Asynchronous scene loads must never replace a newer selection with stale results.

Engineering overlays identify scalar/vector quantity, units, selected component, visible field range, analysis execution and source revision. The current overlay replaces the analyzed part's preview with its solver surface, colored by VTK's lookup table; other assembly parts remain visible. Missing, invalid and stale results remain errors and never appear as low values. Field mapping and interpolation use qualified library facilities. Overlay geometry follows the native solver surface and uses its SI meter coordinates to match the preview frame; the legend reports the field's native units.

## Acceptance

- **V1:** display all parts of a mixed engineering scene with correct transforms and explicit unit conversions.
- **V2:** selection, isolation, opacity, clipping and standard camera controls preserve authoritative geometry and revision identity.
- **V3:** section and snapshot artifacts identify their source revision and conversion tolerances; empty sections are explicit.
- **V4:** failed/stale asynchronous loads preserve the current selection and release obsolete rendering resources.
- **V5:** technical screenshots agree with independent bounds, clearance and section measurements within declared tolerances.
- **V6:** result overlays reopen as GLB with known field ranges, nonconstant colors, matching geometry bounds and stale-revision rejection. The browser requests overlays for the selected part, shows the quantity/component/unit/range, replaces only that part's preview, and clears the overlay without changing the design.
- **V7:** the full-scene viewer remains visible behind compact status and control panels at desktop and mobile viewport sizes; inspection controls remain reachable without obscuring the scene with a bottom-spanning toolbar.

The current field scale uses VTK's built-in lookup table and reports its numeric range. A richer interactive legend, vector glyphs, multi-object fields and refinement/convergence visualization remain future work. The overlay is derived evidence, not geometry and not a design revision.

Blender, character creation and artistic authoring are outside the industrial engineering scope.
