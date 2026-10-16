# Repository instructions

Read `docs/specifications/master-specification.md` for product requirements and `docs/engineering-standards.md` for implementation rules before changing code. The original specification is historical context; the revised specification is the current baseline.

- Preserve the full artistic and engineering scope and the selected library responsibilities.
- Build adapters and orchestration; use established libraries for geometry, graphics, meshing, physics and optimization algorithms.
- Implement the smallest complete behavior with explicit acceptance criteria. Keep changes focused; avoid speculative infrastructure or unrelated refactoring.
- Keep native library objects inside their adapters/workers. Keep protocol handlers thin. Enforce units, revision identity and representation compatibility at boundaries.
- Use typed contracts, explicit dependencies and the repository's formatter/linter settings. Do not weaken checks to make code pass.
- Run project Python commands and install dependencies in the repository's `.venv`; never install into system Python. Keep Blender/native workers in their qualified isolated environments. Never commit environments or secrets.
- Extend the existing operation registry; do not create a new framework or duplicate a convenience tool's implementation.
- Test behavior and failure recovery using independent expectations. Native integrations require real-library tests; mocks alone do not qualify a capability.
- Run relevant checks and report actual results, including checks not run. Never describe an untested capability as verified.
- Update the affected spec/contract when behavior changes. Record consequential architecture departures briefly with their reason; routine implementation choices need no additional approval.
- After completing each coherent set of requested changes and relevant checks, create a focused Git commit with a descriptive message, then push it to the configured upstream branch. Do not commit secrets or generated environments. If a push fails, retain the commit and report the exact blocker; never discard the user's changes.

This repository currently contains specifications and initial formatting settings. Runtime scaffolding must add the executable quality checks described in the engineering standard before the first implementation slice is accepted.
