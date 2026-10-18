# Structured projects, part identity and agent context

Implementation contract v1. Project is the user-facing name for the existing workspace.
IDs, native authority, atomic commits and one design document remain unchanged.

Revision-owned groups form a containment tree independent of mechanical joints. Each
object has an optional group parent, label and appearance. Instances reference an existing
part definition, with independent identity, name, appearance and absolute rigid placement.
Definition edits regenerate linked instances from native sources; geometry edits on an
instance require explicit detachment. No instance chains. Legacy revisions remain immutable.

Every mutation can attach `object: {name, parent_id, color}` to its object output. Registry
operations create groups, configure object metadata, instantiate/place/detach parts, delete
unreferenced nodes and assign appearance. Names are display text; IDs and paths resolve
ambiguity. Feature records expose actual operations, parameters and declared dependencies.
Imported geometry never claims recovered parametric features. Containment applies no
geometry transform; OpenCASCADE/Trimesh materialize placements. Fields need explicit conversion.

MCP and HTTP expose project summaries, paged trees, part details and history, always carrying
revision identity. A viewer owns an explicit opaque context ID. Selection updates issue an
immutable token containing project, revision and object IDs. MCP reads a chosen viewer
context; multiple viewers never imply a global current project. Mutations may supply a
selection token; source identity and explicit targets must match. Later clicks do not
retarget prepared edits. Stale or empty selection is never interpreted as the first part.
Selection, camera and temporary visibility are session state; names, hierarchy and appearance
are design metadata. Explicit color overrides imported finish; instance color overrides its
definition, followed by nearest assembly color. Hover/X-ray are temporary. Physical material and result-field colors stay separate.

The model browser synchronizes tree and viewport selection, labels, feature/parameter details
and temporary hide/isolate. Camera dragging does not select. Escape clears selection. F
frames selection or the full design. X remains keyboard-only. Live updates retain surviving selected IDs and issue a new revision-bound token; historical
preview and project switching clear selection. Revision replacement clears
stale selection and loads matching tree, geometry and appearance atomically.

Acceptance: create a named assembly with a parameterized arm and four placed instances via
MCP; independently measure placements and definition rebuilds; detach one and edit it alone.
Retrieve clicked focus through MCP, freeze its token across later clicks, reject stale or
foreign tokens and unrelated edits. Reopen historical snapshots with their correct structure
and colors. Preserve legacy IDs/bytes and metadata through rebuilds/batches. Reject cycles,
dangling references, deletion/consumption of referenced definitions or mechanical assembly
parts, nonempty groups and failed native placements without partial publication. Browser
checks cover names, click versus drag, context handoff, tree navigation, visibility and X-ray.

## Registry and transport contracts

| Operation | Arguments |
| --- | --- |
| `document.create_group` | `name`, optional group `parent_id`; returns a group object ID |
| `document.configure_object` | `object_id`, optional `name`, `parent_id`, `color`; explicit null parent reparents to root and null color restores inheritance |
| `document.create_instance` | definition `object_id`, `name`, optional `parent_id`, `placement` |
| `document.place_instance` | instance `object_id`, absolute `placement` |
| `document.detach_instance` | instance `object_id`; retains accepted native geometry, removes the definition link |
| `document.delete_object` | unreferenced `object_id`; does not cascade |
| `appearance.set` | `object_ids`, hex `color` or null to clear explicit appearance |

Placements use `translation_mm` and normalized `quaternion_xyzw`. Source definitions remain
primary part occurrences; an instance is an additional occurrence. Source and instance
geometry are materialized in world coordinates, preserving existing solver/export routes.
After detachment, native geometry editing operations act on that accepted shape; detachment
does not invent an independent parametric recipe. Instance fields require explicit mesh/CAD
conversion. Part features expose the definition history while instances remain linked.

`Operation.object` accepts name/parent/color for output identity. Batch parent IDs may use
`{result: earlier_operation_id, output: object}` in arguments or output metadata. Source
geometry names, groups and appearances replay with stable IDs through parameter rebuilds.
Appearance applies in the browser; independently requested technical snapshots retain their
explicit snapshot-color settings.

MCP: `engine_list_projects`, `engine_get_project_context(workspace_id, context_id?)`,
`engine_get_model_tree(workspace_id, revision_id, offset, limit)`,
`engine_get_part(workspace_id, revision_id, object_id)`, `engine_get_viewer_contexts(workspace_id?)`.
All mutations still use `engine_execute`. Optional execution `selection: {token, scope}`
freezes a viewer focus; scope is instance by default, or definition for an explicitly targeted
shared-part edit. Server instructions tell clients to read focus before pronoun-based edits.
The standalone viewer does not inject messages into arbitrary chat hosts.

HTTP mirrors context/tree/part reads beneath `/api/workspaces/...`. POST `/api/viewer-contexts`
creates an explicit context; PUT `/api/viewer-contexts/{id}` updates it. Thirty-second
heartbeats retain live contexts; inactive viewers disappear from listing after 90 seconds.
Old selection tokens remain immutable and require their exact source revision.

No new native dependency, event store, plugin framework or geometry kernel. Storage migration
5 adds context/token tables only. Existing revision JSON and artifact bytes are untouched.


Rigid reuse and joint-controlled placement currently have separate qualified routes. Detach
linked occurrences before defining mechanical joints, or import a native artifact as an
independent definition before reusing a joint-controlled part. The boundary rejects mixed
placement ownership rather than applying a definition transform twice. Assembly containment
is still independent of joints and supports all representations. Capabilities report this
scope explicitly. It can be expanded when independent definition/occurrence frames are
qualified through the joint solver.

Surviving selections and temporary visibility follow live revisions in the same project; historical previews clear them. Context tokens always refresh to the accepted displayed revision.

## Local verification — 2026-10-18

Seven project acceptance tests passed, including actual OpenCASCADE rigid rotation and detached
editing, real Manifold placements, parameter-bound placement rebuilds, MCP transport handoff,
revision-pinned delivery records and injected native failure recovery. Existing core parameter,
composition, batch, revision and migration checks passed. Eleven viewer unit tests passed.
The complete Chromium suite passed 15 scenarios; two optional native CAD browser fixtures
were skipped locally. A focused two-scenario rerun passed after adding live-selection retention.
Python/TypeScript types, lint/format checks and production build passed. Vite retains its
existing warning about the single JavaScript bundle exceeding 500 kB. Remote CI is not claimed
as run here; the required OpenCASCADE CI job now includes the project acceptance tests.

The minimal floating viewer sidebar and contextual selection-card presentation are specified in
[viewer contract v10](04-inspection-and-viewer.md#minimal-project-shell-and-selection-card-v10).
C captures/restores isolated object IDs independently of the active MCP selection;
Escape therefore clears focus without losing isolation or prior manual visibility.
