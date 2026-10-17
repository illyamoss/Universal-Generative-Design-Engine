# 04 — Engineering inspection and viewer contract

Status: implementation contract v2. The Three.js viewer displays current geometry with complete-scene loading, runtime response validation and resource cleanup verified by logic and Chromium tests. Revision-pinned PyVista sections/snapshots and viewer isolation, opacity, clipping and camera controls follow [25](25-engineering-inspection.md). Solved-field PyVista snapshots follow [28](28-meshing-and-linear-analysis.md); browser result-field overlays remain unimplemented. Depends on [01](01-design-document.md), [02](02-operation-contracts.md) and [03](03-geometry-backends.md).

## Technical presentation

Three.js/WebGL2 loads derived GLB through GLTFLoader and uses OrbitControls. It displays engineering parts and assemblies, framing, selection, isolation, opacity and clipping. Keep loading/error feedback and engineering legends minimal. PyVista/VTK supplies technical snapshots, sections and analysis-field visualization through established library APIs. Do not implement a renderer or replace numerical inspection with screenshots.

Native CAD, mesh and field artifacts remain authoritative. Preview conversions declare tolerances, units, coordinate conventions and losses. Formal GLB interchange uses meters and Y-up; the internal viewer transport follows its explicitly declared engine convention. Appearance materials do not imply physical properties.

Snapshots record source revision, absolute camera, resolution, conversion tolerances and backend version. Return MCP image content with the same revision metadata. Qualify the actual offscreen rendering backend; missing graphics support fails explicitly. Asynchronous scene loads must never replace a newer selection with stale results.

Engineering overlays identify scalar/vector quantity, units, normalization, load case and source revision. Missing, invalid and stale results must be visually distinct from low values. Field mapping and interpolation use qualified library facilities. Do not advertise overlays until real solver-result fixtures pass.

## Acceptance

- **V1:** display all parts of a mixed engineering scene with correct transforms and explicit unit conversions.
- **V2:** selection, isolation, opacity, clipping and standard camera controls preserve authoritative geometry and revision identity.
- **V3:** section and snapshot artifacts identify their source revision and conversion tolerances; empty sections are explicit.
- **V4:** failed/stale asynchronous loads preserve the current selection and release obsolete rendering resources.
- **V5:** technical screenshots agree with independent bounds, clearance and section measurements within declared tolerances.
- **V6:** qualify future result overlays against known field values and stale-result cases before reporting support.

Blender, character creation and artistic authoring are outside the industrial engineering scope.
