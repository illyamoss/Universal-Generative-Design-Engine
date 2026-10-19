# 04 — Engineering inspection and viewer contract

Status: implementation contract v17. The Three.js viewer displays current or explicitly previewed historical geometry with complete-scene loading, runtime response validation and resource cleanup. Hover outlines identify whole revision-owned objects. X-ray is toggled by the `X` shortcut and has no on-screen control. A compact revision-history tree previews immutable revisions and can move the main pointer through the existing compare-and-swap promotion operation. Revision-pinned PyVista sections/snapshots and engineering inspection operations follow [25](25-engineering-inspection.md). Solved-field PyVista snapshots and colored GLB result surfaces remain available through the API. The browser uses a minimal project shell with a shared floating navigation sidebar and contextual selection card. It loads a workspace from the URL fragment and keeps a small revision/status label. Depends on [01](01-design-document.md), [02](02-operation-contracts.md) and [03](03-geometry-backends.md).

The Model browser, part selection and per-object appearance follow [37](37-project-structure-and-context.md). Project is the displayed name of a workspace. A viewer opens empty designs and group-only documents before geometry exists. Model navigation remains separate from the revision-history tree.

## Technical presentation

Three.js/WebGL2 loads derived GLB through GLTFLoader and uses OrbitControls. The preview displays complete engineering parts and assemblies, frames their bounds, and supports pointer orbit, pan and zoom. PyVista/VTK supplies technical snapshots, sections and analysis-field visualization through established library APIs. Do not implement a renderer or replace numerical inspection with screenshots.

The browser scene fills the window beneath transparent controls. Borderless glass panels and buttons use restrained translucent surfaces, backdrop blur, soft shadows and visible keyboard focus. The background is exactly RGB (237,237,237) in light mode and (26,26,26) in dark mode. Theme follows `prefers-color-scheme`, including changes while the page is open; there is no theme toggle or persisted user override. The grid is removed completely. There is no ground plane or shadow beneath the model; environment reflections and softbox lighting remain rasterized WebGL effects. Transparent renderer output preserves exact CSS background colours through the tone-mapped pipeline.

Two-finger trackpad scrolling orbits; Shift + two-finger scrolling pans. Pinch or Alt + scroll zooms. Conventional line/page mouse-wheel input retains zoom. Browsers cannot distinguish every pixel-scrolling mouse from a trackpad, so pixel-wheel input consistently follows the trackpad mapping. The gesture adapter routes deltas to the public Three.js OrbitControls keyboard channel; it does not implement camera orbit/pan algorithms or access private control methods. Mouse drag/MMB orbit, Shift+MMB/right-drag pan and F-to-frame remain available. Panel scrolling is unaffected. `X` toggles X-ray outside text-entry controls without an X-ray button. Selection outline colours and thickness remain unchanged. Project selection, naming, revision history and MCP context preserve their existing contracts.

The viewer checks the active workspace revision at a short interval and atomically replaces the displayed scene when the main revision changes. It retains the prior complete scene while the new revision loads, ignores stale responses, and releases obsolete GPU resources. When following main, it updates automatically. When previewing an older revision, a main-pointer change updates the history/status but does not replace the selected historical scene. A revision refresh in the same workspace preserves the camera position and orbit target exactly; only loading a workspace for the first time or switching workspaces frames the design automatically. Clipping planes may be adjusted to keep the refreshed scene visible without changing the camera pose. Viewer default finishes replace generated neutral GLB materials; explicitly authored imported GLB materials remain intact. A viewer finish is presentation only and does not assert physical material properties.

The History control opens a revision tree built from `GET /api/workspaces/{workspace_id}/revisions`. The response contains every retained revision's opaque ID, parent ID and stable creation sequence, plus named pointer heads. Selecting a revision previews its immutable scene without moving a pointer. `Make current` promotes the displayed revision to `main` through the existing idempotent `revision.promote` operation, using the latest observed main revision as the expected value. A concurrent move returns a conflict and never silently overwrites the pointer. Revisions no longer reachable from current heads remain visible because history lists retained records, not only pointer ancestry. The active revision and main head are shown separately when they differ.

Hovering a model surface identifies the containing revision-owned object by its stable object ID, outlines the full part and shows its display label. Pointer movement during camera gestures clears hover; losing the pointer clears the highlight. The viewer does not infer durable face or feature selection from mesh triangles.

Native CAD, mesh and field artifacts remain authoritative. Preview conversions declare tolerances, units, coordinate conventions and losses. Formal GLB interchange uses meters and Y-up; the internal viewer transport follows its explicitly declared engine convention. Appearance materials do not imply physical properties.

Snapshots record source revision, absolute camera, resolution, conversion tolerances and backend version. Return MCP image content with the same revision metadata. Qualify the actual offscreen rendering backend; missing graphics support fails explicitly. Asynchronous scene loads must never replace a newer selection with stale results.

Engineering result artifacts identify scalar/vector quantity, units, selected component, visible field range, analysis execution and source revision. Native result mapping uses qualified VTK facilities and GLB writing uses Trimesh. Missing, invalid and stale results remain errors and never appear as low values. The view-only browser does not request or display result overlays; technical results remain available through inspection artifacts.

## Acceptance

- **V1:** display all parts of a mixed engineering scene with correct transforms and explicit unit conversions.
- **V2:** pointer orbit, pan and zoom preserve authoritative geometry and revision identity; camera framing fits complete scenes at desktop and narrow viewport sizes.
- **V3:** section and snapshot artifacts identify their source revision and conversion tolerances; empty sections are explicit.
- **V4:** failed/stale asynchronous loads preserve the current displayed scene and release obsolete rendering resources.
- **V5:** technical screenshots agree with independent bounds, clearance and section measurements within declared tolerances.
- **V6:** result artifacts reopen as GLB with known field ranges, nonconstant colors, matching geometry bounds and stale-revision rejection. Technical inspection exposes quantity/component/unit/range without changing the design.
- **V7:** the full-scene viewer fills desktop and mobile viewports with small Model, History and Simulation controls and no engineering inspection panels. System-matched gray backgrounds and studio lighting preserve legibility; load and error status never obscure the model.
- **V8:** workspace names persist across reloads and can be changed in the viewer; users can create and switch workspaces. A changed main revision appears without page reload while stale asynchronous loads cannot replace a newer scene, and same-workspace refreshes preserve the camera position and orbit target.
- **V9:** hovering each visible part outlines every mesh belonging to that object and shows its label; moving between parts, empty background, camera gestures and revision replacement clears stale hover state.
- **V10:** `X` toggles X-ray without an on-screen X-ray button. Overlapping front and rear parts remain distinguishable in both themes; disabling it or replacing a revision restores the exact source materials and does not alter geometry.
- **V11:** history exposes every retained revision, its parent relationship and pointer-head names. Historical preview preserves the camera and does not move pointers; following main resumes live updates. Promotion changes `main` only with the current expected revision, and a stale-head conflict leaves both the pointer and displayed scene intact.
- **V12:** header/footer have no filled backgrounds or separator bars. Model/History open one floating right sidebar at a time; opening/closing it preserves canvas bounds and camera state. The sidebar has internal scrolling and no width slider.
- **V13 (superseded by v17):** there is no grid texture or grid geometry; the model remains visually dominant.
- **V14:** selection uses the original thin outline and original edge colors in both themes. Light-theme alpha compositing keeps the outline visible against the pale floor; dark-theme additive compositing is retained. Selection never tints part surfaces. The selection card has no border or colored accent shadow.

The current field scale uses VTK's built-in lookup table and reports its numeric range. The result artifact is derived evidence, not geometry and not a design revision.

Blender, character creation and artistic authoring are outside the industrial engineering scope.

## Minimal project shell and selection card (v10)

The canvas fills the window. The project header and status footer float transparently above it with no filled backgrounds or separator bars. Model and History share one optional right floating sidebar; opening either closes the other. The sidebar overlays the canvas without changing its bounds, renderer size, camera aspect, position, or orbit target. It has a fixed, responsive width and a bounded height with internal scrolling; there is no width slider. The last open navigation view persists locally. Narrow layouts keep the sidebar on the right and suppress the selection card while it is open; selecting a part closes the sidebar.

The searchable assembly tree contains names, appearance swatches, hierarchy and temporary visibility. Selection synchronizes scene outlines, tree state and revision-pinned MCP focus. Arrow Up/Down and Home/End navigate tree rows. A bottom-right selection card above the keyboard-help control replaces the former focus pill and embedded model-tree inspector. It shows name, ancestry, preview axis-aligned overall dimensions in millimeters, shared-definition scope and MCP focus state. Multiple selection shows names and count. Details remain collapsed until requested and contain existing feature/parameter evidence. Descriptions are shown only if supplied by the part contract; no material or purpose is inferred from appearance. Historical selection is explicitly labeled and pinned to its source revision. The card is width/height constrained and scrolls internally.

`C` toggles isolation of the selected object IDs. Isolation captures its own ID set, so clearing selection with Escape leaves isolation intact; C restores the previous manual visibility state even with no active selection. Empty-selection C is otherwise a no-op. Show all clears both temporary isolation and manual hiding. Isolation is local presentation state, never a design mutation. Same-workspace live updates retain surviving selection and isolation identities. An always-available compact isolation indicator restores visibility on click. `F` frames selected visible geometry or all visible geometry; card clearance adds framing margin. `X` retains its existing shortcut behavior. `P` toggles presentation mode; standard Tab/Shift+Tab focus navigation remains available. Viewer shortcuts ignore editable inputs and modified/repeated key presses. Mouse/keyboard guidance is disclosed through a small help control rather than a permanent instruction footer.

Acceptance: one sidebar maximum; opening it leaves canvas bounds and camera unchanged; selecting a part displays the compact card with unit-bearing dimensions; expanded details do not expand the tree; multi-selection, selection clearing, isolation and prior visibility restoration work independently; C typed into search does not isolate; selecting on narrow screens dismisses navigation; historical and live focus retain revision identity. Existing camera/live-update and scene-resource contracts remain applicable.

Prior v9 verification: eleven viewer unit tests and eight targeted Chromium scenarios passed across focused runs, covering project selection/live refresh, appearance/visibility, historical naming, empty projects, isolation/multiple selection, narrow layout, revision promotion and theme/orbit behavior. TypeScript, ESLint, Prettier and production build passed. Software-WebGL orbit verification awaits before/after captures directly because a capture can exceed the polling assertion deadline. The existing large-bundle build warning remains. The full browser suite, optional native CAD browser fixtures and backend/native solver suites were not rerun for this viewer-only change.


Earlier verification also recorded a complete 15 scenario Chromium suite, two optional native CAD browser fixtures skipped locally, and successful Python/TypeScript checks and production build. Those results predate this v10 layout refinement. Automated checks were not rerun for v10.


## Historical light-theme grid contrast (v13, superseded by v17)

Increase contrast between the light floor and its minor/major grid lines. Keep the light background and floor closely matched, use stronger neutral gray lines, and retain a stronger major line every fifth interval. Dark-theme colors and lighting stay unchanged.

## Selection outline visibility (v16)

Keep the original outline thickness (1.5), strength (3), visible-edge color (#3d7cad) and hidden-edge color (#8bb4d3). Use normal alpha blending for the light-theme outline instead of additive blending, which washes out against a light background. Retain additive blending for dark theme. Do not tint or replace part materials for selection. The selection card uses its neutral floating shadow without a border or colored inset accent.

Interactive simulation fields, live provisional output and motion playback follow [39](39-simulation-viewer.md).

## Glass interface and system navigation (v17)

Trackpad orbit and Shift-pan both invert horizontal and vertical scroll direction. Pinch and mouse-wheel zoom retain their existing direction.

Acceptance: system light/dark changes update the interface and rendering without a reload or camera reset; old stored theme preferences have no effect; no theme button remains. Background pixels match the declared RGB values. Borderless panels float without resizing the viewport. Two-finger wheel input changes orbit while preserving target and radius; Shift-wheel translates the target without changing radius; pinch still zooms. Gesture handlers and media-query listeners are disposed with the viewer.

## Floating cards and dismissal (v18)

Model, History and Simulation share the same text size, weight, hover and expanded-state treatment. The Studio preview status has no leading dot. The selection card aligns to the right edge above the keyboard-help control on desktop and narrow layouts.

The keyboard-help `?` control and its popover use the same restrained, borderless glass treatment as the project, model, history, simulation and selection cards. Clicking outside a floating card closes it; clicking inside preserves it. The selected object remains selected when its information card is dismissed. Selecting geometry in the canvas or a part row in the model tree keeps the updated selection card visible.

Outside dismissal runs after the clicked control's own handler, so the first click still activates buttons and switches or toggles panels. Model, History and Simulation remain mutually exclusive; ARIA expanded state and persisted navigation state follow the visible panel. Programmatic panel changes update state directly and do not synthesize nested button clicks.

Acceptance: the `?` control and help popover have translucent blurred surfaces in both themes. A single click opens and closes each panel, and a single click on a different panel switches to it while closing the prior panel. Clicking within a card does not dismiss it; clicking outside dismisses the card without swallowing the click action. Dismissing the selected-part card leaves the scene selection and MCP focus intact; clicking a part in the scene or model tree displays its card again.

## X-ray depth selection

In X-ray mode, repeated clicks within four CSS pixels cycle through distinct visible
parts intersected by Three.js raycasting, ordered from front to back, then wrap. Multiple
triangle hits on one part count once. Hidden parts are excluded. Changing camera pose,
revision, hit stack or X-ray mode resets cycling; drags do not select. Shift-click retains
existing additive selection behavior. Normal mode selects the frontmost part only.
Acceptance: an enclosed part is reachable through its enclosing part in X-ray mode;
repeated normal-mode clicks always select the outer part.
