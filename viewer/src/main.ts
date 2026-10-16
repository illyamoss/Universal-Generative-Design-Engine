import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import "./style.css";

const app = document.querySelector<HTMLElement>("#app");
if (!app) throw new Error("Viewer root is missing");
app.innerHTML = `<div id="status">Enter a workspace ID to view its latest design.</div><form id="form"><input id="workspace" aria-label="Workspace ID" placeholder="Workspace ID" /><button>Open</button></form><canvas id="canvas"></canvas>`;
const status = document.querySelector<HTMLElement>("#status")!;
const form = document.querySelector<HTMLFormElement>("#form")!;
const input = document.querySelector<HTMLInputElement>("#workspace")!;
const canvas = document.querySelector<HTMLCanvasElement>("#canvas")!;

const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
const scene = new THREE.Scene();
scene.background = new THREE.Color(0x101923);
const camera = new THREE.PerspectiveCamera(45, 1, 0.001, 1000);
camera.position.set(0.05, 0.05, 0.05);
scene.add(new THREE.HemisphereLight(0xffffff, 0x445566, 2));
const light = new THREE.DirectionalLight(0xffffff, 2);
light.position.set(1, 2, 3);
scene.add(light);
const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;
let model: THREE.Object3D | null = null;
let generation = 0;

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
  requestAnimationFrame(animate);
  controls.update();
  renderer.render(scene, camera);
}
animate();

async function openWorkspace(workspaceId: string) {
  const current = ++generation;
  status.textContent = "Loading design…";
  try {
    const workspaceResponse = await fetch(`/api/workspaces/${encodeURIComponent(workspaceId)}`);
    if (!workspaceResponse.ok) throw new Error("Workspace was not found");
    const workspace = (await workspaceResponse.json()) as { main_revision: string };
    const revisionId = workspace.main_revision;
    const revisionResponse = await fetch(
      `/api/workspaces/${encodeURIComponent(workspaceId)}/revisions/${encodeURIComponent(revisionId)}`,
    );
    if (!revisionResponse.ok) throw new Error("Revision could not be loaded");
    const revision = (await revisionResponse.json()) as {
      document: { objects: { preview_artifact_id: string }[] };
    };
    const object = revision.document.objects[0];
    if (!object) throw new Error("This workspace has no geometry yet");
    const path = `/api/workspaces/${encodeURIComponent(workspaceId)}/artifacts/${encodeURIComponent(object.preview_artifact_id)}`;
    const gltf = await new GLTFLoader().loadAsync(path);
    if (current !== generation) return;
    if (model) scene.remove(model);
    model = gltf.scene;
    scene.add(model);
    const bounds = new THREE.Box3().setFromObject(model);
    const center = bounds.getCenter(new THREE.Vector3());
    const radius = Math.max(bounds.getSize(new THREE.Vector3()).length(), 0.01);
    controls.target.copy(center);
    camera.position.copy(center.clone().add(new THREE.Vector3(radius, radius, radius)));
    camera.near = radius / 1000;
    camera.far = radius * 1000;
    camera.updateProjectionMatrix();
    controls.update();
    status.textContent = `Revision ${revisionId}`;
  } catch (error) {
    if (current === generation)
      status.textContent = error instanceof Error ? error.message : "Could not load design";
  }
}
form.addEventListener("submit", (event) => {
  event.preventDefault();
  const id = input.value.trim();
  if (id) {
    window.location.hash = encodeURIComponent(id);
    void openWorkspace(id);
  }
});
if (window.location.hash.length > 1) {
  const id = decodeURIComponent(window.location.hash.slice(1));
  input.value = id;
  void openWorkspace(id);
}
