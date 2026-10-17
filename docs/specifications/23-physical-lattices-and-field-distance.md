# 23 — Physical lattices, mesh interchange and distance fields

Extends [22](22-mesh-field-modeling.md) through the existing operation registry. Existing scalar-threshold lattice recipes remain available. Physical controls use a separate typed operation so their units and acceptance criteria cannot be confused with implicit-function thresholds.

## Physical lattice contract

`geometry.field_lattice_calibrated` supports Gyroid, Schwarz P and Schwarz D **sheet** lattices. Specify `size`, `cell_size`, `voxel_size`, `orientation_deg`, `unit: mm`, and exactly one of:

- `wall_thickness`: total wall thickness in millimeters, constructed as `abs(d) - thickness/2`, where `d` is OpenVDB's signed distance to the periodic mid-surface. Thickness must span at least four voxels and be at most one quarter of a cell. The reported resolution uncertainty is two voxel widths; clipping and intersecting offsets are not claims of uniform thickness at their boundaries.
- `relative_density`: requested global solid volume fraction in `[0.1, 0.8]`. NumPy quantiles of the OpenVDB mid-surface distance select the physical wall distance. Trimesh independently measures the final closed mesh volume divided by the requested clip-box volume. The operation fails with `calibration_failed` when the absolute density error exceeds `density_tolerance` (default 0.05, optionally tightened to 0.01). Underresolved walls fail instead of changing resolution silently.

One cell of padding separates the periodic mid-surface from the evaluation-domain caps. The Manifold clip box and native OpenVDB distance construction supply geometry. Samples including padding must fit the one-million-voxel budget. Physical modes currently describe a uniform wall distance/global density; legacy dimensionless gradients remain recipe controls rather than calibrated local density specifications.

Results record requested and achieved density, selected physical thickness, voxel spacing, thickness resolution, sample density, clip volume and backend version. No result is published until its closed-mesh density check passes. Real-library fixtures cover all three families, density error, and independent sections along analytically known mid-surface normals.

## Reinitialization and distance-sensitive operations

`geometry.field_reinitialize` creates a new field object from an existing field at **unchanged** voxel spacing and an explicit narrow-band half-width of 3–32 voxels. Source objects and artifacts remain immutable. Resolution changes use explicit mesh/field conversion, not this sign-preserving operation.

The OpenVDB Python polygon-to-level-set route can discard nested cavities. A small native executable therefore exposes existing OpenVDB `VolumeToMesh`, `meshToVolume(UNSIGNED_DISTANCE_FIELD)` and native sharp CSG tools. OpenVDB computes all distances; the binding copies the source field's sign onto the reconstructed sparse values. This preserves internal voids instead of reclassifying them as solid. It contains no meshing, distance-solving or optimization implementation. Sharp field Booleans now use OpenVDB's native CSG functions, which maintain active topology as well as values.

Reinitialization reports a sampled `|gradient(d)| - 1` RMS residual, coverage and limit. Resolved samples between one and two voxels from the surface exclude clipped band boundaries; fewer than eight samples or RMS over 0.35 reject the result. This is sampled evidence, not a proof at every medial axis. Analytic sphere and hollow-sphere fixtures check dimensional error, distance values, sign, cavity preservation and failure recovery.

`geometry.field_offset` accepts a native/reinitialized distance field and a signed millimeter distance: positive expands, negative contracts. Approximate Boolean/blend fields must first be reinitialized. The requested offset plus two voxels must fit the available band. Output is rebuilt and checked again. Narrow-band operations that lose all geometry fail atomically.

Build the native executable explicitly with the locked worker Python and `worker-envs/openvdb/build.py`. It links the pinned OpenVDB/TBB libraries, uses C++17, and is qualified locally with Apple Clang 17.0.0. Compiler identification and build flags are recorded beside the ignored executable. CI builds, formats and tests the executable; there is no runtime compilation or Python fallback. OpenVDB, TBB and Boost retain their upstream licenses; the new dependencies are their matching development headers and the pinned formatter.

## Managed mesh import and conversions

`geometry.mesh_import` accepts bounded base64 STL, OBJ, PLY or GLB bytes with explicit `source_unit: mm|m` and `source_up_axis: Y|Z`, or a workspace-scoped `source_artifact_id` for replay. GLB requires meters and applies its scene transforms. The declared source up-axis is converted to the engine’s right-handed Z-up frame. Trimesh parses geometry and performs its normal indexed-mesh processing; Manifold validates the resulting closed, oriented solid. Open surfaces, invalid solids, non-finite or out-of-range coordinates, unresolved external buffers and over-budget inputs fail. OBJ material/external loading is disabled. This route imports geometry for solid operations; it does not promise artistic UV/material/rig preservation in the canonical mesh.

The exact upload remains a managed source artifact with a content hash and declared units. An authoritative millimeter OBJ and derived meter GLB are published together. Operation history stores the managed source reference, not the base64 payload. The upload limit is 16 MiB; the existing triangle and coordinate budgets apply.

`geometry.cad_to_mesh` tessellates an authoritative OpenCASCADE STEP object with explicit `linear_deflection` in millimeters and `angular_deflection` in radians. The native CAD worker performs tessellation, then Manifold validates the mesh. The source B-Rep remains unchanged. The recorded native tessellation settings and source STEP ID qualify the conversion. Compose this operation with `geometry.field_from_mesh` for the explicit B-Rep → mesh → field route, retaining every representation. Mesh/field → precision B-Rep reconstruction remains unsupported.

## Completion checks

Required native CI runs the new real-library suite alongside the existing mesh/field suite. It includes all four upload formats, unit conversion, transformed GLB scenes, rejected open meshes, B-Rep → mesh → field, analytic distance/offset fixtures, nested cavities, physical lattice thickness/density, crash cleanup and retry. Missing required worker dependencies or the native executable fail the job.
