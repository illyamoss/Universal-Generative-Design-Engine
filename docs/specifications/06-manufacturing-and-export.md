# 06 — Manufacturing checks and export contract

Declared manufacturing profiles and delivery formats are specified in [27](27-manufacturing-and-delivery.md); process simulation and full CAM qualification remain separate capabilities.

Status: implementation contract v3; declared-profile checks and engineering exports implemented in [27](27-manufacturing-and-delivery.md). Profiles cover FDM, SLA, SLS, metal powder-bed fusion and sampled CNC cutter access; process simulation and full CAM qualification remain outside this contract. Depends on specs [01](01-design-document.md), [02](02-operation-contracts.md), and [03](03-geometry-backends.md). Consumes analysis evidence from [05](05-assemblies-physics-and-optimization.md) when requested.

## Manufacturing profiles and checks

Each check references an immutable revision and a versioned profile declaring process, material, orientation, units, machine/tool assumptions, tolerances and named rules. A default 45° overhang value may be offered for a specified additive profile; it is never a universal manufacturability test.

Use available backend queries and established tools for dimensions, minimum wall thickness, clearances, tool access, interference and overhang analysis. No custom geometric analysis algorithms. Current minimum-wall and CNC access screens use sampled Trimesh evaluators and require complete sample coverage to pass; see [27](27-manufacturing-and-delivery.md) for their exact methods and limitations. Each finding contains rule/profile version, target region, measurement/units, severity, method, coverage and limitations. Status is `pass`, `fail` or `not_evaluated`; partial/sampled coverage is explicit. Missing profile inputs produce `not_evaluated` or validation error, not `pass`.

## Exports

| Format | Source/role | Required checks |
| --- | --- | --- |
| Technical image/report | Engineering presentation | Record revision, units, camera and evidence settings |
| GLB | Viewer and interoperable preview | Geometry, transforms and technical appearance round trip; report losses and units |
| STL/3MF | Manufacturing mesh | Suitable solid mesh, units, orientation, triangle validity; use established writers |
| STEP | Precision CAD | Valid OpenCASCADE B-Rep and supported assembly metadata; reopen and inspect |
| Hybrid package | Precision interfaces plus organic/field/mesh regions | Include each component, transforms, units, revision manifest and named interfaces |

Export is a derive job against a pinned revision and creates immutable artifacts. A newer revision does not mutate or retarget an in-flight export. The manifest records source revision, included object IDs, format/version, adapters, units/frame conversions, tolerances and warnings. Incomplete packages are failed results, not success with missing pieces.

OpenCASCADE surface sewing is not general voxel/mesh-to-NURBS reconstruction. A single watertight organic STEP solid is supported only if a qualified existing library path handles the source within declared limits. Otherwise return `unsupported_export` and offer the hybrid package when compatible. Never drop regions, call disconnected faces a solid, or substitute a mesh file under a STEP extension.

## Acceptance

- **M1:** profile thresholds are reproducible; fixtures for known pass/fail cases report measurements and correct region IDs.
- **M2:** a sampled check states its coverage and cannot return a global pass for unchecked regions.
- **M3:** GLB, STL/3MF and STEP reopen in independent readers where supported, preserving expected units, transforms and components within declared tolerances.
- **M4:** hybrid package contains every included object and resolves all dependencies/interfaces from its manifest.
- **M5:** unsupported single-solid organic STEP request returns an explicit error; compatible hybrid export remains available.
- **M6:** export cancellation/failure creates no discoverable partial package and leaves source revision unchanged.
