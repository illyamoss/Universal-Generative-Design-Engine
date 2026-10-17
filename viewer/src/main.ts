import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { disposeObject, loadPreviews, revisionPreviews, workspaceRevision } from "./scene";
import { applyDefaultFinish, Studio, type Theme } from "./studio";
import "./style.css";

const app = document.querySelector<HTMLElement>("#app");
if (!app) throw new Error("Viewer root is missing");
app.innerHTML = `<canvas id="canvas" aria-label="Interactive design preview"></canvas>
  <header><div class="identity"><span class="eyebrow">DESIGN STUDIO</span><div id="status" role="status">Open a workspace URL to preview its design.</div></div>
  <button id="theme" type="button" aria-label="Switch to dark theme" title="Switch to dark theme"></button></header>
  <footer><div id="render-state" aria-live="off">Studio preview</div><div id="hint">Drag to orbit <span>·</span> Scroll to zoom <span>·</span> Right-drag to pan</div></footer>`;
const status = document.querySelector<HTMLElement>("#status")!;
const canvas = document.querySelector<HTMLCanvasElement>("#canvas")!;
const themeButton = document.querySelector<HTMLButtonElement>("#theme")!;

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

function resize() {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  renderer.setSize(width, height, false);
  camera.aspect = width / height;
  camera.updateProjectionMatrix();
  studio.cameraChanged();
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
      if (typeof metadata === "object" && metadata !== null && !("materials" in metadata))
        applyDefaultFinish(gltf.scene);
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
    frameDesign();
    displayed = `Revision ${revisionId} · ${objects.length} ${objects.length === 1 ? "object" : "objects"}`;
    status.textContent = displayed;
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
});
function openLocation(): void {
  const workspaceId = decodeURIComponent(window.location.hash.slice(1)).trim();
  if (workspaceId) void openWorkspace(workspaceId);
  else status.textContent = "Open this page with #<workspace-id> to preview a design.";
}
window.addEventListener("hashchange", openLocation);
openLocation();
