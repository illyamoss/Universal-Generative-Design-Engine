# Advanced CAD

Analytic circular sweep sections additionally follow [38](38-engineering-workflow-reliability.md).

Status: accepted implementation slice v1; qualified by 80 real-native acceptance tests, the full 296-test backend suite, and native browser acceptance.

Complete the solid-feature portion of spec 03 through registered OpenCASCADE operations. Existing lofts, extrusions, revolutions, placement and Booleans remain unchanged. All new geometry is native B-Rep with managed STEP, GLB, units, immutable revisions, batches, parameter replay and bounded worker execution. No custom geometric algorithms or silent parameter/tolerance adjustments.

## Public operations

All names below use the `geometry.cad_` prefix and version 1; backend defaults to `opencascade`. Lengths are millimeters, angles are explicitly degrees. Inputs are finite and bounded by their published schemas. Creation yields one object; modifications replace the selected object and retain historical assets.

- `cone`: bottom/top radii and height; at least one radius positive, radii distinct. World +Z, bottom at Z=0.
- `torus`: major/minor radius with major > minor, centered at origin about +Z.
- `sweep`: closed XY polygon coordinates, open 3D path, `curve: polyline|spline|arc`, first-section X direction, `trihedron: corrected_frenet|frenet`, and `transition: right|round`. Native interpolation supplies spline paths; an arc uses exactly three points and the native circle constructor. The first section is placed at the path start perpendicular to its native tangent; supplied X must be perpendicular to it. Native pipe-shell construction and capping must yield one valid solid. No scaling law or arbitrary executable curve expression.
- `fillet`: object, edge selections, positive constant radius. Native tangent-contour propagation applies.
- `chamfer`: object, edge selections, positive symmetric distance. Native tangent-contour propagation applies.
- `shell`: object, face selections to remove and signed nonzero thickness; negative offsets inward. Native intersection joins, no automatic repairs or smaller thickness retries.
- `offset`: object, signed nonzero distance and explicit `join: intersection|arc`. A valid closed solid is required.
- `linear_array`: object, step vector and count (2–32), including the original as copy zero.
- `circular_array`: object, axis, pivot, count (2–32), and step angle; copy i turns by i*step. No duplicate end copy is added automatically. Arrays form one compound object of separate solids; touching/overlapping copies fail native distance checks. Total solid count is bounded to 128.
- `mirror`: object and plane (origin/normal); replaces it with its reflected copy.
- `split`: object and infinite plane; keeps all resulting solids in one compound. Must actually increase solid count. Coincident interfaces are intentional; the preview is a collection of closed solids, not a fused manufacturing solid.
- `trim`: object and infinite plane plus `side: positive|negative`; native half-space intersection retains that side. Empty results fail atomically.
- `sew`: reconstruct one existing solid from its managed faces using native sewing and solid construction; require a closed valid positive-volume result with unchanged volume/bounds. Open imported surface sets and surface construction belong to subsequent construction/import contracts.

CAD measurements expose edge/face counts and up to 128 entries of native centers, bounds and lengths/areas per kind, with an explicit truncation flag. They provide geometric query inputs without unstable topology indices. Multi-solid previews preserve each solid as a separate mesh, including coincident split interfaces.

Selectors use native edge/face centers of mass, optional center-with-tolerance filters, and a required expected match count. No raw topology indices cross the boundary. Multiple selectors must not overlap. Match count zero returns `selection_not_found`; any nonzero count differing from expectation or overlapping selectors returns `selection_ambiguous`. Centers are geometric queries, not persistent topological identity. Changes that move a queried feature require a matching parameterized query; a rebuild must fail rather than select an arbitrary substitute. Named persistent topology and arbitrary surface/curve construction are separate scope.

Counts and expected selection counts are dimensionless parameter positions even inside millimeter arguments. Axes/directions are dimensionless. New result bounds must remain within [-10000,10000] mm. Source STEP must contain valid solids only. Native build failure is `invalid_input`; subprocess failure is `backend_failure`; zero-volume output is `empty_result`. These operations do not claim general self-intersection repair; native validity and positive-volume checks are mandatory. Sweep, fillet/chamfer, shell and offset outputs additionally pass native BOP argument self-interference analysis.

## Acceptance

Real-library fixtures cover every operation and mode, analytic dimensions/volumes, tight bounds, STEP reload, GLB units/closure where meaningful, downstream composition, selection ambiguity/missing matches, parameter rebuild, native failure, corrected retry and atomic batch rollback. Cones/tori use analytic volumes; single-edge dress-up uses independent removed-volume formulas; shell/offset boxes use independent inner/outer dimensions; arrays preserve copy count and sum volumes; split/trim conserve or partition volume; sewing preserves measurements. Sweep fixtures include straight and bent polyline and interpolated paths. Exercise discovery/execution through MCP. Required native CI includes this suite. Full backend regression qualifies shared boundary changes.

This closes the listed advanced solid-feature families, with explicit qualified variants rather than a claim that every native kernel option or arbitrary CAD model will succeed. Fields/lattices, asset import, assemblies and downstream engineering remain their existing separate work areas. Fastener pockets compose existing profile/primitive, placement and Boolean operations with explicitly supplied dimensions; no new standards catalog or duplicate pocket algorithm is introduced.

## Reuse example

[Patterned pockets](../recipes/patterned-pockets.json) is a bounded operation-list recipe: a chamfered plate, parameterized cylinder cutter, circular cutter array and native Boolean difference. Supply its `operations` to the existing execution request with workspace/revision/pointer/idempotency fields. Its dimensions are illustrative user inputs, not a claim of compliance with a fastener standard. The regression fixture checks volume and parameter-driven rebuild.

Browser acceptance uses MIT-licensed `@types/node@24.10.0` solely for Node environment typing. It adds no production runtime dependency and follows the pinned Node 24 test environment.
