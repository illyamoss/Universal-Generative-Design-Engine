# 02 — Operations and MCP contracts

Actual solver/broker/worker readiness is exposed separately from qualification through
`engine_get_runtime_status`, `/api/runtime` and capability `runtime_readiness`; see
[38](38-engineering-workflow-reliability.md).

Status: implementation contract v1; generic geometry/parameter execution with atomic batches, capability discovery, workspace/revision inspection and the qualified geometry operations are implemented. Parameter bindings and rebuilds follow [16](16-parametric-rebuilds.md). Named alternatives and measurement comparison follow [17](17-design-alternatives.md). Atomic geometry/parameter batches and named object outputs follow [18](18-atomic-operation-batches.md). Revision-pinned inspection reads/derivations use the single-operation envelope in [25](25-engineering-inspection.md), via engine_inspect and typed snapshot/motion evidence aliases. Closed-loop assembly motion and trajectory evidence are defined in [26](26-prescribed-cad-assemblies.md). Queued/cancellable analysis jobs, bounded synchronous analysis and solved-field snapshot envelopes follow [28](28-meshing-and-linear-analysis.md). General uploads and queued geometry batches remain unimplemented. Refines master specification section 4 and uses [design-document semantics](01-design-document.md). This defines the application interface; the pinned official SDK supplies MCP transport behavior.

## Registry

One explicit registry maps `(name, version)` to a typed input model, output model and handler. Each entry declares effect (`read`, `derive` or `mutate`), accepted representations, units/limits, backend prerequisites, postconditions and examples. `read` returns metadata; `derive` may create immutable evidence/artifacts for an existing revision; `mutate` creates a design revision. Expensive work in either category may require a worker.

Capability discovery reports installed backend/build versions and `verified`, `unverified` or `unsupported` status with reasons for the applicable configuration. Only verified configurations execute through the public interface; qualification tests exercise adapters directly. Unknown/unavailable configurations do not imply support. Add operations as their implementation slices qualify them, without exposing fake handlers for the whole roadmap.

Operations use names such as `geometry.box`, `scene.set_pose`, `document.set_parameter` and `artifact.export`, with positive integer contract versions. Naming examples are not claims that these operations exist. Backend selection is recorded; requests with several possible routes must either select one or use a documented registry default. No silent route or algorithm substitution on failure.

## Tool surface

| Tool | Required purpose |
| --- | --- |
| `engine_get_capabilities` | List/filter operations; obtain schemas, versions, compatibility and limits. No workspace required. |
| `engine_initialize_workspace` | Create conventions, empty document and `main` pointer using a creation idempotency key. |
| `engine_execute` | Run one operation or an atomic mutation batch using the envelope below. |
| `engine_get_workspace`, `engine_get_revision` | Inspect pointers and document snapshots. Resolve a pointer once and return its concrete revision ID. |
| `engine_fork_revision`, `engine_compare_revisions`, `engine_promote_revision` | Alternative-design actions defined in spec 01; pointer mutations require idempotency and expected state. |
| `engine_get_job`, `engine_cancel_job` | Observe or request cancellation of work. |
| `engine_get_artifact` | Retrieve managed artifact metadata/content through the supported delivery mechanism. |
| `engine_inspect`, `engine_simulate_assembly_motion` | Derive revision-pinned inspection and assembly-motion evidence through the shared inspection handler. |

Retain all original tool names, including render, export and simulation tools, as typed convenience aliases to the same handlers. Aliases and generic execution share validation, revisions, errors, budgets and idempotency records. Inspection helpers similarly delegate to registry reads. Aliases become available with their underlying capability.

Asset import accepts an already ingested, workspace-owned artifact ID. The local client uploads bytes through a bounded application endpoint that checks size/checksum and returns that ID; native parsing happens in the isolated import job. Neither MCP nor the upload interface accepts an arbitrary server path. A broader remote asset-fetch service is outside this contract.

## Execution request

All executions specify `workspace_id`, `source_revision`, `idempotency_key` and an `operations` list. Mutation requests additionally specify `target_pointer` and `expected_revision`; for ordinary edits both revision fields must match the pointer at admission, and the expected value is checked again at commit. Historical `revision.fork` sources follow the explicit exception in [17](17-design-alternatives.md), while retaining an expected guard-pointer revision. Reads/derivations have no target pointer and never advance it. Requested resource budgets may only tighten server ceilings.

Every operation has a unique request-local `id`, registered `name`/`version`, and schema-validated `arguments`. Arguments may use these tagged references where their schema allows them:

- `{ "parameter": "width" }`: a parameter in the staged document.
- `{ "object_id": "obj_existing" }`: an object in the pinned source/staged document.
- `{ "result": "body", "output": "object" }`: a declared output of an earlier operation in the same batch.

Example: create and place a precision CAD box in one atomic mutation. IDs are illustrative; the workspace/revision must already exist.

```json
{
  "workspace_id": "ws_example",
  "source_revision": "rev_001",
  "target_pointer": "main",
  "expected_revision": "rev_001",
  "idempotency_key": "create-box-001",
  "operations": [
    {
      "id": "body",
      "name": "geometry.cad_box",
      "version": 1,
      "arguments": {
        "backend": "opencascade",
        "size": { "value": [20, 10, 5], "unit": "mm" }
      }
    },
    {
      "id": "place",
      "name": "geometry.cad_translate",
      "version": 1,
      "arguments": {
        "object_id": { "result": "body", "output": "object" },
        "translation": { "value": [10, 0, 0], "unit": "mm" }
      }
    }
  ]
}
```

Preflight checks schemas, duplicate IDs, references, order, representations where statically known, availability and budgets. Validate resolved native outputs again at runtime. No forward references, loops or arbitrary executable expressions. Execute sequentially initially; no generalized scheduler is needed. Server-issued stable operation/object IDs replace request-local references when persisting the feature definitions.

Only mutation operations compose in an atomic batch. Reads/derivations execute singly against a committed revision; request a snapshot/export after the mutation commits. This avoids publishing evidence for abandoned intermediate states. Parameter-changing operations trigger the rebuild rules in spec 01 before publication.

## Results and errors

Use one application result envelope for immediate completion and job completion:

| Field | Meaning |
| --- | --- |
| `status` | `succeeded`, `failed`, `cancelled`, or `accepted` while queued/running |
| `execution_id`, `job_id` | Stable execution identifier; job ID only when dispatched |
| `workspace_id`, `source_revision` | Exact input identity |
| `result_revision` | Newly committed revision for a successful mutation; otherwise absent |
| `outputs` | Per-operation declared results, artifact IDs and measurements; only published on success |
| `warnings`, `error` | Structured diagnostics; error only for failure, with code, message, operation ID/field when applicable and recoverability |

Never use NaN, sentinel numbers or an empty success payload to hide failures. Unknown extra input fields are rejected. Optional absent fields differ from explicitly nullable values; schemas declare nullability. Additive output fields may be ignored by clients; incompatible changes require an operation-version change.

Expected error codes: `invalid_input`, `not_found`, `revision_conflict`, `idempotency_conflict`, `unsupported_operation`, `unsupported_representation`, `unsupported_export`, `selection_not_found`, `selection_ambiguous`, `dependency_error`, `resource_limit`, `backend_failure`, `internal_error`. Detailed native diagnostics remain in managed job artifacts, not stack traces exposed as routine user messages.

Tool execution failures map to the pinned SDK's error-result convention; protocol/invalid-tool-call failures remain protocol errors. Successful structured results match the advertised output schema. Snapshot aliases additionally return native MCP image content with MIME type and camera/frame/revision metadata. Large binary assets use resource links/application URLs; no large base64 geometry dumps into text results.

## Retry, jobs and publication

Idempotency keys are scoped to workspace and normalized application action, shared across aliases and generic calls. Same key plus the same normalized request returns the existing execution/job/result, even if the pointer has since moved. Different payload returns `idempotency_conflict`. Compare requests after schema defaults/unit normalization using established serialization/hashing facilities. Resolve duplicate keys before stale-revision rejection. A corrected or intentionally repeated action uses a new key.

The server chooses immediate or queued execution according to the registered policy/budget; native work never runs on the API event loop. Queued work pins its source revision, operation versions, backend configuration and inputs at admission. Persist execution/job records outside Redis. Worker retries reuse the execution identity and commit once; no automatic rebase if the target pointer moves.

Jobs transition `queued → running → succeeded|failed|cancelled`; queued cancellation is also allowed. Cancellation requests are idempotent. Publication and cancellation race through one durable decision: if publication commits first, return success/already completed; if cancellation wins, prevent publication, terminate subprocesses and clean staging. Crashed jobs reconcile to their committed result or a bounded retry/failure; never infer success from worker exit alone.

## Acceptance examples

- **O1 — Discovery:** a qualified operation exposes schemas and runs; an unavailable backend returns its reason without attempting a substitute.
- **O2 — Composition:** the example resolves the first output into the rename, yields one revision and a 1000 mm³ box within the fixture tolerance. A forward/missing output reference fails preflight; a runtime failure publishes no partial objects.
- **O3 — Retry:** lose the response after commit, repeat through the convenience alias, and receive the same execution/result. Reusing that key with a changed dimension conflicts.
- **O4 — Concurrency:** two edits start from the same pointer; at most one advances it. The other reports `revision_conflict` and preserves its diagnostics.
- **O5 — Jobs:** queued analysis remains attached to its source revision after another edit. Restart/cancel/commit-race tests show no duplicate revision or cancelled publication.
- **O6 — Boundaries:** reject unknown arguments, non-finite dimensions, wrong units, arbitrary paths and unsupported representation conversions before native execution where possible.
- **O7 — Images:** a real MCP client receives an image content block and source/camera metadata; the image and viewer asset refer to the requested revision.

Typed schemas and executable contract fixtures are added with implementation. This document does not prescribe hundreds of unused operation schemas, a custom protocol, or a new execution framework.

Project metadata, named part creation and explicit focus guards extend the operation envelope as described in [37](37-project-structure-and-context.md). Registry capabilities expose output metadata schemas alongside operation arguments.

## Modeling execution guidance

MCP initialization supplies a concise task-routing policy: MCP-only modeling and images,
a focused context/edit/check path for small edits, coherent batches and milestone
inspection for new designs, and readiness checks before requested engineering studies.
Computer use, browser screenshots and source/script detours are prohibited for modeling;
explicit engine/UI development is outside that policy. Context reuse never bypasses stale
selection, revision conflicts or geometry/evidence checks. The full optional agent prompt
is [engineering design agent](../engineer-system-prompt.md).

Keep only one enabled client connection per engine endpoint. Restart the backend after
instruction changes and reconnect the MCP client to receive initialization guidance.
Instructions do not revoke host tools or set model reasoning effort; speed improvements
require measured modeling runs and are not inferred from these configuration changes.

### New-project entry point

For a new-project request, MCP guidance requires `engine_initialize_workspace` as the first
tool call and an immediate user-visible clickable `viewer_url` before modeling or extended
discovery. The current viewer tab is never reused implicitly. The initialization result
adds `viewer_url` without changing workspace creation/idempotency. Its base is configured
by `UGDE_VIEWER_URL`, or defaults to `http://127.0.0.1:<UGDE_VIEWER_PORT>` (port 5173).
A configured path prefix is preserved and trailing slashes normalized. This is a link,
not a browser-open side effect. Existing-project edits still resolve explicit context.
