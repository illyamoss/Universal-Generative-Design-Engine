# Engineering standards

Status: implementation constraints, established before coding. Keep this document short; executable configurations take over mechanical rules as each runtime is scaffolded.

## 1. Principles

- Prefer straightforward, explicit code and native library capabilities. Write integration, not replacement algorithms.
- Keep each module responsible for one cohesive capability. Prefer composition and ordinary functions; use classes for owned state/resources or a meaningful interface.
- Choose the simplest design that satisfies current requirements. Introduce an abstraction at a real boundary or when repeated behavior demonstrates its value. Small duplication is preferable to an incorrect generalization.
- Make invalid states difficult to represent. Validate external inputs once at each trust boundary, then use typed internal values. Check native outputs before publishing them.
- Keep side effects explicit. Pass configuration and dependencies at construction/call sites. No mutable global workspace, hidden service locator, import-time native initialization, or automatic network access.
- No blanket SOLID/DDD pattern checklist, inheritance framework, event sourcing, microservices, custom plugin system, or generic workflow engine. Immutable revisions do not require those architectures.

## 2. Languages and mechanical style

| Area | Rule and enforcement |
| --- | --- |
| Backend/adapters | Python, Ruff formatting/linting and mypy strict; pytest for tests |
| Viewer | TypeScript with `strict`, `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`; ESLint with typescript-eslint and Prettier; Vitest for logic, Playwright for browser flows |
| Native glue | C++ only where needed to expose an existing library function; clang-format with LLVM style, 100-column limit, RAII and no owning raw pointers |
| Files | UTF-8, LF, final newline; spaces, four for Python and two for TypeScript/JSON/YAML/C++ |
| Formatting | Python: Ruff, double quotes, 100-column target. Viewer: Prettier, double quotes, semicolons, trailing commas and 100-column target. Let formatters decide wrapping |
| Naming | Python `snake_case`, types `PascalCase`; TypeScript values `camelCase`, types `PascalCase`; descriptive names, boolean predicates, constants only for meaningful stable values |

Pin the Python, Node, Blender and native build versions after checking library compatibility; Blender may require its bundled Python environment. Do not force every worker into the API's interpreter. Commit dependency lockfiles and reproducible native environment/build manifests. Pin checker versions too; their defaults can change. Do not run two competing formatters on the same language.

Use a repository-local `.venv` for Python application development, tools and tests. Create it with the selected interpreter using `python3 -m venv .venv`; activate it or call `.venv/bin/python` and environment-local tools explicitly. Install dependencies only into this environment, never system Python. Recreate it from committed manifests/lockfiles when the selected interpreter changes. Blender and native workers retain their separately qualified bundled/container environments. Ignore virtual environments, caches and local secrets in Git; commit reproducible dependency definitions instead.

Use comments for rationale, units, coordinate conventions, unusual library behavior and tradeoffs. Public operations need concise input/output/error documentation. Avoid comments that narrate obvious code. No arbitrary line-count limits, mandatory docstrings on trivial helpers, or decorative abstractions.

## 3. Boundaries and patterns

Start with this layout as code is introduced; do not create empty packages in advance:

```text
src/design_engine/
  domain/          # Typed design values, references, constraints and errors
  application/     # Operations, revision coordination and adapter contracts
  adapters/        # Native libraries, persistence, rendering and solver integrations
  api/             # MCP and HTTP translation
  workers/         # Job entry points and process lifecycle
  bootstrap.py     # Explicit dependency construction and registry registration
viewer/src/        # Browser scene, interaction, loading and presentation
tests/             # Unit, integration and end-to-end fixtures
```

Domain imports neither transports nor native libraries. Application code depends on domain values and small adapter protocols. Adapters implement those contracts; API/workers call application services. Bootstrap wires concrete implementations. Enforce these directions with import-linter contracts when packages exist. No cycles or imports of adapter internals from handlers.

Use Pydantic at API/configuration boundaries and typed dataclasses/value objects internally when useful. Operation schemas are the authoritative public contract; generate viewer contract types from them during builds and check for drift. TypeScript types do not validate network data: validate untrusted responses at runtime. Large geometry lives in artifacts/native objects, not giant JSON model lists.

Native handles stay inside their adapter and owning process. Pass artifact references and typed metadata across processes. A registry entry is a schema plus adapter-backed handler; original tool aliases delegate to it. Use explicit registration, not reflection-based discovery. Prefer plain TypeScript and Three.js for the minimal viewer; add a UI framework only for demonstrated interface complexity.

Strict typing applies to project logic. Untyped native packages may use narrowly scoped stubs or adapter-only suppressions with a reason. `Any`, TypeScript `any`, unchecked casts, `type: ignore` and lint disables must be local, specific and justified; no project-wide escape hatches.

## 4. Correctness and resource ownership

- Represent quantity units, coordinate frames, geometry representations and revision IDs explicitly. Normalize at boundaries. Reject non-finite values where unsupported. Numerical comparisons use a named, justified tolerance; no unexplained epsilon scattered through code.
- Accepted revisions and artifacts are immutable. Use a temporary work directory and one atomic publication/metadata transaction; retry keys prevent duplicate commits. Migration scripts preserve existing projects and are versioned with storage changes.
- Model job states and allowed transitions explicitly. Native CPU/GPU work runs in workers, never on the HTTP event loop. Retries are bounded and reserved for recoverable failures; cancellation cleans up subprocesses and temporary state.
- Use context managers/`try...finally` for files, native handles, render sessions and subprocesses. Dispose Three.js geometries, materials, textures and subscriptions when their owner unloads; cancel obsolete loads to prevent stale revisions appearing.
- Raise typed domain errors with stable codes and actionable context. Catch narrowly; translate at API/worker boundaries, preserve causes, and log unexpected failures. No swallowed exceptions, fake success, silent precision loss, or fallback that changes the requested method.
- Emit structured logs containing operation/job/workspace/revision identifiers, timings and backend versions. Do not log binary assets, secrets or entire payloads. Keep user messages concise; retain detailed diagnostics in job artifacts.
- Resolve artifact IDs through managed storage; do not accept arbitrary server paths. Invoke subprocesses with argument arrays, not shell interpolation. Keep imported Blender scripts disabled and evaluate only restricted parameter expressions.

## 5. Tests and evidence

Use unit tests for our state transitions, contracts, conversions and orchestration decisions; integration tests for actual libraries, file interchange and workers; end-to-end tests for MCP creation/edit/render/export and browser loading. Mock slow/external boundaries for focused unit tests, but qualify each advertised native capability with real-library fixtures.

Expectations come from requirements, analytic/reference geometry, known solver cases, and explicit visual criteria—not implementation internals. Include invalid inputs, unit/frame conversions, ambiguous selections, retry/cancel/crash recovery, stale results, and native resource cleanup where relevant. Do not retest entire upstream libraries or chase a coverage percentage with trivial tests.

Numerical tests declare tolerances. Artistic acceptance includes multi-view human review; file validity is insufficient. Pixel comparisons are limited to controlled render environments, never cross-platform exact-image guarantees. Performance tests declare hardware, input sizes and budgets; run expensive solver/GPU suites in their qualified environment.

Missing native dependencies may skip local integration tests with a visible reason; the corresponding required CI job must fail or remain incomplete, never report a qualified capability from skipped tests.

## 6. Completion and change discipline

The first runnable scaffold adds executable checks for formatting, linting, strict types, import boundaries, relevant tests and production builds. Python gates: `ruff format --check`, `ruff check`, `mypy`, `pytest`. Viewer gates: Prettier check, ESLint, `tsc --noEmit`, relevant tests and build. Native glue adds formatting/build and a real binding smoke test. Configure required CI jobs for touched backends, with a broader scheduled integration suite as needed.

A change is complete when its acceptance criteria pass, errors and cleanup are handled, relevant checks ran, and the affected contract/spec is current. Report unrun checks and limitations. Do not claim these checks are enforced until configuration and CI exist.

Keep dependencies minimal and explain each addition's responsibility, license compatibility and maintenance implications. Use established libraries for missing algorithms. Write a short decision note only for consequential choices such as a new backend, storage model or public-contract change. Do not require approval for routine code choices or produce paperwork for every function.

References: [Ruff formatting](https://docs.astral.sh/ruff/formatter/), [mypy strict mode](https://mypy.readthedocs.io/en/stable/command_line.html), [TypeScript compiler options](https://www.typescriptlang.org/tsconfig/).
