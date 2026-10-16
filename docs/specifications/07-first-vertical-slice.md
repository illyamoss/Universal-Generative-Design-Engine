# 07 — First vertical slice: create, inspect and revise an object

Status: accepted implementation slice v1. The Manifold-backed box path, MCP workflow, viewer preview, immutable revisions and real worker-kill cleanup/retry path are verified. The OpenCASCADE runtime later passed the separate probe in [09](09-opencascade-worker-qualification.md), but no precision CAD operation is registered yet; headless PyVista snapshots remain unverified. Manifold was selected for this first slice because the `pythonocc-core` worker had not yet been qualified. Uses specs [01](01-design-document.md), [02](02-operation-contracts.md), [03](03-geometry-backends.md), and [04](04-artistic-scenes-and-viewer.md). It establishes shared end-to-end foundations, not the product's final feature scope.

## Goal

From one supported real backend, an MCP client creates a workspace and box, receives a revision, inspects dimensions/volume, views the same revision, changes a named parameter, sees the new revision, and reopens both revisions. An intentionally invalid operation must leave accepted state intact.

## Included

- `.venv`, pinned Python runtime/dependencies for the application, formatter/linter/types/test gates, minimal packaging and local run instructions. Native backend availability is declared; do not install or pretend all planned libraries are qualified.
- Thin FastAPI/application/MCP wiring with actual official SDK and schemas for workspace creation, capability lookup, execution, revision/workspace read, geometry inspection, image/preview retrieval and job retrieval if the selected adapter requires a job.
- One qualified primitive route, preferably OpenCASCADE box creation if worker compatibility probe succeeds. Otherwise select another already-specified backend only after reporting the reason in the capability matrix; no fake geometry fallback.
- SQLite metadata plus filesystem artifact staging/publication, immutable revisions, `main` pointer, parameters/operation record, stable object IDs, idempotency and expected-revision compare-and-swap.
- One real viewer scene load with orbit controls; PyVista snapshot only if headless rendering qualifies in the selected environment. Both preview and measurement identify their revision.

## Excluded

All other primitives and advanced geometry, Blender authoring, cross-representation conversions, assemblies, analysis, optimization, manufacturing rules, production hosting and multiuser authentication. Keep contracts extensible, but do not scaffold empty subsystems.

## Acceptance

1. In a clean environment, create/rebuild `.venv` from committed manifests and run all configured checks using documented commands.
2. Start the application and connect an independent MCP client; capability discovery lists the verified box route and schema.
3. Create a workspace; create a 20 × 10 × 5 mm box. It returns a committed revision, named object, preview artifact and exact source revision.
4. Independent geometry inspection reports bounds and 1000 mm³ volume within declared tolerance. Viewer loads that revision and allows orbit/pan/zoom; it never displays an artifact from another revision.
5. Set width to 30 mm through a parameter/operation; create a new revision with 1500 mm³ volume. Reopen either revision and recover its own dimensions/artifacts.
6. Submit invalid dimensions and a stale revision. Each returns a stable error; `main` and accepted artifacts remain unchanged.
7. Repeat a committed request with the same idempotency key and receive the same execution/revision. Same key with different content conflicts.
8. Kill the worker during staging and restart. No partial artifact or revision becomes visible; diagnostics survive.

The slice is complete only after these criteria pass against the real backend and independent MCP client. Record the selected backend/version, tolerance, viewer/runtime environment and any headless-render limitation. Then proceed to the next subsystem slice without redefining overall scope.
