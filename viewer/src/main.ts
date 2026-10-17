import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { disposeObject, loadPreviews, revisionPreviews, workspaceRevision } from "./scene";
import { applyDefaultFinish, Studio, type Theme } from "./studio";
import "./style.css";

const app = document.querySelector<HTMLElement>("#app");
if (!app) throw new Error("Viewer root is missing");
app.innerHTML = `<canvas id="canvas" aria-label="Interactive design preview"></canvas>
  <header><div class="identity"><div class="workspace-switcher">
    <button id="workspace-trigger" class="workspace-trigger" type="button" aria-haspopup="true" aria-expanded="false">
      <span class="workspace-label">WORKSPACE</span><span id="workspace-name">Loading workspaces…</span>
      <svg viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4"/></svg>
    </button>
    <div id="workspace-menu" class="workspace-menu" hidden>
      <div class="menu-heading"><span>Your workspaces</span><button id="new-workspace" type="button">New</button></div>
      <div id="workspace-list" class="workspace-list"></div>
      <form id="create-form" class="rename-form create-form" hidden><input id="create-input" maxlength="80" aria-label="New workspace name" placeholder="New workspace"><button type="submit">Create</button></form>
      <form id="rename-form" class="rename-form"><input id="rename-input" maxlength="80" aria-label="Workspace name" placeholder="Workspace name"><button type="submit">Save name</button></form>
    </div>
  </div><div id="status" role="status">Open a workspace URL to preview its design.</div></div>
  <button id="theme" type="button" aria-label="Switch to dark theme" title="Switch to dark theme"></button></header>
  <footer><div id="render-state" aria-live="off">Studio preview</div><div id="hint">Drag to orbit <span>·</span> Scroll to zoom <span>·</span> Right-drag to pan</div></footer>`;
const status = document.querySelector<HTMLElement>("#status")!;
const canvas = document.querySelector<HTMLCanvasElement>("#canvas")!;
const themeButton = document.querySelector<HTMLButtonElement>("#theme")!;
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
  antialias: true,
  powerPreference: "high-performance",
});
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.outputColorSpace = THREE.SRGBColorSpace;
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
let theme: Theme = "light";
try {
  if (localStorage.getItem("ugde-theme") === "dark") theme = "dark";
} catch (error) {
  console.warn("Theme preference could not be read.", error);
}
function applyTheme(): void {
  document.documentElement.dataset.theme = theme;
  studio.setTheme(theme);
  const label = `Switch to ${theme === "light" ? "dark" : "light"} theme`;
  themeButton.setAttribute("aria-label", label);
  themeButton.title = label;
  themeButton.innerHTML =
    theme === "light"
      ? '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20.5 13.2A8.5 8.5 0 0 1 10.8 3.5a8.5 8.5 0 1 0 9.7 9.7Z"/></svg>'
      : '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5"/></svg>';
}
applyTheme();
themeButton.addEventListener("click", () => {
  theme = theme === "light" ? "dark" : "light";
  applyTheme();
  try {
    localStorage.setItem("ugde-theme", theme);
  } catch (error) {
    console.warn("Theme preference could not be saved.", error);
  }
});
const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;
controls.dampingFactor = 0.1;
controls.rotateSpeed = 0.65;
controls.panSpeed = 0.8;
controls.zoomSpeed = 0.8;
controls.zoomToCursor = true;
controls.screenSpacePanning = true;
controls.mouseButtons.MIDDLE = THREE.MOUSE.ROTATE;
// OrbitControls maps Shift+rotate to pan, matching Blender's middle-mouse gesture.
canvas.tabIndex = 0;
const hint = document.querySelector<HTMLElement>("#hint")!;
hint.textContent = "Drag / MMB orbit · Shift+MMB pan · Scroll zoom · F frame";
let frameDesign: (() => void) | undefined;
canvas.addEventListener("keydown", (event) => {
  if (event.code === "KeyF") {
    event.preventDefault();
    frameDesign?.();
  }
});
canvas.addEventListener("pointerdown", () => canvas.focus());
controls.addEventListener("change", () => studio.cameraChanged());
const loader = new GLTFLoader();
let model: THREE.Object3D | null = null;
let generation = 0;
let pending: AbortController | undefined;
let displayed = "";
let frame = 0;
let activeWorkspaceId = "";
let activeRevision = "";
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

workspaceTrigger.addEventListener("click", () => toggleWorkspaceMenu());
document.addEventListener("pointerdown", (event) => {
  if (
    !workspaceMenu.contains(event.target as Node) &&
    !workspaceTrigger.contains(event.target as Node)
  )
    toggleWorkspaceMenu(false);
});
renameForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!activeWorkspaceId || !renameInput.value.trim()) return;
  const response = await fetch(`/api/workspaces/${encodeURIComponent(activeWorkspaceId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: renameInput.value.trim() }),
  });
  if (!response.ok) {
    status.textContent = "Workspace name could not be saved.";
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
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  renderer.setSize(width, height, false);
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

window.addEventListener("resize", resize);
resize();
function animate() {
  frame = requestAnimationFrame(animate);
  controls.update();
  studio.render();
}
animate();

async function openWorkspace(workspaceId: string) {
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
    const revisionId = workspaceRevision(workspace, workspaceId);
    activeRevision = revisionId;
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
    const group = await loadPreviews(objects, async (artifactId) => {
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
    const bounds = new THREE.Box3().setFromObject(group);
    if (bounds.isEmpty()) {
      disposeObject(group);
      throw new Error("Object previews contain no visible geometry");
    }
    group.traverse((node) => {
      if (node instanceof THREE.Mesh) node.castShadow = true;
    });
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
      controls.target.copy(center);
      const verticalHalfAngle = THREE.MathUtils.degToRad(camera.fov / 2);
      const horizontalHalfAngle = Math.atan(Math.tan(verticalHalfAngle) * camera.aspect);
      const distance = (radius * 0.65) / Math.sin(Math.min(verticalHalfAngle, horizontalHalfAngle));
      camera.position.copy(
        center.clone().add(new THREE.Vector3(1, -1, 0.8).normalize().multiplyScalar(distance)),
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
    displayed = `Revision ${revisionId} · ${objects.length} ${objects.length === 1 ? "object" : "objects"}`;
    status.textContent = displayed;
    await refreshWorkspaceList();
  } catch (error) {
    if (current === generation)
      status.textContent = `${error instanceof Error ? error.message : "Could not load design"}. ${displayed ? `Showing ${displayed}` : "No design is displayed"}`;
  }
}
window.addEventListener("pagehide", (event) => {
  if (event.persisted) return;
  pending?.abort();
  cancelAnimationFrame(frame);
  if (model) disposeObject(model);
  studio.dispose();
  controls.dispose();
  renderer.dispose();
  window.removeEventListener("resize", resize);
  window.removeEventListener("hashchange", openLocation);
  window.clearInterval(revisionPoll);
  window.clearInterval(workspaceListPoll);
});

async function pollRevision(): Promise<void> {
  if (polling || !activeWorkspaceId || !activeRevision) return;
  polling = true;
  const workspaceId = activeWorkspaceId;
  try {
    const response = await fetch(`/api/workspaces/${encodeURIComponent(workspaceId)}`);
    if (!response.ok) return;
    const workspace: unknown = await response.json();
    const revisionId = workspaceRevision(workspace, workspaceId);
    if (
      typeof workspace === "object" &&
      workspace !== null &&
      "name" in workspace &&
      typeof workspace.name === "string"
    ) {
      if (workspace.name !== workspaceName.textContent) showWorkspaceName(workspace.name);
    }
    if (workspaceId === activeWorkspaceId && revisionId !== activeRevision) {
      activeRevision = revisionId;
      void openWorkspace(workspaceId);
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
    if (workspaceId !== activeWorkspaceId) activeRevision = "";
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
