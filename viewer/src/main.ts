import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { disposeObject, loadPreviews, revisionPreviews, workspaceRevision } from "./scene";
import { InspectionControls, type ResultOverlay } from "./inspection";
import "./style.css";

const app = document.querySelector<HTMLElement>("#app");
if (!app) throw new Error("Viewer root is missing");
app.innerHTML = `<div id="status">Enter a workspace ID to view its latest design.</div><form id="form"><input id="workspace" aria-label="Workspace ID" placeholder="Workspace ID" /><button>Open</button></form><aside id="inspection" aria-label="Inspection controls" hidden></aside><canvas id="canvas"></canvas>`;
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
camera.up.set(0, 0, 1);
scene.add(new THREE.HemisphereLight(0xffffff, 0x445566, 2));
const light = new THREE.DirectionalLight(0xffffff, 2);
light.position.set(1, 2, 3);
scene.add(light);
const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;
const inspection = new InspectionControls(
  document.querySelector<HTMLElement>("#inspection")!,
  renderer,
  camera,
  controls,
);
const loader = new GLTFLoader();
let currentWorkspaceId = "";
let currentRevisionId = "";
inspection.setResultLoader(
  async (objectId, executionId, field, component): Promise<ResultOverlay> => {
    const response = await fetch("/api/inspect", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        workspace_id: currentWorkspaceId,
        source_revision: currentRevisionId,
        idempotency_key: crypto.randomUUID(),
        operation: {
          id: "viewer-result-overlay",
          name: "inspection.result_overlay",
          arguments: {
            object_ids: [objectId],
            unit: "mm",
            analysis_execution_id: executionId,
            field,
            component,
          },
        },
      }),
    });
    const payload: unknown = await response.json();
    if (!response.ok) {
      const detail =
        typeof payload === "object" && payload !== null && "detail" in payload
          ? (payload as { detail?: { message?: string } }).detail?.message
          : undefined;
      throw new Error(detail ?? "The field could not be derived for this revision");
    }
    if (
      typeof payload !== "object" ||
      payload === null ||
      !("outputs" in payload) ||
      typeof payload.outputs !== "object" ||
      payload.outputs === null
    ) {
      throw new Error("The analysis field response is invalid");
    }
    const output = (payload.outputs as Record<string, unknown>).overlay;
    if (
      typeof output !== "object" ||
      output === null ||
      !("artifact_id" in output) ||
      typeof output.artifact_id !== "string" ||
      !("measurements" in output) ||
      typeof output.measurements !== "object" ||
      output.measurements === null
    ) {
      throw new Error("The analysis field artifact is missing");
    }
    const measurements = output.measurements as Record<string, unknown>;
    if (
      typeof measurements.field !== "string" ||
      typeof measurements.component_name !== "string" ||
      typeof measurements.field_unit !== "string" ||
      !Array.isArray(measurements.visible_field_range) ||
      measurements.visible_field_range.length !== 2 ||
      typeof measurements.visible_field_range[0] !== "number" ||
      typeof measurements.visible_field_range[1] !== "number"
    ) {
      throw new Error("The analysis field metadata is invalid");
    }
    const artifactPath = `/api/workspaces/${encodeURIComponent(currentWorkspaceId)}/artifacts/${encodeURIComponent(output.artifact_id)}`;
    const artifact = await fetch(artifactPath);
    if (!artifact.ok) throw new Error("The analysis field mesh could not be loaded");
    const gltf = await loader.parseAsync(await artifact.arrayBuffer(), "");
    return {
      object: gltf.scene,
      field: measurements.field,
      componentName: measurements.component_name,
      unit: measurements.field_unit,
      range: [measurements.visible_field_range[0], measurements.visible_field_range[1]],
    };
  },
);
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
}
window.addEventListener("resize", resize);
resize();
function animate() {
  frame = requestAnimationFrame(animate);
  controls.update();
  renderer.render(scene, camera);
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
    currentWorkspaceId = workspaceId;
    currentRevisionId = revisionId;
    inspection.setContext(revisionId);
    inspection.setModel(group, objects);
    if (model) disposeObject(model);
    model = group;
    scene.add(model);
    const center = bounds.getCenter(new THREE.Vector3());
    const radius = Math.max(bounds.getSize(new THREE.Vector3()).length(), 0.01);
    controls.target.copy(center);
    camera.position.copy(center.clone().add(new THREE.Vector3(radius, radius, radius)));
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
  controls.dispose();
  renderer.dispose();
  window.removeEventListener("resize", resize);
});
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
