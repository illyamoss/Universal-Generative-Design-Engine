# 24 — Managed STEP import and component reuse

Status: implementation contract v1. Extends [geometry](03-geometry-backends.md) and
[managed interchange](23-physical-lattices-and-field-distance.md). Blender remains deferred.

## Operation and authority

`geometry.cad_import` version 1 uses OpenCASCADE's XDE `STEPCAFControl_Reader` in the
existing isolated worker. Supply exactly one of `data_base64` or a workspace-scoped
`source_artifact_id`, and an explicit `source_up_axis` (`Y` or `Z`). STEP's declared
length units are converted by XDE to millimeters; there is no caller-provided scale
override. Missing unit declarations fail. Y-up converts by +90 degrees about X to
the engine's right-handed Z-up frame.

An optional `component_path` is a zero-based occurrence path through the returned XDE
hierarchy: `[root_index, child_index, ...]`. Omission imports every root. Selection
imports the chosen part or subassembly at its original world placement, including
all ancestor transforms. Paths identify occurrences within the exact retained source;
they are not stable topology identifiers across replacement files. Repeated instances
retain a shared source-local `definition_id` and distinct occurrence paths.

The operation creates one `opencascade_brep` object, possibly containing several
separate solids. It does not fuse contacting or overlapping parts. Its volume is the
sum of solid volumes, not the union volume of an assembly. Component reuse is a new
import from the retained source artifact with a selected path. Existing CAD placement,
feature, Boolean and CAD-to-mesh operations accept the result normally.

Publish atomically:

- Exact original `.source.step` bytes with SHA-256 provenance.
- Canonical millimeter STEP geometry, checked by reloading and comparing solid count,
  volume and bounds using the existing `1e-6` tolerance.
- Derived meter-based GLB preview, with individual meshes for separate solids.
- `measurements.step_import`: source length-unit names, normalized unit, source axis,
  selected path, root count, transfer warning count and flattened occurrence hierarchy.
  Each node records path, occurrence/definition names, definition ID, assembly flag,
  source-frame local transform and normalized world transform. Matrices are row-major
  4×4 matrices acting on column vectors; translation entries are millimeters.

Original source and hierarchy preserve names and assembly provenance. The canonical
STEP is geometry authority for subsequent modeling; it does not promise to preserve
editable XDE assembly structure, colors, PMI, physical materials or feature history.
Warnings state this boundary. Joints, instance-aware editing and assembly motion remain
in the later assembly slice. Textures/reference images belong to later artistic import.

## Validation and lifecycle

Uploads are nonempty and at most 16 MiB. Parsed STEP models are limited to 250000
entities, hierarchies to 256 occurrences and 32 levels, and selected geometry to 128
valid positive-volume solids within ±10000 mm. Free surfaces, wires and points are
rejected rather than silently omitted from the selected result. Native transfer failures
reject partial imports; native transfer warnings are counted explicitly. Native work
uses the existing 120-second worker timeout and qualified meshing settings.

Before XDE transfer, `STEPConstruct_ExternRefs` inspects the parsed model and rejects
external references. The native reader must never resolve an unmanaged dependency.
Multi-file STEP packages require a future explicit managed dependency contract.

Malformed/base64-invalid files, unsupported geometry and missing component paths return
`invalid_input`; excessive upload size returns `resource_limit`; worker failures return
`backend_failure`. Artifact lookup enforces workspace isolation. Failures publish no
accepted revision/artifacts and can retry with the same request key. Operation history
stores managed source references instead of base64 payloads, preserving parameter
references in component paths for replay. Batches use the existing registry and atomic
publication path; no new import framework or dependency is introduced.

## Acceptance

Real-library tests generate independent STEP fixtures through the locked native writer:

1. Nested rotated/transformed assemblies and repeated parts preserve occurrence and
   Unicode names, definition sharing, world bounds and analytic volume.
2. Millimeter, meter and inch files declare distinct native units and normalize to the
   same millimeter dimensions. Y-up component selection composes ancestor transforms.
3. Retained source bytes round-trip exactly; STEP/GLB artifacts are retrievable and
   source revisions remain immutable. Managed-source reimport works.
4. Imported geometry supports downstream CAD edits and an atomic drilled-hole batch
   with independently calculated volume. Parameter edits replay component selection
   from the original managed source.
5. Malformed payloads, absent components, external references, free geometry, excessive
   extents and cross-workspace references fail without publication. A failed native
   invocation can retry successfully with the same request key.

The required macOS OpenCASCADE CI job runs `tests/test_cad_import.py` against its locked
worker. No new native dependencies or system Python installation is required.
