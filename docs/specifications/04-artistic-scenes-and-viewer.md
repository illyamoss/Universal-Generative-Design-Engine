# 04 — Artistic scenes, Blender and viewer contract

Status: implementation contract v1; a Three.js viewer displays all current geometry objects with complete-scene loading, runtime response validation, and resource cleanup verified by viewer logic and Chromium tests. Revision-pinned PyVista sections/snapshots and viewer isolation, opacity, clipping and camera controls follow [25](25-engineering-inspection.md). Blender artistic authoring, animation and engineering field overlays remain unimplemented. Depends on specs [01](01-design-document.md), [02](02-operation-contracts.md), and [03](03-geometry-backends.md). Blender owns artistic authoring and final rendering; Three.js owns interactive preview; PyVista/VTK owns engineering snapshots and field display.

## Blender worker

Use Blender's Python data API and native modifiers, Geometry Nodes, sculpting, materials, UV tools, armatures, shape keys and render engines. Do not implement replacement sculpting, retopology, rigging, texture, or rendering algorithms. Blender runs as a pinned, isolated worker with its own qualified runtime. Use background mode where the required API works there; operations requiring a UI context declare that requirement and are not reported headless-capable without a real test. Disable embedded scripts from imported assets.

The workspace revision points to an editable `.blend` artifact and all dependencies. Mutations load the source artifact into staging, perform the requested registered actions, validate it and publish a new artifact only with the revision transaction. Preserve editable topology, modifiers, object/collection hierarchy, UVs, textures, rigs, shape keys and animation when the operation supports them. A conversion that applies modifiers, changes topology or drops unsupported data reports exactly what changed; never silently replace the editable source.

Registered artistic actions initially cover scene/object creation, Blender asset and reference-image import, transforms, mesh/curve edits supported by its API, subdivision/deformation, qualified sculpt actions, materials/textures, lights/cameras, hair, armature/pose/shape-key actions, animation clips, and still/animation render. The operation registry declares prerequisites; no blanket promise that every brush or modifier works through background scripting.

Reference images are managed artifacts with provenance and explicit view labels (front/side/etc.) where supplied. They guide visual creation; automatic likeness or image-to-3D reconstruction is not presumed. A human-review criterion can compare rendered views against references.

## Viewer and interchange

The minimal Three.js/WebGL2 viewer loads GLB through GLTFLoader and uses OrbitControls. It displays objects/assemblies, framing, selection, supported materials/textures, supported skinning/morph targets/animation playback, and engineering field overlays. Loading and error feedback, playback controls when clips exist, and a legend are allowed; avoid unrelated UI framework or asset editor.

GLB conversion preserves supported transforms, hierarchy, textures, materials, skinning, morph targets and animation. Export reports unsupported features and losses in structured metadata. Keep `.blend` as editable authority; the GLB is a derived presentation artifact. Compare browser preview with Blender render for geometry/camera intent, but do not require identical lighting/shading.

Blender creates final stills and animation renders from a revision, recording camera, frame(s), render engine, resolution, color management and backend version. PyVista/VTK renders canonical engineering scenes and result fields; it does not replace Blender's artistic renderer. Both return images as MCP image content with matching revision/camera metadata. Viewers and snapshots pin a revision so asynchronous loads cannot replace a newer selection with stale content.

## Acceptance

- **V1:** open, edit and reopen a Blender asset with textures and linked dependencies intact; missing dependencies fail visibly.
- **V2:** create/revise a stylized face and character, preserve the rig, demonstrate a facial expression, pose and short clip, then play the supported exported clip in Three.js.
- **V3:** compose a mechanical component and an organic character/prop in a lit scene; render and package it with dependencies.
- **V4:** image, GLB and viewer all identify the same source revision; stale asynchronous results cannot overwrite current selection.
- **V5:** round-trip unsupported GLB features yield an explicit loss report; native Blender source remains intact.
- **V6:** inspect face/character from multiple views against supplied references. File validity and successful tool execution do not alone prove acceptable likeness.

Pin Blender and its bundled Python/API version after checking other native-worker requirements. Qualify scripts and required operations in that exact worker image. Do not install application dependencies into Blender's Python by mutating the user's/system environment.
