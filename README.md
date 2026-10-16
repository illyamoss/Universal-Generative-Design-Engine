# Universal Generative Design Engine

An MCP-controlled 3D creation and engineering system for objects, organic forms, faces, characters and scenes, integrating Blender with established CAD, physics, optimization and visualization libraries.

- [Corrected master specification](docs/specifications/master-specification.md)
- [Design document and revisions](docs/specifications/01-design-document.md)
- [Operations and MCP contracts](docs/specifications/02-operation-contracts.md)
- [Geometry and CAD backends](docs/specifications/03-geometry-backends.md)
- [Artistic scenes and viewer](docs/specifications/04-artistic-scenes-and-viewer.md)
- [Assemblies, physics and optimization](docs/specifications/05-assemblies-physics-and-optimization.md)
- [Manufacturing and export](docs/specifications/06-manufacturing-and-export.md)
- [First vertical slice](docs/specifications/07-first-vertical-slice.md)
- [Engineering standards](docs/engineering-standards.md)
- [Agent instructions](AGENTS.md)
- [Original user specification](docs/reference/original-master-specification.md)

The full original engineering scope and named technology stack are retained, with Blender added for artistic modeling, characters and presentation. Custom code is limited to integration, state, contracts, declarative recipes, orchestration, and verification. Numerical and geometry algorithms remain library responsibilities.

Current status: specification baseline; implementation has not started.

## Local Python environment

Use an isolated virtual environment for development commands and dependencies:

```sh
python3 -m venv .venv
source .venv/bin/activate
```

The Python runtime version and dependency lockfile will be pinned during native-stack qualification. Recreate `.venv` with that interpreter when selected. Blender/native workers use their qualified isolated environments.
