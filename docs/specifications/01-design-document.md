# 01 — Design document and revisions

Status: implementation contract v1; immutable main revisions, multiple objects, scoped scalar parameters, and ordered applied-operation records are implemented. Named unit-aware parameters, restricted arithmetic expressions and atomic full modeling-suffix rebuilds are implemented in the bounded subset specified in [16](16-parametric-rebuilds.md). Named alternatives, stored measurement comparison and promotion/restoration are implemented in [17](17-design-alternatives.md). Atomic geometry/parameter batches are specified in [18](18-atomic-operation-batches.md). Stable topology selections and richer scene/evidence resources remain unimplemented. Multiple-object behavior is specified in [13](13-multiple-objects-and-placement.md). Refines master specification sections 3 and 5. [Operation contract](02-operation-contracts.md) defines execution. Keep native formats native; this document defines their shared metadata, not a replacement scene or CAD format.

## Stored model

A **workspace** owns immutable revision snapshots, a small map of named revision pointers (initially `main`), artifacts, jobs and evidence. The default active pointer is `main`. Switching a viewer's selection does not change a pointer.

Each **revision** has an opaque server-issued ID, workspace ID, optional parent revision ID, schema version, timestamp and design document. IDs are strings, never filesystem paths. Names are editable display labels and are not identifiers. A revision has at most one parent; no automatic merging.

The design document contains these collections. Empty collections are valid; optional domain features are added only when used.

| Field | Contract |
| --- | --- |
| `conventions` | Length unit, right-handed Z-up frame and tolerance profile. Animation additionally specifies frame rate and frame range. |
| `intent` | Target uses, brief, reference artifact IDs, named objectives/constraints and their verification methods. Keep-out volumes and preserved interfaces reference object/selection IDs. |
| `parameters` | Unique names, declared dimension/type and either a literal value or restricted arithmetic expression. Expressions reference other parameters by name. |
| `operations` | Ordered feature definitions: stable operation ID, registered name/version, arguments, explicit dependencies and named outputs. Updated definitions replace the old definition in the new snapshot. |
| `objects` | Stable ID, label, kind, optional parent ID, local transform, authoritative asset reference and semantic selections. Instances reference an asset; their transforms and labels are independent. |
| `resources` | Typed references for appearance materials, physical materials, images, cameras, lights, rigs, clips, joints and analysis/manufacturing definitions. Only supported resource schemas are accepted. |

The server materializes object/asset references from operation results. Clients change the document through registered operations, not unrestricted document patches. Large geometry, Blender node graphs and solver arrays remain in native artifacts. A Blender asset may own many objects; each metadata reference includes an adapter-resolvable native locator. Metadata and native scene changes commit together.

Appearance materials and physical materials are distinct resource types. Character rigs and mechanical joints are distinct. Open artistic surfaces are valid for visual use; solid operations require their own validity checks. A document may contain both artistic and engineering objects.

### Values and references

- Dimensional values use `{ "value": 20, "unit": "mm" }`; vectors use `{ "value": [0, 0, 20], "unit": "mm" }`. Dimensions must match the receiving field. Finite, unitless values are allowed only where the schema declares them.
- Transform: unit-bearing translation, dimensionless normalized quaternion `[x, y, z, w]`, and dimensionless positive scale vector; identity defaults. Mirroring is an explicit modeling operation, not a negative-scale shortcut. Adapters reject unsupported nonuniform transforms and report conversions.
- Object references identify an object in the request's source revision. Cross-workspace objects must first be imported. Immutable asset instances may be shared within a workspace.
- Selections are named features or typed geometric queries with expected cardinality. Native face/vertex indices alone are not stable references. Rebuilds resolve selections again and reject missing/ambiguous matches.
- Parameter expressions support arithmetic and parameter references through a restricted existing evaluator, with dimension checks and cycle rejection. No loops, imports, arbitrary calls or implicit reads from environment/files.

## Artifacts and evidence

An artifact record contains opaque ID, workspace, media type, role, byte size, checksum, producer/backend version and provenance. Roles include native asset, preview, reference input, export, render and analysis result. Generated records identify their source revision/job. Imported records identify their source and available licensing/provenance information. Asset dependencies (textures, linked files, etc.) use managed artifact references; packaging must resolve them before declaring an export complete.

No arbitrary server paths appear in public contracts. Checksums verify integrity; deduplication is optional. Native assets created during a mutation are attached to its committed revision. Render/measurement/analysis evidence is attached by source revision in separate immutable records, so completing a job does not rewrite an accepted document.

Evidence records contain source revision, definition/settings, input artifact IDs, method/backend versions, measured values, diagnostics and `pass`, `fail` or `not_evaluated` for each assessed criterion. Execution/convergence status is separate from criterion satisfaction. Visual criteria can reference human review. Valid geometry can still fail a design objective.

Start conservatively: evidence from an older revision is historical and cannot be presented as current verification. Re-evaluation creates new evidence. Reusing unchanged assets does not automatically reuse analysis approval.

## Mutation lifecycle

1. Resolve source revision, target pointer, expected pointer revision and idempotency key.
2. Validate contracts, references, parameter dependencies, applicable capabilities and budgets.
3. Build in isolated staging storage; rebuild affected feature definitions and their dependents in order. Unaffected native assets may be reused. Reject deletion of referenced definitions unless the same transaction updates/removes dependents.
4. Validate outputs for their target uses and create immutable artifact files. Design-constraint failures may be recorded without rejecting a structurally valid candidate; invalid references, failed requested operations and violated execution postconditions reject the transaction.
5. In one metadata transaction, compare the target pointer against its expected revision, create the revision/artifact records, update the pointer and complete the idempotency result. A mismatch rejects publication as `revision_conflict`.

Artifacts become discoverable only after metadata commits. A crash before commit leaves staging/unreferenced files eligible for cleanup; a crash after commit recovers the committed result. Never expose partially published batches. Each new revision's parent is its source revision.

### Alternatives and history

| Action | Behavior |
| --- | --- |
| Create workspace | Create empty revision and `main` pointer atomically; retry-safe creation key is scoped to the local installation/caller. |
| Fork | Create an unused named pointer at an existing revision; copies no geometry and creates no revision. |
| Edit | Source must be the selected pointer's current revision; compare-and-swap again at publication. To edit old history, fork first. |
| Compare | Read two explicit revisions and requested metrics/evidence; report unavailable or incomparable metrics, never infer them from missing results. |
| Promote | Move a target pointer to a selected revision in the same workspace, checking its expected old value. Keep old revisions; do not merge or recompute evidence. |
| Reopen | Resolve persisted pointers, document and managed assets; missing/corrupt assets cause diagnostics, never silent geometry loss. |

## Acceptance examples

- **D1 — Rebuild:** a box's width is 20 mm, depth 10 mm, height 5 mm. Changing width to 30 mm changes independently measured volume from 1000 to 1500 mm³ within the fixture tolerance. The first revision still measures 1000 mm³.
- **D2 — Relationships:** a hole-center parameter equals half the plate width. A width change rebuilds the position; an expression cycle or length-plus-angle expression fails without moving the pointer.
- **D3 — Alternatives:** fork `wide` from `main`, edit `wide`, compare both, and promote it with the expected `main` revision. A stale promotion conflicts. Reopening retains both histories.
- **D4 — Atomicity:** a two-operation batch fails on the second operation; neither result is published. Retry after a simulated post-commit crash returns the original revision once.
- **D5 — Artistic assets:** change a character pose without destroying its editable rig, UVs or textures. Reopen the asset with all dependencies. An open surface succeeds for visual use and fails a solid-only operation with a representation diagnostic.
- **D6 — Evidence:** a render/analysis started on revision A finishes after B becomes current. It remains attached to A and never appears as verification of B.
- **D7 — Identity:** rename an object without breaking references; delete a selected face through a topology change and receive a missing/ambiguous-selection error rather than applying a load to another face.

Implementation adds typed models and migration handling for `schema_version`. Persist snapshots in existing SQLite/artifact storage; no event store, generalized graph database or additional service.
