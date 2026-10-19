# Parameter-driven rebuilds

Status: accepted implementation slice v1; verified with real Manifold/OpenCASCADE geometry, MCP and Chromium acceptance tests.

## Public behavior

`document.set_parameter` v1 takes `name` (ASCII letter followed by letters/digits/underscores, at most 64 characters) and `definition`: either `{value: number, unit: "mm" | "deg" | "1"}` or `{expression: string, unit: ...}`. It creates or replaces a named definition. Expressions use declared parameter names, numeric constants, parentheses, unary signs and `+ - * /` only. Pint evaluates quantities; degrees have a distinct angle dimension. Unknown names, cycles, incompatible dimensions, division by zero and non-finite results reject the change. Maximum 64 definitions, 256 expression characters, 128 syntax nodes and absolute resolved magnitude 1e9. Dependencies must already exist when adding a definition; updating a definition can introduce a cycle and must fail atomically.

Every numeric input of the existing geometry operations and `document.set_width` may instead contain `{parameter: "name"}`. The parameter's declared unit must match the field's explicit unit (or `1` for unitless axis components). Native input validation still applies after resolution. References cannot replace identifiers, units, whole vectors or geometry arguments. Discovery advertises this alternative in numeric input schemas.

Definitions live in `parameter_definitions`; resolved values appear in the existing `parameters` map. Historical generated scalar aliases remain readable but are not expression variables until explicitly declared. Declared parameters take precedence over those aliases. New operation records retain original arguments, parameter dependencies and resolved native parameters.

## Rebuild and compatibility

The first parameter-bound operation records its immutable source revision as the rebuild base. On parameter edits, replay the complete modeling suffix from that base, including downstream placements and booleans, with updated values and original object IDs. This conservative full suffix rebuild handles consumed cutters without inventing stable face references. Prefix objects and source artifacts remain unchanged. There is no fixed modeling-operation count ceiling. A rebuild has a 300-second elapsed budget checked before and after each operation; existing native per-operation watchdogs remain. Budget failure preserves the accepted revision and publishes no rebuilt outputs. Independent suffix operations are also replayed; selective caching is deferred. Instance creation, detachment and downstream Boolean use replay in order, so a regenerated subtraction copy follows its definition. See [reliability corrections](38-engineering-workflow-reliability.md).

Replay uses the existing registry/operation implementation in private temporary SQLite/artifact storage. Existing artifacts are read from the original managed store; all new outputs remain private until the entire rebuild succeeds. Publish the resulting document and rebuilt intermediate/source assets together using one expected-revision check and metadata transaction. Preserve the original ordered operation IDs/history and append the parameter edit. Failed rebuilds, worker crashes and stale publication preserve the accepted revision; successful retries return the committed result once. Existing snapshots require no rewrite, and operations preceding the first binding need no reconstructable feature definitions.

This is an additive snapshot-format extension, not a general feature-graph framework. Named alternatives and atomic geometry/parameter batches are subsequently specified in [17](17-design-alternatives.md) and [18](18-atomic-operation-batches.md). Parameter deletion, topology selections, cross-operation expression references and selective rebuild optimization remain outside this slice.

## Acceptance

- Through MCP, create a plate parameterized by width, derive its hole center as `width / 2`, position a cylinder and cut the plate. Changing width from 40 to 60 mm updates measured plate bounds and hole position, with analytic remaining volume and independent mesh cross-section/volume evidence. Preserve IDs, siblings, historical source bytes, reopen and idempotent replay.
- Reference units, dependencies and expression limits are enforced; cycles and code-like expressions fail without side effects. Manifold and CAD inputs share the same resolution path.
- A downstream invalid feature or a native child failure after earlier replay work publishes neither a revision nor partial artifacts. Retrying can succeed. A concurrent pointer change rejects final publication.
- A literal-only legacy document can add parameters and begin using bindings without losing existing objects or scalar aliases. Discovery schemas and HTTP/MCP contracts remain compatible.

## Dependency decision

Pint 0.26.1 (BSD) supplies restricted arithmetic evaluation and dimensional quantities, avoiding a custom expression evaluator. Only the small declared unit set is loaded. Python's AST validates the allowed syntax and standard `graphlib` orders dependencies; neither executes user code. Pin Pint and its transitive dependencies in the existing application lock; native worker environments are unchanged.
