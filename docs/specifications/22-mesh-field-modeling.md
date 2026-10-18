# 22 — Mesh and field modeling

Status: implementation contract v1. Manifold mesh Boolean operations and OpenVDB field creation, combination, conversion and lattice recipes are registered as version 1 operations. Native integrations run in their owning processes and only managed artifacts and measurements cross those boundaries.

## Operations

| Operation | Backend | Contract |
| --- | --- | --- |
| `geometry.mesh_boolean` | Manifold 3.5.4 | Union, difference or intersection of closed Manifold mesh objects. Replaces target and removes tool from the active scene; history and immutable source artifacts remain. |
| `geometry.field_sphere` | OpenVDB 13.1.0 | Create a negative-inside sphere level set from radius, center, voxel size and narrow-band half-width, all in millimeters. |
| `geometry.field_from_mesh` | OpenVDB 13.1.0 | Convert an authoritative, watertight Manifold mesh OBJ into a level set at explicit voxel size and half-width. |
| `geometry.field_boolean` | OpenVDB 13.1.0 | Union (`min`), intersection (`max`), difference (`max(a, -b)`) or exponential smooth union. Fields need the same voxel size and world origin. |
| `geometry.field_to_mesh` | OpenVDB + Manifold | Extract an isosurface with OpenVDB, then validate and publish it as a closed Manifold mesh. Adaptivity is explicit in `[0, 1]`. |
| `geometry.mesh_to_cad` | Manifold + OpenVDB + OpenCASCADE | Validate a closed mesh or extract a level set, sew its triangles into a faceted STEP solid, and gate publication on volume and bounds errors. |
| `geometry.field_lattice` | OpenVDB + Manifold | Build clipped Gyroid, Schwarz P or Schwarz D periodic fields with explicit cell size, sample spacing, orientation, scalar surface threshold and optional world-axis density gradient. The Manifold box defines the clip volume. |

The smooth union requires each input's narrow-band background to be at least `3/k` mm, preventing a truncated distance field from creating a false blend at its band edge. It uses the stable exponential soft minimum
`min(a,b) - log(exp(-k(a-min(a,b))) + exp(-k(b-min(a,b)))) / k`, where `k` is positive and measured in inverse millimeters. This is an implicit blend, not a constant-radius fillet. Sharp CSG and smooth unions can alter narrow-band background values and do not guarantee exact signed-distance values. Consumers must rely on zero-surface extraction or use the qualified `geometry.field_reinitialize` operation before distance-sensitive work.

Lattice `surface_threshold` is a normalized implicit-function threshold, not a calibrated wall-thickness measurement. Cell size and voxel spacing have direct physical units; threshold controls the surface family and apparent strut thickness. Calibrated physical controls are provided separately by [spec 23](23-physical-lattices-and-field-distance.md). The optional three-component `density_gradient` changes that threshold linearly along world X/Y/Z and creates graded apparent thickness. It is a dimensionless recipe control, not a calibrated physical wall-thickness output. `geometry.field_lattice_calibrated` separately supports locally calibrated relative-density gradients. Lattice surfaces are clipped to the requested positive-axis box dimensions. Euler rotation is applied to the periodic field coordinates.

## Artifact and resource rules

- Manifold OBJ files and OpenVDB VDB grids are authoritative. GLB previews are derived and use meters; mesh/field source artifacts use millimeters.
- Conversions create new objects, record source artifact IDs, backend version and voxel size, and preserve the input object. No mesh/field result replaces a B-Rep.
- Field meshes require closed, finite inputs; the Manifold constructor validates orientation and manifoldness. Empty or invalid results fail without advancing the revision.
- Mesh imports are capped at two million triangles. Voxel evaluation and active grids are capped at one million voxels. Field extraction is capped at two million triangles. Sphere and lattice inputs are rejected before native allocation when their estimated sample count exceeds the voxel budget.
- Field Boolean operands must share a voxel spacing and the engine-managed world origin. No implicit resampling changes the requested result.
- The worker uses the official OpenVDB Python bindings for level-set creation, VDB I/O and polygon extraction, plus the thin native CSG/distance binding in spec 23; Manifold supplies mesh Booleans, primitive clip geometry and output validation. Project code contains only operation routing, unit conversion and declarative implicit-field recipes.

## Acceptance

- A1: Manifold union/difference/intersection fixtures match analytic volume and bounds and retain closed mesh output.
- A2: a real OpenVDB sphere round-trip retains negative-inside sign semantics, voxel metadata and a bounded VDB artifact.
- A3: mesh-to-field-to-mesh preserves analytic dimensions within voxel-resolution tolerance and produces a manifold mesh.
- A4: sharp and smooth field combinations produce nonempty fields with expected bounds; mismatched resolutions and excessive grids fail without a revision commit.
- A5: Gyroid, Schwarz P and Schwarz D fixtures remain within the clip box and convert to closed Manifold meshes.
- A6: required CI installs the platform-locked OpenVDB environment and runs these tests against the real library.
