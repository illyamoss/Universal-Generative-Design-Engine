import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { disposeObject, loadPreviews, revisionPreviews, workspaceRevision } from "./scene";
import "./style.css";

const app = document.querySelector<HTMLElement>("#app");
if (!app) throw new Error("Viewer root is missing");
app.innerHTML = `<canvas id="canvas" aria-label="Interactive design preview"></canvas><div id="status" role="status">Open a workspace URL to preview its design.</div><div id="hint" aria-hidden="true">Drag to orbit · Scroll to zoom · Right-drag to pan</div>`;
const status = document.querySelector<HTMLElement>("#status")!;
const canvas = document.querySelector<HTMLCanvasElement>("#canvas")!;

const renderer = new THREE.WebGLRenderer({
  canvas,
  antialias: true,
  powerPreference: "high-performance",
});
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.35;
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
const scene = new THREE.Scene();
scene.background = new THREE.Color(0x777b80);
scene.fog = new THREE.Fog(0x777b80, 1, 100);
const camera = new THREE.PerspectiveCamera(42, 1, 0.001, 1000);
camera.position.set(0.05, 0.05, 0.05);
camera.up.set(0, 0, 1);
scene.add(new THREE.HemisphereLight(0xffffff, 0x535960, 2.1));
const light = new THREE.DirectionalLight(0xfff7ea, 3.2);
light.position.set(3, -4, 8);
light.castShadow = true;
light.shadow.mapSize.set(2048, 2048);
light.shadow.bias = -0.0001;
light.shadow.normalBias = 0.02;
light.shadow.radius = 3;
scene.add(light);
const rimLight = new THREE.DirectionalLight(0xcbd9e7, 1.1);
rimLight.position.set(-5, 3, 4);
scene.add(rimLight);
const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;
controls.dampingFactor = 0.08;
const loader = new GLTFLoader();
let model: THREE.Object3D | null = null;
let ground: THREE.Group | null = null;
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
}
window.addEventListener("resize", resize);
resize();
function animate() {
  frame = requestAnimationFrame(animate);
  controls.update();
  renderer.render(scene, camera);
}
animate();

function setGround(bounds: THREE.Box3, radius: number): void {
  if (ground) {
    ground.removeFromParent();
    disposeObject(ground);
  }
  const center = bounds.getCenter(new THREE.Vector3());
  const size = Math.max(radius * 8, 0.08);
  const elevation = bounds.min.z - Math.max(radius * 0.015, 0.0001);
  const next = new THREE.Group();
  next.name = "Ground grid";
  const shadowMaterial = new THREE.ShadowMaterial({ color: 0x25292d, opacity: 0.18 });
  shadowMaterial.depthWrite = false;
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(size, size), shadowMaterial);
  floor.receiveShadow = true;
  floor.position.set(center.x, center.y, elevation);
  next.add(floor);
  const grid = new THREE.GridHelper(size, 40, 0x565b60, 0x676c71);
  grid.rotation.x = Math.PI / 2;
  grid.position.set(center.x, center.y, elevation + radius * 0.003);
  for (const material of Array.isArray(grid.material) ? grid.material : [grid.material]) {
    material.transparent = true;
    material.opacity = 0.33;
    material.depthWrite = false;
  }
  next.add(grid);
  ground = next;
  scene.add(next);
  const shadowExtent = radius * 2.5;
  light.target.position.copy(center);
  scene.add(light.target);
  light.position.copy(center).add(new THREE.Vector3(radius * 2, -radius * 3, radius * 5));
  light.shadow.camera.left = -shadowExtent;
  light.shadow.camera.right = shadowExtent;
  light.shadow.camera.top = shadowExtent;
  light.shadow.camera.bottom = -shadowExtent;
  light.shadow.camera.near = Math.max(radius * 0.01, 0.001);
  light.shadow.camera.far = radius * 12;
  light.shadow.normalBias = radius * 0.002;
  light.shadow.camera.updateProjectionMatrix();
  light.shadow.needsUpdate = true;
  if (scene.fog instanceof THREE.Fog) {
    scene.fog.near = radius * 5;
    scene.fog.far = radius * 14;
  }
}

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
    setGround(bounds, radius);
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
  if (ground) disposeObject(ground);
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
