# 03 — Geometry and CAD backend contract

Status: implementation contract v1; includes verified Manifold mesh booleans, OpenVDB sphere fields, field booleans and smooth blends, mesh↔field conversion, and clipped Gyroid/Schwarz P/D lattices. The qualified subsets are defined in [12](12-cad-profile-extrusion.md), [13](13-multiple-objects-and-placement.md), [14](14-cad-booleans.md), [15](15-cad-rotation.md), [19](19-cad-profile-revolution.md), [20](20-cad-profile-lofts.md), [21](21-advanced-cad.md), and [22](22-mesh-field-modeling.md). Advanced solid-feature families (sweeps, dress-up, shells/offsets, arrays, mirrors, plane split/trim, closed-solid sewing and cone/torus primitives) are implemented with the explicit variants and geometric selection rules in 21. Depends on [design document](01-design-document.md) and [operation contracts](02-operation-contracts.md). Covers primitives, profiles, curves, fields, mesh solids, precision CAD, conversions, and native geometry validation.

## Responsibilities and boundary

Adapters translate registered operation inputs to native library calls and return typed metadata plus managed artifact references. Native objects never cross adapter or worker boundaries. Algorithms stay in OpenVDB, Manifold, and OpenCASCADE. This spec does not define a new geometry representation or surface/mesh algorithm.

| Input/use | Owner | Required result |
| --- | --- | --- |
| Exact analytic solids and CAD features | OpenCASCADE via pythonocc-core | Native B-Rep, validity report, named semantic features |
| Curves/profiles, extrusion/revolution, sweep/loft, fillet/chamfer, shell, offset, sewing | OpenCASCADE | Native B-Rep and diagnostics, or typed failure |
| Sparse implicit solids, level-set booleans and field blends | OpenVDB | Native grid, grid transform/background/narrow-band metadata |
| Closed triangle mesh solids and mesh booleans | Manifold | Native mesh plus manifold/closure checks for requested use |
| Artistic mesh/surface editing | Blender; see spec 04 | Blender asset reference, with explicit import/export conversions |

## Mesh and field operation scope

The registered operations, mesh resolution semantics, field sign convention, clipping and resource ceilings are specified in [22](22-mesh-field-modeling.md). Manifold mesh objects retain a millimeter OBJ source artifact; their meter-based GLB is a preview. OpenVDB level sets retain the VDB grid as source and use a derived GLB preview. Mesh and field conversions create a new representation and preserve the source object. Mesh booleans accept only closed Manifold-compatible meshes. Field booleans require equal voxel sizes and world-space grid origins. [Spec 23](23-physical-lattices-and-field-distance.md) adds physical sheet-lattice thickness/density, managed solid-mesh import, explicit CAD tessellation and sign-preserving field reinitialization. CSG and smooth-blend results remain approximate until explicitly reinitialized for distance-sensitive operations.

Managed STEP solid/assembly import and component extraction use OpenCASCADE XDE with declared-unit normalization, hierarchy/placement provenance and original source preservation; see [24](24-managed-step-import.md). Imported assemblies remain one multi-solid CAD object until components are explicitly selected from the original managed source.

## Common operation behavior

All geometry operations declare input representation, output representation, units/frame, tolerance or grid resolution, operation parameters, postconditions, and applicable extent/memory/time budgets. Preserve source geometry and operation history. Return stable object/feature IDs; never use raw native indices as durable identifiers. Reject unsupported representations or invalid parameters before native work where possible. Validate native output before publishing. Native errors become bounded diagnostics with operation, field, and corrective context; do not leak tracebacks as routine tool output.

Primitives include box, sphere, cylinder, cone, torus, and gyroid lattice block. Construction includes points, lines, arcs, spline curves, reference planes/axes, closed wires/profiles, and supported surfaces. Operations include transforms, mirror, split/trim, arrays, sweep, loft, union/difference/intersection, smooth blend, shell, fillet/chamfer, fastener pocket, and lattice. The registry adds these as each backend qualifies; it does not expose arbitrary kernel calls.

## Representation and conversions

B-Rep, field, and mesh solids retain their own authoritative artifacts. A route that needs another representation requests conversion explicitly and records source revision, library/version, error/tolerance, resolution, and checks. No operation silently voxelizes precision features or converts open artistic surfaces into solids.

- OpenVDB grid transform, voxel size, sign convention, background and narrow-band width travel together. Boolean min/max preserves sign/zero-surface intent but may need the library's reinitialization before distance-based downstream operations.
- OpenVDB surface extraction is the library's meshing operation; the resulting mesh receives independent checks. Manifold guarantees apply to its supported valid inputs/operations, not arbitrary input data.
- Smooth minimum uses the specified formula where a qualified existing evaluator supports it. `k` is positive inverse length; document field extent and surface displacement. It is not an exact CAD fillet.
- Manifold is the mesh Boolean/solid path; inputs need explicit tolerance, units, component policy, and validity checks.
- Mesh/field to precise B-Rep is unsupported unless a selected existing reconstruction library passes accuracy and topology qualification. STEP export then uses the hybrid package in spec 06.

Selections use stable semantic names or geometric predicates with declared expected cardinality. Rebuild resolves them again; zero or multiple matches return `selection_not_found` or `selection_ambiguous`. Fillet, shell and sewing postconditions use native validity and closure queries. They do not retry with an undisclosed smaller radius or changed tolerance.

## Acceptance

- **G1:** primitive dimensions/volume/bounds match analytic expectations within declared representation-specific tolerance.
- **G2:** boolean truth-table fixtures cover disjoint, overlapping, touching, contained and disconnected inputs; outputs satisfy the requested representation validity.
- **G3:** grid-to-mesh conversion reports the chosen resolution and measured error; memory/extent limits reject excessive work without publishing artifacts.
- **G4:** B-Rep sweep, loft, fillet, shell and STEP round-trip fixtures preserve named interfaces and meet declared dimensional checks; impossible features produce typed errors.
- **G5:** conversion never replaces source authority; unsupported organic-to-B-Rep conversion reports unsupported rather than a guessed result.
- **G6:** a real integration test executes each advertised operation against its pinned library. A mock-only adapter is not a verified capability.

## Qualification before implementation

Probe the exact OpenVDB Python APIs and add only thin bindings to its existing native functions when needed. Confirm pythonocc-core and Manifold Python packaging/build compatibility in the worker image. Qualify blending, lattice recipes, and cross-representation conversion error before advertising those operation variants.
