import * as THREE from "three";
import type { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { disposeObject, type PreviewReference } from "./scene";

export interface ResultOverlay {
  object: THREE.Object3D;
  field: string;
  componentName: string;
  unit: string;
  range: [number, number];
}

export function setObjectVisibility(
  model: THREE.Group,
  selected: string,
  isolate: boolean,
  opacity: number,
): void {
  for (const object of model.children) {
    object.visible = !isolate || !selected || object.name === selected;
    object.traverse((node) => {
      if (!(node instanceof THREE.Mesh)) return;
      const materials: THREE.Material[] = Array.isArray(node.material)
        ? node.material
        : [node.material];
      for (const material of materials) {
        material.opacity = opacity;
        material.transparent = opacity < 1;
        material.depthWrite = opacity === 1;
        material.needsUpdate = true;
      }
    });
  }
}

export class InspectionControls {
  private model: THREE.Group | null = null;
  private readonly selection: HTMLSelectElement;
  private readonly isolate: HTMLInputElement;
  private readonly opacity: HTMLInputElement;
  private readonly axis: HTMLSelectElement;
  private readonly plane: HTMLInputElement;
  private readonly view: HTMLSelectElement;
  private readonly executionId: HTMLInputElement;
  private readonly resultField: HTMLSelectElement;
  private readonly resultComponent: HTMLInputElement;
  private readonly resultStatus: HTMLElement;
  private readonly resultLegend: HTMLElement;
  private resultLoader:
    | ((
        objectId: string,
        executionId: string,
        field: string,
        component: number,
      ) => Promise<ResultOverlay>)
    | null = null;
  private overlay: THREE.Object3D | null = null;
  private overlayTarget: THREE.Object3D | null = null;
  private overlayTargetVisibility = true;
  private overlayGeneration = 0;
  private revisionId = "";

  constructor(
    private readonly root: HTMLElement,
    private readonly renderer: THREE.WebGLRenderer,
    private readonly camera: THREE.PerspectiveCamera,
    private readonly orbit: OrbitControls,
  ) {
    root.innerHTML = `<label>Object <select aria-label="Selected object"><option value="">All objects</option></select></label>
      <label><input type="checkbox" aria-label="Isolate selected object" /> Isolate selection</label>
      <label>Opacity <input type="range" aria-label="Object opacity" min="0.1" max="1" step="0.1" value="1" /></label>
      <label>Clip <select aria-label="Clipping axis"><option value="">Off</option><option>X</option><option>Y</option><option>Z</option></select></label>
      <label>Keep above (mm) <input type="number" aria-label="Clipping position in millimeters" value="0" min="-10000" max="10000" step="1" /></label>
      <label>View <select aria-label="Camera view"><option>Isometric</option><option>Front</option><option>Side</option><option>Top</option></select></label>
      <button type="button" aria-label="Fit design">Fit design</button>
      <fieldset id="result-controls"><legend>Analysis field</legend>
        <input aria-label="Analysis execution ID" placeholder="Execution ID" />
        <select aria-label="Analysis field"><option>DISP</option><option>STRESS</option><option>TOSTRAIN</option><option>FORC</option><option>NDTEMP</option><option>FLUX</option><option>RFL</option><option>ERROR</option><option>Pressure</option><option>Velocity</option></select>
        <input type="number" aria-label="Field component" value="0" min="0" max="5" step="1" />
        <button type="button" aria-label="Show analysis field">Show field</button>
        <button type="button" aria-label="Clear analysis field">Clear field</button>
        <output aria-label="Analysis field status"></output>
        <div id="field-legend" aria-label="Field legend" hidden><span></span><small></small></div>
      </fieldset>`;
    this.selection = root.querySelector<HTMLSelectElement>('select[aria-label="Selected object"]')!;
    this.isolate = root.querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    this.opacity = root.querySelector<HTMLInputElement>('input[type="range"]')!;
    this.axis = root.querySelector<HTMLSelectElement>('select[aria-label="Clipping axis"]')!;
    this.plane = root.querySelector<HTMLInputElement>('input[type="number"]')!;
    this.view = root.querySelector<HTMLSelectElement>('select[aria-label="Camera view"]')!;
    this.executionId = root.querySelector<HTMLInputElement>(
      'input[aria-label="Analysis execution ID"]',
    )!;
    this.resultField = root.querySelector<HTMLSelectElement>(
      'select[aria-label="Analysis field"]',
    )!;
    this.resultComponent = root.querySelector<HTMLInputElement>(
      'input[aria-label="Field component"]',
    )!;
    this.resultStatus = root.querySelector<HTMLElement>(
      'output[aria-label="Analysis field status"]',
    )!;
    this.resultLegend = root.querySelector<HTMLElement>("#field-legend")!;
    this.selection.addEventListener("change", () => this.apply());
    this.isolate.addEventListener("change", () => this.apply());
    this.opacity.addEventListener("input", () => this.apply());
    this.axis.addEventListener("change", () => {
      if (this.model && this.axis.value) {
        const center = new THREE.Box3().setFromObject(this.model).getCenter(new THREE.Vector3());
        this.plane.value = String(
          center.getComponent(["X", "Y", "Z"].indexOf(this.axis.value)) * 1000,
        );
      }
      this.apply();
    });
    this.plane.addEventListener("input", () => this.apply());
    this.view.addEventListener("change", () => this.fit());
    root.querySelector("button")!.addEventListener("click", () => this.fit());
    root
      .querySelector<HTMLButtonElement>('button[aria-label="Show analysis field"]')!
      .addEventListener("click", () => void this.showResult());
    root
      .querySelector<HTMLButtonElement>('button[aria-label="Clear analysis field"]')!
      .addEventListener("click", () => this.clearResultOverlay());
  }

  setResultLoader(
    loader: (
      objectId: string,
      executionId: string,
      field: string,
      component: number,
    ) => Promise<ResultOverlay>,
  ): void {
    this.resultLoader = loader;
  }

  setContext(revisionId: string): void {
    this.revisionId = revisionId;
  }

  setModel(model: THREE.Group, objects: PreviewReference[]): void {
    this.clearResultOverlay();
    this.model = model;
    this.selection.replaceChildren(new Option("All objects", ""));
    for (const object of objects) this.selection.add(new Option(object.id, object.id));
    this.isolate.checked = false;
    this.opacity.value = "1";
    this.axis.value = "";
    this.plane.value = "0";
    this.view.value = "Isometric";
    this.root.hidden = false;
    this.resultStatus.textContent = "Results must match this revision.";
    this.resultLegend.hidden = true;
    this.apply();
  }

  clearResultOverlay(): void {
    this.overlayGeneration += 1;
    if (this.overlay) {
      this.overlay.removeFromParent();
      disposeObject(this.overlay);
      this.overlay = null;
    }
    if (this.overlayTarget) {
      this.overlayTarget.visible = this.overlayTargetVisibility;
      this.overlayTarget = null;
    }
    this.resultLegend.hidden = true;
    this.apply();
  }

  private async showResult(): Promise<void> {
    const identity = this.selection.value;
    const executionId = this.executionId.value.trim();
    const component = Number(this.resultComponent.value);
    if (!this.model || !this.resultLoader || !identity || !executionId) {
      this.resultStatus.textContent = "Choose a part and enter an analysis execution ID.";
      return;
    }
    if (!Number.isInteger(component) || component < 0 || component > 5) {
      this.resultStatus.textContent = "Field component must be between 0 and 5.";
      return;
    }
    this.clearResultOverlay();
    const generation = ++this.overlayGeneration;
    this.resultStatus.textContent = "Loading field…";
    try {
      const result = await this.resultLoader(
        identity,
        executionId,
        this.resultField.value,
        component,
      );
      if (generation !== this.overlayGeneration) {
        disposeObject(result.object);
        return;
      }
      const target = this.model.children.find((object) => object.name === identity);
      if (!target) throw new Error("Selected part is no longer in the displayed revision");
      this.overlayTarget = target;
      this.overlayTargetVisibility = target.visible;
      target.visible = false;
      result.object.name = identity;
      this.model.add(result.object);
      this.overlay = result.object;
      this.resultStatus.textContent = `${result.field}.${result.componentName} · ${result.unit} · revision ${this.revisionId}`;
      const [low, high] = result.range;
      this.resultLegend.querySelector("small")!.textContent =
        `${low.toPrecision(4)} to ${high.toPrecision(4)} ${result.unit}`;
      this.resultLegend.hidden = false;
      this.apply();
    } catch (error) {
      if (generation === this.overlayGeneration) {
        this.resultStatus.textContent =
          error instanceof Error ? error.message : "Field could not be loaded";
      }
    }
  }

  private apply(): void {
    if (!this.model) return;
    setObjectVisibility(
      this.model,
      this.selection.value,
      this.isolate.checked,
      Number(this.opacity.value),
    );
    if (this.overlayTarget) this.overlayTarget.visible = false;
    const index = ["X", "Y", "Z"].indexOf(this.axis.value);
    const value = Number(this.plane.value);
    this.plane.setCustomValidity(
      Number.isFinite(value) && Math.abs(value) <= 10000 ? "" : "Enter a position within ±10000 mm",
    );
    this.renderer.clippingPlanes =
      index >= 0 && this.plane.validity.valid
        ? [new THREE.Plane(new THREE.Vector3().setComponent(index, 1), -value / 1000)]
        : [];
  }

  private fit(): void {
    if (!this.model) return;
    const bounds = new THREE.Box3().setFromObject(this.model);
    const center = bounds.getCenter(new THREE.Vector3());
    const radius = Math.max(bounds.getSize(new THREE.Vector3()).length(), 0.01);
    const direction =
      this.view.value === "Front"
        ? new THREE.Vector3(0, -1, 0)
        : this.view.value === "Side"
          ? new THREE.Vector3(1, 0, 0)
          : this.view.value === "Top"
            ? new THREE.Vector3(0, 0, 1)
            : new THREE.Vector3(1, 1, 1);
    this.camera.up.set(0, this.view.value === "Top" ? 1 : 0, this.view.value === "Top" ? 0 : 1);
    this.camera.position.copy(center.clone().add(direction.multiplyScalar(radius)));
    this.camera.near = radius / 1000;
    this.camera.far = radius * 1000;
    this.camera.updateProjectionMatrix();
    this.orbit.target.copy(center);
    this.orbit.update();
  }
}
