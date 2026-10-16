# 08 — Manifold primitive expansion

Status: accepted implementation slice v1. Sphere and cylinder creation through Manifold, analytic measurement checks, capability discovery, MCP execution and viewer previews are verified. Extends the accepted [first vertical slice](07-first-vertical-slice.md) and [geometry contract](03-geometry-backends.md).

## Goal

Allow a client to create a sphere or cylinder through the existing operation registry and workspace/revision flow, then inspect the library-produced measurements and view its GLB preview.

## Scope

- Add `geometry.sphere` with positive radius in millimeters and `geometry.cylinder` with positive radius and height in millimeters. Reject non-finite values and extents above 10,000 mm.
- Construct both with the pinned Manifold Python library at 64 circular segments; expose native bounds, volume, triangle count, backend and version.
- Preserve one object per workspace, immutable revisions, idempotency, expected-revision checks and the existing viewer route.
- Keep `document.set_width` specific to boxes; other primitive dimensions are creation parameters in their own immutable revisions.

## Acceptance

1. Capability discovery lists both operations as verified with unit-bearing schemas.
2. A 10 mm radius sphere and a 10 mm radius × 20 mm high cylinder produce nonempty GLB artifacts whose extents match native bounds after conversion to meters.
3. Native volume matches independent analytic expectations: sphere within 1% of `4πr³/3`, cylinder within 1% of `πr²h`.
4. Invalid dimensions and stale revisions preserve the current main revision and publish no artifact.
5. Existing box create, resize, retry and killed-worker recovery behavior remains passing.

This slice does not add OpenCASCADE, arbitrary topology edits, assemblies, or multi-object documents. Geometry construction and tessellation remain Manifold responsibilities.
