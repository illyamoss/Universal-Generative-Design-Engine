import * as THREE from "three";
import { trackpadNavigation } from "./navigation";
import { SimulationViewer } from "./simulation";
import { ProjectBrowser, parseModelTree } from "./project";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import {
  disposeObject,
  loadPreviews,
  previewPartForIntersection,
  revisionHistory as parseRevisionHistory,
  revisionPreviews,
  workspaceRevision,
  XRayMode,
  type RevisionHistory,
} from "./scene";
import { applyDefaultFinish, Studio } from "./studio";
import "./style.css";

const app = document.querySelector<HTMLElement>("#app");
if (!app) throw new Error("Viewer root is missing");
app.innerHTML = `<div id="viewport"><canvas id="canvas" aria-label="Interactive design preview"></canvas></div>
  <header><div class="identity"><div class="workspace-switcher">
    <button id="workspace-trigger" class="workspace-trigger" type="button" aria-haspopup="true" aria-expanded="false">
      <span class="workspace-label">PROJECT</span><span id="workspace-name">Loading projects…</span>
      <svg viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4"/></svg>
    </button>
    <div id="workspace-menu" class="workspace-menu" hidden>
      <div class="menu-heading"><span>Your projects</span><button id="new-workspace" type="button">New</button></div>
      <div id="workspace-list" class="workspace-list"></div>
      <form id="create-form" class="rename-form create-form" hidden><input id="create-input" maxlength="80" aria-label="New project name" placeholder="New project"><button type="submit">Create</button></form>
      <form id="rename-form" class="rename-form"><input id="rename-input" maxlength="80" aria-label="Project name" placeholder="Project name"><button type="submit">Save name</button></form>
    </div>
  </div><div id="status" role="status">Open a workspace URL to preview its design.</div></div>
  <div class="header-actions"><button id="history-trigger" type="button" aria-haspopup="true" aria-expanded="false" aria-controls="history-panel">History</button>
</div></header>
  <aside id="history-panel" class="history-panel" aria-label="Version history" hidden>
    <div class="history-header"><div><span class="workspace-label">PROJECT</span><h2>Version history</h2></div>
      <button id="history-close" class="icon-button" type="button" aria-label="Close version history">×</button></div>
    <div id="history-summary" class="history-summary">Loading revision history…</div>
    <ol id="history-tree" class="history-tree" role="tree"></ol>
    <div class="history-actions"><button id="follow-main" type="button">View main</button>
      <button id="make-current" type="button" hidden>Make current</button></div>
    <div id="history-message" class="history-message" role="status"></div>
  </aside>
  <div id="hover-label" role="tooltip" hidden></div>
  <footer><div id="render-state" aria-live="off">Studio preview</div><details id="shortcut-help"><summary aria-label="Keyboard and mouse help">?</summary><div id="hint">C isolate / restore · X X-ray · F frame · Esc clear selection · P presentation<br>Two-finger scroll / drag / MMB orbit · Shift+two fingers / Shift+MMB pan · Pinch / Alt+scroll zoom · Shift-click multi-select</div></details></footer>`;
const status = document.querySelector<HTMLElement>("#status")!;
const canvas = document.querySelector<HTMLCanvasElement>("#canvas")!;
const historyTrigger = document.querySelector<HTMLButtonElement>("#history-trigger")!;
const historyPanel = document.querySelector<HTMLElement>("#history-panel")!;
const historyClose = document.querySelector<HTMLButtonElement>("#history-close")!;
const historySummary = document.querySelector<HTMLElement>("#history-summary")!;
const historyTree = document.querySelector<HTMLOListElement>("#history-tree")!;
const historyMessage = document.querySelector<HTMLElement>("#history-message")!;
const followMainButton = document.querySelector<HTMLButtonElement>("#follow-main")!;
const makeCurrentButton = document.querySelector<HTMLButtonElement>("#make-current")!;
const hoverLabel = document.querySelector<HTMLElement>("#hover-label")!;
const renderState = document.querySelector<HTMLElement>("#render-state")!;
const shortcutHelp = document.querySelector<HTMLDetailsElement>("#shortcut-help")!;
const workspaceTrigger = document.querySelector<HTMLButtonElement>("#workspace-trigger")!;
const workspaceMenu = document.querySelector<HTMLDivElement>("#workspace-menu")!;
const workspaceName = document.querySelector<HTMLElement>("#workspace-name")!;
const workspaceList = document.querySelector<HTMLElement>("#workspace-list")!;
const renameForm = document.querySelector<HTMLFormElement>("#rename-form")!;
const renameInput = document.querySelector<HTMLInputElement>("#rename-input")!;
const newWorkspaceButton = document.querySelector<HTMLButtonElement>("#new-workspace")!;
const createForm = document.querySelector<HTMLFormElement>("#create-form")!;
const createInput = document.querySelector<HTMLInputElement>("#create-input")!;

const renderer = new THREE.WebGLRenderer({
  canvas,
  alpha: true,
  antialias: true,
  powerPreference: "high-performance",
});
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.localClippingEnabled = true;
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(38, 1, 0.001, 1000);
camera.position.set(0.05, -0.05, 0.05);
camera.up.set(0, 0, 1);
const studio = new Studio(
  renderer,
  scene,
  camera,
  document.querySelector<HTMLElement>("#render-state")!,
);
const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");
function applySystemTheme(): void {
  const theme = systemTheme.matches ? "dark" : "light";
  document.documentElement.dataset.theme = theme;
  studio.setTheme(theme);
}
applySystemTheme();
systemTheme.addEventListener("change", applySystemTheme);
const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;
controls.dampingFactor = 0.1;
controls.rotateSpeed = 0.65;
controls.panSpeed = 0.8;
controls.zoomSpeed = 0.8;
controls.zoomToCursor = true;
controls.screenSpacePanning = true;
controls.mouseButtons.MIDDLE = THREE.MOUSE.ROTATE;
const disposeTrackpad = trackpadNavigation(canvas, controls);
canvas.tabIndex = 0;
const hint = document.querySelector<HTMLElement>("#hint")!;
hint.setAttribute("aria-label", "Hover to identify · X toggles X-ray · F frames the model");
let frameDesign: (() => void) | undefined;
let xrayEnabled = false;
let cameraGesturing = false;
let hoveredPart: THREE.Object3D | null = null;
const raycaster = new THREE.Raycaster();
const pointer = new THREE.Vector2();
const xrayMode = new XRayMode();
canvas.dataset.xray = "false";
let model: THREE.Object3D | null = null;
let activeWorkspaceId = "";
let activeRevision = "";
let mainRevision = "";
let followingMain = true;
let historyData: RevisionHistory | null = null;
const selectedParts = new Set<THREE.Object3D>();
const browser = new ProjectBrowser(
  (ids) => {
    selectedParts.clear();
    for (const part of model?.children ?? []) if (ids.has(part.name)) selectedParts.add(part);
    studio.highlight([...selectedParts]);
    canvas.dataset.selectedObjects = [...ids].join(",");
  },
  (hidden, isolated, ids) => {
    for (const part of model?.children ?? [])
      part.visible = !hidden.has(part.name) && (!isolated || ids.has(part.name));
    canvas.dataset.isolated = String(isolated);
    canvas.dataset.visibleObjects = (model?.children ?? [])
      .filter((part) => part.visible)
      .map((part) => part.name)
      .join(",");
    setHoveredPart(null);
  },
  (id) => {
    const part = model?.children.find((part) => part.name === id);
    if (!part) return null;
    const size = new THREE.Box3()
      .setFromObject(part)
      .getSize(new THREE.Vector3())
      .multiplyScalar(1000);
    return `${[size.x, size.y, size.z].map((value) => new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value)).join(" × ")} mm · overall`;
  },
);
let clickStart: { x: number; y: number; button: number } | null = null;
let depthPick: { x: number; y: number; signature: string; index: number } | null = null;
canvas.addEventListener("pointerdown", (event) => {
  clickStart = { x: event.clientX, y: event.clientY, button: event.button };
});
canvas.addEventListener("pointerup", (event) => {
  if (
    !clickStart ||
    clickStart.button !== 0 ||
    Math.hypot(event.clientX - clickStart.x, event.clientY - clickStart.y) > 4
  ) {
    clickStart = null;
    depthPick = null;
    return;
  }
  clickStart = null;
  if (!model) return;
  const bounds = canvas.getBoundingClientRect();
  pointer.set(
    ((event.clientX - bounds.left) / bounds.width) * 2 - 1,
    -((event.clientY - bounds.top) / bounds.height) * 2 + 1,
  );
  raycaster.setFromCamera(pointer, camera);
  const parts: THREE.Object3D[] = [];
  for (const hit of raycaster.intersectObject(model, true)) {
    const candidate = previewPartForIntersection(hit, model);
    if (candidate?.visible && !parts.includes(candidate)) parts.push(candidate);
  }
  let index = 0;
  if (xrayEnabled && parts.length) {
    const signature = JSON.stringify([
      activeWorkspaceId,
      activeRevision,
      // Ignore stationary OrbitControls roundoff (position precision: 10 nm).
      camera.position.toArray().map((value) => value.toFixed(8)),
      camera.quaternion.toArray().map((value) => value.toFixed(8)),
      parts.map((part) => part.name),
    ]);
    if (
      depthPick?.signature === signature &&
      Math.hypot(event.clientX - depthPick.x, event.clientY - depthPick.y) <= 4
    )
      index = (depthPick.index + 1) % parts.length;
    depthPick = { x: event.clientX, y: event.clientY, signature, index };
  } else depthPick = null;
  const part = parts[index] ?? null;
  browser.select(part?.name ?? null, event.shiftKey);
  if (xrayEnabled) setHoveredPart(part, event);
});
let historyGeneration = 0;
let pointerGeneration = 0;
function setHoveredPart(part: THREE.Object3D | null, event?: PointerEvent): void {
  if (part === hoveredPart) {
    if (part && event) {
      hoverLabel.style.left = `${event.clientX + 14}px`;
      hoverLabel.style.top = `${event.clientY + 14}px`;
    }
    return;
  }
  hoveredPart = part;
  studio.highlight([...selectedParts, ...(part ? [part] : [])]);
  if (!part || !model) {
    hoverLabel.hidden = true;
    canvas.removeAttribute("data-hovered-object");
    return;
  }
  const objectId = part.name;
  const label = part.userData.previewLabel;
  hoverLabel.textContent = typeof label === "string" && label !== objectId ? label : objectId;
  hoverLabel.hidden = false;
  canvas.dataset.hoveredObject = objectId;
  if (event) {
    hoverLabel.style.left = `${event.clientX + 14}px`;
    hoverLabel.style.top = `${event.clientY + 14}px`;
  }
}
function updateHover(event: PointerEvent): void {
  if (!model || cameraGesturing || historyPanel.contains(event.target as Node)) return;
  const bounds = canvas.getBoundingClientRect();
  pointer.set(
    ((event.clientX - bounds.left) / bounds.width) * 2 - 1,
    -((event.clientY - bounds.top) / bounds.height) * 2 + 1,
  );
  raycaster.setFromCamera(pointer, camera);
  const hit = raycaster
    .intersectObject(model, true)
    .find((entry) => previewPartForIntersection(entry, model!)?.visible);
  setHoveredPart(hit ? previewPartForIntersection(hit, model) : null, event);
}
canvas.addEventListener("pointermove", updateHover);
canvas.addEventListener("pointerleave", () => setHoveredPart(null));
controls.addEventListener("start", () => {
  cameraGesturing = true;
  setHoveredPart(null);
});
controls.addEventListener("end", () => {
  cameraGesturing = false;
});
canvas.addEventListener("pointerdown", () => canvas.focus());
controls.addEventListener("change", () => {
  studio.cameraChanged();
  canvas.dataset.cameraPosition = camera.position.toArray().join(",");
  canvas.dataset.cameraTarget = controls.target.toArray().join(",");
});
function isTextEntry(target: EventTarget | null): boolean {
  return (
    target instanceof HTMLElement &&
    (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))
  );
}
function handleViewerShortcut(event: KeyboardEvent): void {
  if (isTextEntry(event.target) || event.altKey || event.ctrlKey || event.metaKey || event.repeat)
    return;
  if (event.code === "Escape") {
    browser.select(null);
    setHoveredPart(null);
  }
  if (event.code === "KeyC") {
    event.preventDefault();
    browser.toggleIsolation();
  } else if (event.code === "KeyP") {
    event.preventDefault();
    app!.classList.toggle("presentation");
  } else if (event.code === "KeyF") {
    event.preventDefault();
    frameDesign?.();
  } else if (event.code === "KeyX") {
    event.preventDefault();
    xrayEnabled = !xrayEnabled;
    depthPick = null;
    xrayMode.setEnabled(xrayEnabled);
    canvas.dataset.xray = String(xrayEnabled);
    canvas.setAttribute(
      "aria-label",
      `Interactive design preview. X-ray ${xrayEnabled ? "on" : "off"}. Press X to toggle.`,
    );
    renderState.textContent = xrayEnabled ? "X-ray · on" : "Studio preview";
  }
}
window.addEventListener("keydown", handleViewerShortcut);
const loader = new GLTFLoader();
let generation = 0;
let pending: AbortController | undefined;
let displayed = "";
let frame = 0;
let polling = false;
interface WorkspaceSummary {
  workspace_id: string;
  name: string;
  main_revision: string;
}

function toggleWorkspaceMenu(force?: boolean): void {
  const open = force ?? workspaceMenu.hidden;
  workspaceMenu.hidden = !open;
  workspaceTrigger.setAttribute("aria-expanded", String(open));
}

function showWorkspaceName(name: string): void {
  workspaceName.textContent = name;
  renameInput.value = name;
}

async function refreshWorkspaceList(): Promise<void> {
  const response = await fetch("/api/workspaces");
  if (!response.ok) throw new Error("Workspace list could not be loaded");
  const value: unknown = await response.json();
  if (!Array.isArray(value)) throw new Error("Workspace list response is invalid");
  const workspaces = value.filter(
    (item): item is WorkspaceSummary =>
      typeof item === "object" &&
      item !== null &&
      typeof (item as WorkspaceSummary).workspace_id === "string" &&
      typeof (item as WorkspaceSummary).name === "string" &&
      typeof (item as WorkspaceSummary).main_revision === "string",
  );
  workspaceList.replaceChildren();
  for (const workspace of workspaces) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "workspace-option";
    button.setAttribute("role", "menuitem");
    button.setAttribute("aria-current", String(workspace.workspace_id === activeWorkspaceId));
    button.innerHTML =
      '<span class="workspace-dot"></span><span class="workspace-option-name"></span><span class="workspace-option-revision"></span>';
    button.querySelector<HTMLElement>(".workspace-option-name")!.textContent = workspace.name;
    button.querySelector<HTMLElement>(".workspace-option-revision")!.textContent =
      workspace.main_revision.slice(-6);
    button.addEventListener("click", () => {
      window.location.hash = workspace.workspace_id;
      toggleWorkspaceMenu(false);
    });
    workspaceList.append(button);
  }
}

function shortRevision(revisionId: string): string {
  return revisionId.slice(-8);
}

function renderRevisionHistory(): void {
  const history = historyData;
  if (!history) return;
  const pointerNames = new Map<string, string[]>();
  for (const [name, revisionId] of Object.entries(history.pointers)) {
    const names = pointerNames.get(revisionId) ?? [];
    names.push(name);
    pointerNames.set(revisionId, names);
  }
  const depthByRevision = new Map<string, number>();
  for (const revision of history.revisions) {
    const parentDepth = revision.parent_id ? depthByRevision.get(revision.parent_id) : undefined;
    depthByRevision.set(revision.revision_id, parentDepth === undefined ? 0 : parentDepth + 1);
  }

  historyTree.replaceChildren();
  for (const revision of history.revisions) {
    const item = document.createElement("li");
    item.setAttribute("role", "none");
    item.style.marginLeft = `${Math.min(depthByRevision.get(revision.revision_id) ?? 0, 8) * 14}px`;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "revision-node";
    button.setAttribute("role", "treeitem");
    button.dataset.revisionId = revision.revision_id;
    button.setAttribute("aria-level", String((depthByRevision.get(revision.revision_id) ?? 0) + 1));
    button.setAttribute("aria-selected", String(revision.revision_id === activeRevision));
    if (revision.revision_id === activeRevision) button.setAttribute("aria-current", "page");
    button.title = revision.revision_id;

    const marker = document.createElement("span");
    marker.className = "revision-marker";
    marker.setAttribute("aria-hidden", "true");
    const title = document.createElement("span");
    title.className = "revision-title";
    title.textContent = `Revision ${revision.sequence}`;
    const id = document.createElement("span");
    id.className = "revision-id";
    id.textContent = shortRevision(revision.revision_id);
    const heads = document.createElement("span");
    heads.className = "revision-heads";
    for (const name of pointerNames.get(revision.revision_id) ?? []) {
      const badge = document.createElement("span");
      badge.className = name === "main" ? "pointer-badge main-pointer" : "pointer-badge";
      badge.textContent = name;
      heads.append(badge);
    }
    const text = document.createElement("span");
    text.className = "revision-text";
    text.append(title, id);
    button.append(marker, text, heads);
    button.addEventListener("click", () => {
      followingMain = revision.revision_id === mainRevision;
      historyMessage.textContent = followingMain
        ? "Following the main revision."
        : `Previewing revision ${shortRevision(revision.revision_id)}.`;
      if (revision.revision_id === activeRevision) {
        renderRevisionHistory();
        return;
      }
      void openWorkspace(activeWorkspaceId, revision.revision_id);
    });
    item.append(button);
    historyTree.append(item);
  }

  historySummary.textContent = `${history.revisions.length} revisions · main ${shortRevision(history.pointers.main!)}`;
  followMainButton.disabled = followingMain && activeRevision === mainRevision;
  makeCurrentButton.hidden = !activeRevision || activeRevision === mainRevision;
  makeCurrentButton.disabled = !activeRevision || activeRevision === mainRevision;
}

async function refreshRevisionHistory(): Promise<void> {
  const workspaceId = activeWorkspaceId;
  if (!workspaceId) return;
  const requestGeneration = ++historyGeneration;
  historySummary.textContent = "Loading revision history…";
  historyMessage.textContent = "";
  try {
    const response = await fetch(`/api/workspaces/${encodeURIComponent(workspaceId)}/revisions`);
    if (!response.ok) throw new Error("Revision history could not be loaded");
    const history = parseRevisionHistory(await response.json(), workspaceId);
    if (requestGeneration !== historyGeneration || workspaceId !== activeWorkspaceId) return;
    historyData = history;
    mainRevision = history.pointers.main!;
    renderRevisionHistory();
  } catch (error) {
    if (requestGeneration !== historyGeneration) return;
    historySummary.textContent = "Revision history is unavailable.";
    historyMessage.textContent = error instanceof Error ? error.message : "Could not load history.";
  }
}

function setHistoryOpen(open: boolean): void {
  if (open) {
    const simulation = document.querySelector<HTMLElement>("#simulation-panel");
    if (simulation) simulation.hidden = true;
    document.querySelector("#simulation-trigger")?.setAttribute("aria-expanded", "false");
  }
  if (open) browser.setOpen(false);
  historyPanel.hidden = !open;
  app!.classList.toggle("sidebar-open", open);
  historyTrigger.setAttribute("aria-expanded", String(open));
  try {
    localStorage.setItem("ugde-navigation", open ? "history" : "closed");
  } catch (error) {
    console.debug("Navigation preference unavailable", error);
  }
  if (open) void refreshRevisionHistory();
}

async function makeDisplayedRevisionCurrent(): Promise<void> {
  const workspaceId = activeWorkspaceId;
  const revisionId = activeRevision;
  if (!workspaceId || !revisionId || revisionId === mainRevision) return;
  makeCurrentButton.disabled = true;
  historyMessage.textContent = "Updating the main revision…";
  try {
    const workspaceResponse = await fetch(`/api/workspaces/${encodeURIComponent(workspaceId)}`);
    if (!workspaceResponse.ok) throw new Error("Workspace could not be refreshed");
    const currentMain = workspaceRevision(await workspaceResponse.json(), workspaceId);
    const response = await fetch("/api/execute", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        workspace_id: workspaceId,
        source_revision: currentMain,
        target_pointer: "main",
        expected_revision: currentMain,
        idempotency_key: `viewer-promote-${crypto.randomUUID()}`,
        operations: [
          {
            id: "promote",
            name: "revision.promote",
            version: 1,
            arguments: { revision_id: revisionId },
          },
        ],
      }),
    });
    if (!response.ok) {
      const detail: unknown = await response.json().catch(() => null);
      const message =
        typeof detail === "object" && detail !== null && "detail" in detail
          ? detail.detail
          : undefined;
      throw new Error(
        typeof message === "string" ? message : "Main revision changed; refresh and retry.",
      );
    }
    pointerGeneration += 1;
    followingMain = true;
    mainRevision = revisionId;
    historyMessage.textContent = "Main revision updated.";
    await openWorkspace(workspaceId, revisionId);
    await refreshRevisionHistory();
  } catch (error) {
    historyMessage.textContent = error instanceof Error ? error.message : "Revision update failed.";
    makeCurrentButton.disabled = false;
  }
}

historyTrigger.addEventListener("click", () => setHistoryOpen(historyPanel.hidden));
historyClose.addEventListener("click", () => setHistoryOpen(false));
followMainButton.addEventListener("click", () => {
  if (!activeWorkspaceId || !mainRevision) return;
  followingMain = true;
  historyMessage.textContent = "Following the main revision.";
  void openWorkspace(activeWorkspaceId, mainRevision);
});
makeCurrentButton.addEventListener("click", () => void makeDisplayedRevisionCurrent());

workspaceTrigger.addEventListener("click", () => toggleWorkspaceMenu());
renameForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!activeWorkspaceId || !renameInput.value.trim()) return;
  const response = await fetch(`/api/workspaces/${encodeURIComponent(activeWorkspaceId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: renameInput.value.trim() }),
  });
  if (!response.ok) {
    status.textContent = "Project name could not be saved.";
    return;
  }
  const updated: unknown = await response.json();
  if (
    typeof updated === "object" &&
    updated !== null &&
    "name" in updated &&
    typeof updated.name === "string"
  )
    showWorkspaceName(updated.name);
  await refreshWorkspaceList();
  status.textContent = displayed;
});
newWorkspaceButton.addEventListener("click", () => {
  createForm.hidden = !createForm.hidden;
  if (!createForm.hidden) createInput.focus();
});
createForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const name = createInput.value.trim();
  if (!name) return;
  const response = await fetch("/api/workspaces", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ idempotency_key: crypto.randomUUID(), name }),
  });
  if (!response.ok) {
    status.textContent = "Workspace could not be created.";
    return;
  }
  const created: unknown = await response.json();
  if (
    typeof created === "object" &&
    created !== null &&
    "workspace_id" in created &&
    typeof created.workspace_id === "string"
  ) {
    window.location.hash = created.workspace_id;
    toggleWorkspaceMenu(false);
  }
  createForm.hidden = true;
  createInput.value = "";
});

function resize() {
  const width = Math.max(canvas.clientWidth, 1);
  const height = Math.max(canvas.clientHeight, 1);
  renderer.setSize(width, height, false);
  studio.resize(width, height);
  camera.aspect = width / height;
  camera.updateProjectionMatrix();
  studio.cameraChanged();
}

function hasAuthoredMaterials(value: unknown): boolean {
  if (typeof value !== "object" || value === null || !("materials" in value)) return false;
  const materials = (value as { materials?: unknown }).materials;
  if (!Array.isArray(materials) || materials.length === 0) return false;
  return materials.some((material: unknown) => {
    if (typeof material !== "object" || material === null) return true;
    const name = "name" in material && typeof material.name === "string" ? material.name : "";
    const generatedName =
      name === "" || /^material(?:_\d+)?$/i.test(name) || /^default material$/i.test(name);
    const pbr = "pbrMetallicRoughness" in material ? material.pbrMetallicRoughness : undefined;
    const factor =
      typeof pbr === "object" && pbr !== null && "baseColorFactor" in pbr
        ? pbr.baseColorFactor
        : undefined;
    const neutral =
      !Array.isArray(factor) ||
      factor.length < 3 ||
      factor
        .slice(0, 3)
        .every((channel: unknown) => typeof channel === "number" && channel >= 0.98);
    return !(generatedName && neutral);
  });
}

const viewportObserver = new ResizeObserver(resize);
viewportObserver.observe(canvas);
window.addEventListener("resize", resize);
resize();
const simulations = new SimulationViewer(scene, () => model);
document.addEventListener("click", (event) => {
  const target = event.target instanceof Element ? event.target : null;
  const path = event.composedPath().filter((item): item is Element => item instanceof Element);
  const within = (selector: string): boolean => path.some((item) => item.matches(selector));
  const keep = path.find((item) =>
    item.matches(
      "#workspace-trigger, #history-trigger, #model-trigger, #simulation-trigger, #shortcut-help, #workspace-menu, #history-panel, #model-panel, #simulation-panel, #selection-card",
    ),
  );
  const keptId = keep?.id;

  if (keptId !== "workspace-menu" && keptId !== "workspace-trigger" && !workspaceMenu.hidden)
    toggleWorkspaceMenu(false);
  if (keptId !== "history-panel" && keptId !== "history-trigger" && !historyPanel.hidden)
    setHistoryOpen(false);
  if (keptId !== "model-panel" && keptId !== "model-trigger" && browser.isOpen)
    browser.setOpen(false);
  if (keptId !== "simulation-panel" && keptId !== "simulation-trigger" && simulations.isOpen)
    simulations.setOpen(false);
  if (keptId !== "shortcut-help" && shortcutHelp.open) shortcutHelp.open = false;

  const selectingInScene = target === canvas;
  const clickedInsideCard = within(
    "#workspace-menu, #model-panel, #history-panel, #simulation-panel, #selection-card, #hint",
  );
  if (!selectingInScene && !clickedInsideCard && browser.hasVisibleCard) browser.dismissCard();
});
function animate() {
  frame = requestAnimationFrame(animate);
  controls.update();
  simulations.tick(performance.now());
  studio.render();
}
animate();

async function openWorkspace(workspaceId: string, requestedRevision?: string) {
  const preserveCamera = model !== null && activeWorkspaceId === workspaceId;
  activeWorkspaceId = workspaceId;
  const current = ++generation;
  pending?.abort();
  const controller = new AbortController();
  pending = controller;
  const signal = controller.signal;
  status.textContent = "Loading design…";
  try {
    const workspaceResponse = await fetch(`/api/workspaces/${encodeURIComponent(workspaceId)}`, {
      signal,
    });
    if (!workspaceResponse.ok) throw new Error("Workspace was not found");
    const workspace: unknown = await workspaceResponse.json();
    const currentMain = workspaceRevision(workspace, workspaceId);
    mainRevision = currentMain;
    const revisionId = requestedRevision ?? currentMain;
    if (
      typeof workspace === "object" &&
      workspace !== null &&
      "name" in workspace &&
      typeof workspace.name === "string"
    ) {
      showWorkspaceName(workspace.name);
    }
    const revisionResponse = await fetch(
      `/api/workspaces/${encodeURIComponent(workspaceId)}/revisions/${encodeURIComponent(revisionId)}`,
      { signal },
    );
    if (!revisionResponse.ok) throw new Error("Revision could not be loaded");
    const revision: unknown = await revisionResponse.json();
    const objects = revisionPreviews(revision, workspaceId, revisionId);
    const treeResponse = await fetch(
      `/api/workspaces/${encodeURIComponent(workspaceId)}/revisions/${encodeURIComponent(revisionId)}/tree?limit=128`,
      { signal },
    );
    if (!treeResponse.ok) throw new Error("Model tree could not be loaded");
    const tree = parseModelTree(await treeResponse.json(), workspaceId, revisionId);
    const partIds = new Set(tree.filter((node) => node.kind !== "assembly").map((node) => node.id));
    if (partIds.size !== objects.length || objects.some((object) => !partIds.has(object.id)))
      throw new Error("Model tree and preview objects disagree");
    const group =
      objects.length === 0
        ? new THREE.Group()
        : await loadPreviews(objects, async (artifactId) => {
            const path = `/api/workspaces/${encodeURIComponent(workspaceId)}/artifacts/${encodeURIComponent(artifactId)}`;
            const response = await fetch(path, { signal });
            if (!response.ok) throw new Error("An object preview could not be loaded");
            const gltf = await loader.parseAsync(await response.arrayBuffer(), "");
            const metadata: unknown = gltf.parser.json;
            if (!hasAuthoredMaterials(metadata)) applyDefaultFinish(gltf.scene);
            return gltf.scene;
          });
    if (current !== generation) {
      disposeObject(group);
      return;
    }
    for (const node of tree) {
      const part = group.children.find((child) => child.name === node.id);
      if (part && node.appearance) applyDefaultFinish(part, node.appearance.color);
    }
    const bounds = new THREE.Box3().setFromObject(group);
    if (bounds.isEmpty() && objects.length > 0) {
      disposeObject(group);
      throw new Error("Object previews contain no visible geometry");
    }
    if (bounds.isEmpty())
      bounds.set(new THREE.Vector3(0, 0, 0), new THREE.Vector3(0.02, 0.02, 0.02));
    group.traverse((node) => {
      if (node instanceof THREE.Mesh) node.castShadow = true;
    });
    setHoveredPart(null);
    xrayMode.setRoot(group);
    if (model) {
      model.removeFromParent();
      disposeObject(model);
    }
    model = group;
    scene.add(model);
    const center = bounds.getCenter(new THREE.Vector3());
    const radius = Math.max(bounds.getSize(new THREE.Vector3()).length(), 0.01);
    studio.stage(bounds, radius);
    frameDesign = () => {
      const selectionBounds = new THREE.Box3();
      for (const selected of selectedParts)
        if (selected.visible) selectionBounds.expandByObject(selected);
      if (selectionBounds.isEmpty())
        for (const part of model?.children ?? [])
          if (part.visible) selectionBounds.expandByObject(part);
      const resultBounds = simulations.visibleBounds();
      if (resultBounds) selectionBounds.union(resultBounds);
      const focusCenter = selectionBounds.isEmpty()
        ? center
        : selectionBounds.getCenter(new THREE.Vector3());
      const focusRadius = selectionBounds.isEmpty()
        ? radius
        : Math.max(selectionBounds.getSize(new THREE.Vector3()).length(), 0.01);
      controls.target.copy(focusCenter);
      const verticalHalfAngle = THREE.MathUtils.degToRad(camera.fov / 2);
      const horizontalHalfAngle = Math.atan(Math.tan(verticalHalfAngle) * camera.aspect);
      const card = document.querySelector<HTMLElement>("#selection-card");
      const clearance = card && !card.hidden ? 0.8 : 1;
      const distance =
        (focusRadius * 0.65) /
        (Math.sin(Math.min(verticalHalfAngle, horizontalHalfAngle)) * clearance);
      camera.position.copy(
        focusCenter.clone().add(new THREE.Vector3(1, -1, 0.8).normalize().multiplyScalar(distance)),
      );
      camera.near = radius / 1000;
      camera.far = radius * 1000;
      camera.updateProjectionMatrix();
      controls.update();
    };
    if (preserveCamera) {
      camera.near = radius / 1000;
      camera.far = radius * 1000;
      camera.updateProjectionMatrix();
    } else {
      frameDesign();
    }
    activeRevision = revisionId;
    simulations.context(workspaceId, revisionId);
    browser.load(workspaceId, revisionId, tree, followingMain);
    displayed = `Revision ${revisionId} · ${objects.length} ${objects.length === 1 ? "object" : "objects"}`;
    if (revisionId !== mainRevision) displayed += " · history";
    status.textContent = displayed;
    renderRevisionHistory();
    if (!historyPanel.hidden) await refreshRevisionHistory();
    await refreshWorkspaceList();
  } catch (error) {
    if (current === generation)
      status.textContent = `${error instanceof Error ? error.message : "Could not load design"}. ${displayed ? `Showing ${displayed}` : "No design is displayed"}`;
  }
}
window.addEventListener("pagehide", (event) => {
  if (event.persisted) return;
  pending?.abort();
  viewportObserver.disconnect();
  simulations.dispose();
  xrayMode.dispose();
  cancelAnimationFrame(frame);
  if (model) disposeObject(model);
  studio.dispose();
  disposeTrackpad();
  systemTheme.removeEventListener("change", applySystemTheme);
  controls.dispose();
  renderer.dispose();
  window.removeEventListener("resize", resize);
  window.removeEventListener("hashchange", openLocation);
  window.removeEventListener("keydown", handleViewerShortcut);
  window.clearInterval(revisionPoll);
  window.clearInterval(workspaceListPoll);
});

async function pollRevision(): Promise<void> {
  if (polling || !activeWorkspaceId || !activeRevision) return;
  polling = true;
  const workspaceId = activeWorkspaceId;
  const observedPointerGeneration = pointerGeneration;
  try {
    const response = await fetch(`/api/workspaces/${encodeURIComponent(workspaceId)}`);
    if (!response.ok) return;
    const workspace: unknown = await response.json();
    const revisionId = workspaceRevision(workspace, workspaceId);
    if (workspaceId !== activeWorkspaceId || observedPointerGeneration !== pointerGeneration)
      return;
    if (
      typeof workspace === "object" &&
      workspace !== null &&
      "name" in workspace &&
      typeof workspace.name === "string"
    ) {
      if (workspace.name !== workspaceName.textContent) showWorkspaceName(workspace.name);
    }
    if (workspaceId === activeWorkspaceId && revisionId !== mainRevision) {
      mainRevision = revisionId;
      if (followingMain) void openWorkspace(workspaceId, revisionId);
      else status.textContent = `${displayed} · Main updated`;
      if (!historyPanel.hidden) void refreshRevisionHistory();
    }
  } catch (error) {
    console.debug("Live revision check failed; it will retry automatically.", error);
  } finally {
    polling = false;
  }
}

const revisionPoll = window.setInterval(() => void pollRevision(), 800);
const workspaceListPoll = window.setInterval(() => {
  if (!workspaceMenu.hidden)
    void refreshWorkspaceList().catch((error: unknown) => console.debug(error));
}, 5000);

function openLocation(): void {
  const workspaceId = decodeURIComponent(window.location.hash.slice(1)).trim();
  if (workspaceId) {
    if (workspaceId !== activeWorkspaceId) {
      activeRevision = "";
      mainRevision = "";
      historyData = null;
      followingMain = true;
    }
    void openWorkspace(workspaceId);
  } else {
    status.textContent = "Choose a workspace to preview its design.";
    void refreshWorkspaceList()
      .then(() => {
        const first = workspaceList.querySelector<HTMLButtonElement>(".workspace-option");
        if (!first) toggleWorkspaceMenu(true);
        else toggleWorkspaceMenu(true);
      })
      .catch((error: unknown) => {
        status.textContent =
          error instanceof Error ? error.message : "Workspace list could not be loaded";
      });
  }
}
window.addEventListener("hashchange", openLocation);
openLocation();

try {
  const navigation = localStorage.getItem("ugde-navigation");
  if (navigation === "model") browser.setOpen(true);
  else if (navigation === "history") setHistoryOpen(true);
} catch (error) {
  console.debug("Navigation preference unavailable", error);
}
