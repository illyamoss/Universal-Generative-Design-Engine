import * as THREE from "three";
import { Lut } from "three/addons/math/Lut.js";
import { disposeObject } from "./scene";

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
function numbers(value: unknown): value is number[] {
  return (
    Array.isArray(value) && value.every((n: unknown) => typeof n === "number" && Number.isFinite(n))
  );
}
export interface Surface {
  positions: number[];
  triangles: number[];
  fields: Record<string, { components: number; values: number[] }>;
}
export function parseSurface(value: unknown): Surface {
  if (
    !record(value) ||
    value.coordinate_unit !== "m" ||
    !numbers(value.positions) ||
    !numbers(value.triangles) ||
    !record(value.fields) ||
    value.positions.length % 3 ||
    value.triangles.length % 3 ||
    value.positions.length > 750000 ||
    !value.positions.length
  )
    throw new Error("Invalid simulation surface or coordinate units");
  const count = value.positions.length / 3;
  if (value.triangles.some((i) => !Number.isSafeInteger(i) || i < 0 || i >= count))
    throw new Error("Invalid simulation connectivity");
  const fields: Surface["fields"] = {};
  for (const [name, field] of Object.entries(value.fields)) {
    if (
      !record(field) ||
      typeof field.components !== "number" ||
      !Number.isSafeInteger(field.components) ||
      field.components < 1 ||
      field.components > 64 ||
      !numbers(field.values) ||
      field.values.length !== count * field.components
    )
      throw new Error("Invalid simulation field");
    fields[name] = { components: field.components, values: field.values };
  }
  return { positions: value.positions, triangles: value.triangles, fields };
}
export function poseMatrix(value: unknown): THREE.Matrix4 {
  if (
    !Array.isArray(value) ||
    value.length !== 3 ||
    value.some((row: unknown) => !numbers(row) || row.length !== 4)
  )
    throw new Error("Invalid native motion pose");
  const rows = value as number[][];
  return new THREE.Matrix4().set(
    ...(rows[0]!.map((v, i) => (i === 3 ? v * 0.001 : v)) as [number, number, number, number]),
    ...(rows[1]!.map((v, i) => (i === 3 ? v * 0.001 : v)) as [number, number, number, number]),
    ...(rows[2]!.map((v, i) => (i === 3 ? v * 0.001 : v)) as [number, number, number, number]),
    0,
    0,
    0,
    1,
  );
}
export function interpolatePose(first: unknown, last: unknown, fraction: number): THREE.Matrix4 {
  const a = poseMatrix(first);
  const b = poseMatrix(last);
  const pa = new THREE.Vector3(),
    pb = new THREE.Vector3(),
    sa = new THREE.Vector3(),
    sb = new THREE.Vector3();
  const qa = new THREE.Quaternion(),
    qb = new THREE.Quaternion();
  a.decompose(pa, qa, sa);
  b.decompose(pb, qb, sb);
  return new THREE.Matrix4().compose(
    pa.lerp(pb, fraction),
    qa.slerp(qb, fraction),
    sa.lerp(sb, fraction),
  );
}
interface Study {
  execution_id: string;
  operation_id: string;
  kind: "motion" | "field";
  object_id: string | null;
  fields: Record<string, unknown>;
  measurements: Record<string, unknown>;
  frames: { time: number }[];
}
interface MotionSample {
  time_s: number;
  poses_mm: Record<string, unknown>;
}

export class SimulationViewer {
  private panel: HTMLElement;
  private trigger: HTMLButtonElement;
  private select: HTMLSelectElement;
  private field: HTMLSelectElement;
  private component: HTMLSelectElement;
  private timeline: HTMLInputElement;
  private play: HTMLButtonElement;
  private message: HTMLElement;
  private legend: HTMLElement;
  private scale: HTMLInputElement;
  private vectors: HTMLInputElement;
  private section: HTMLInputElement;
  private speed: HTMLSelectElement;
  private workspace = "";
  private revision = "";
  private generation = 0;
  private studies: Study[] = [];
  private current: Study | null = null;
  private surface: Surface | null = null;
  private samples: MotionSample[] = [];
  private overlay: THREE.Group | null = null;
  private originals = new Map<THREE.Object3D, { matrix: THREE.Matrix4; visible: boolean }>();
  private cache = new Map<number, Surface>();
  private playing = false;
  private elapsed = 0;
  private previous = 0;
  private motionTime = 0;
  private loading = false;
  private polling = false;
  private poll: number;
  private frameRequest = 0;

  get isOpen(): boolean {
    return !this.panel.hidden;
  }

  constructor(
    private scene: THREE.Scene,
    private model: () => THREE.Object3D | null,
  ) {
    this.trigger = document.createElement("button");
    this.trigger.textContent = "Simulation";
    this.trigger.id = "simulation-trigger";
    document.querySelector(".header-actions")!.prepend(this.trigger);
    this.panel = document.createElement("aside");
    this.panel.id = "simulation-panel";
    this.panel.className = "simulation-panel";
    this.panel.hidden = true;
    this.panel.setAttribute("aria-label", "Simulation results");
    this.panel.innerHTML = `<div class="simulation-heading"><div><span class="workspace-label">ENGINEERING</span><h2>Simulation</h2></div><button data-close aria-label="Close simulation">×</button></div>
      <div data-message role="status">No results on this revision.</div>
      <label>Study<select data-study aria-label="Simulation study"><option value="">Design geometry</option></select></label>
      <label>Field<select data-field aria-label="Result field"></select></label>
      <label>Component<select data-component aria-label="Field component"></select></label>
      <div data-legend class="simulation-legend"></div>
      <details><summary>Display options</summary><label>Deformation scale<input data-scale type="number" aria-label="Deformation scale" min="0" max="10000" value="0" step="1"></label>
      <div class="simulation-options"><label><input data-vectors type="checkbox"> Vectors</label><label><input data-section type="checkbox"> Cutaway</label></div></details>
      <div class="simulation-playback"><button data-play aria-label="Play simulation">Play</button><select data-speed aria-label="Playback speed"><option value="0.25">¼×</option><option value="1" selected>1×</option><option value="2">2×</option></select></div>
      <input data-time type="range" min="0" max="0" step="1" value="0" aria-label="Simulation time">
      <div data-time-label class="simulation-time"></div><p class="simulation-note">Native results · SI units. Fields use retained solver samples; motion interpolates between poses. Vector arrows show direction. New results appear automatically.</p>`;
    document.querySelector("#app")!.append(this.panel);
    const get = <T extends Element>(selector: string): T => this.panel.querySelector<T>(selector)!;
    this.select = get("[data-study]");
    this.field = get("[data-field]");
    this.component = get("[data-component]");
    this.timeline = get("[data-time]");
    this.play = get("[data-play]");
    this.message = get("[data-message]");
    this.legend = get("[data-legend]");
    this.scale = get("[data-scale]");
    this.vectors = get("[data-vectors]");
    this.section = get("[data-section]");
    this.speed = get("[data-speed]");
    this.trigger.setAttribute("aria-controls", "simulation-panel");
    this.trigger.setAttribute("aria-expanded", "false");
    this.trigger.onclick = () => {
      this.setOpen(this.panel.hidden);
      if (!this.panel.hidden) void this.refresh();
    };
    get<HTMLButtonElement>("[data-close]").onclick = () => {
      this.setOpen(false);
    };
    this.select.onchange = () => {
      void this.choose();
    };
    this.field.onchange = () => {
      this.components();
      this.draw();
    };
    this.component.onchange = () => this.draw();
    this.scale.oninput = () => this.draw();
    this.vectors.onchange = () => this.draw();
    this.section.onchange = () => this.draw();
    this.timeline.oninput = () => {
      this.setPlaying(false);
      void this.showFrame(Number(this.timeline.value));
    };
    this.play.onclick = () => {
      this.setPlaying(!this.playing);
    };
    this.poll = window.setInterval(() => {
      void this.refresh();
    }, 2000);
  }

  setOpen(open: boolean): void {
    if (open) {
      const modelPanel = document.querySelector<HTMLElement>("#model-panel");
      if (modelPanel) modelPanel.hidden = true;
      document.querySelector("#model-trigger")?.setAttribute("aria-expanded", "false");
      document.querySelector("#app")?.classList.remove("sidebar-open");
      const historyPanel = document.querySelector<HTMLElement>("#history-panel");
      if (historyPanel) historyPanel.hidden = true;
      document.querySelector("#history-trigger")?.setAttribute("aria-expanded", "false");
      try {
        localStorage.setItem("ugde-navigation", "closed");
      } catch (error) {
        console.debug("Navigation preference unavailable", error);
      }
    }
    this.panel.hidden = !open;
    this.trigger.setAttribute("aria-expanded", String(open));
  }

  context(workspace: string, revision: string): void {
    if (workspace === this.workspace && revision === this.revision) return;
    this.reset();
    this.workspace = workspace;
    this.revision = revision;
    this.studies = [];
    this.select.replaceChildren(new Option("Design geometry", ""));
    void this.refresh();
  }
  private reset(): void {
    this.generation++;
    this.frameRequest++;
    this.setPlaying(false);
    this.clearOverlay();
    this.restore();
    this.current = null;
    this.surface = null;
    this.samples = [];
    this.cache.clear();
    this.legend.textContent = "";
    this.loading = false;
    this.field.replaceChildren();
    this.component.replaceChildren();
    this.field.disabled = true;
    this.component.disabled = true;
    this.timeline.value = "0";
    this.timeline.max = "0";
    this.timeline.disabled = true;
    this.play.disabled = true;
    this.scale.disabled = true;
    this.vectors.disabled = true;
    this.section.disabled = true;
    this.panel.querySelector("[data-time-label]")!.textContent = "";
  }
  private restore(): void {
    for (const [part, original] of this.originals) {
      part.matrix.copy(original.matrix);
      part.matrix.decompose(part.position, part.quaternion, part.scale);
      part.visible = original.visible;
      part.updateMatrixWorld(true);
    }
    this.originals.clear();
  }
  private clearOverlay(): void {
    if (this.overlay) {
      this.overlay.removeFromParent();
      this.overlay.traverse((node) => {
        if (node instanceof THREE.Line) {
          node.geometry.dispose();
          for (const material of Array.isArray(node.material) ? node.material : [node.material])
            material.dispose();
        }
      });
      disposeObject(this.overlay);
      this.overlay = null;
    }
  }
  private baseUrl(): string {
    return `/api/workspaces/${encodeURIComponent(this.workspace)}/revisions/${encodeURIComponent(this.revision)}/simulations`;
  }
  private async refresh(): Promise<void> {
    if (!this.workspace || this.polling) return;
    this.polling = true;
    const generation = this.generation;
    try {
      const response = await fetch(this.baseUrl());
      if (!response.ok) throw new Error("Simulation records unavailable");
      const value: unknown = await response.json();
      if (generation !== this.generation) return;
      if (
        !record(value) ||
        value.workspace_id !== this.workspace ||
        value.source_revision !== this.revision ||
        !Array.isArray(value.studies) ||
        !Array.isArray(value.jobs)
      )
        throw new Error("Invalid simulation records");
      const studies = value.studies.filter(
        (study): study is Study =>
          record(study) &&
          typeof study.execution_id === "string" &&
          typeof study.operation_id === "string" &&
          (study.kind === "field" || study.kind === "motion") &&
          record(study.fields) &&
          record(study.measurements) &&
          (study.object_id === null || typeof study.object_id === "string") &&
          Array.isArray(study.frames) &&
          study.frames.every(
            (frame: unknown) =>
              record(frame) &&
              typeof frame.time === "number" &&
              Number.isFinite(frame.time) &&
              frame.time >= 0,
          ),
      );
      const signature = (items: Study[]) =>
        items.map((study) => `${study.execution_id}/${study.operation_id}`).join();
      if (signature(studies) !== signature(this.studies)) {
        const selected = this.select.value;
        const previousKeys = new Set(this.studies.map((study) => study.execution_id));
        this.studies = studies;
        if (
          this.panel.hidden &&
          studies.some(
            (study) => study.measurements.provisional && !previousKeys.has(study.execution_id),
          )
        )
          this.trigger.click();
        this.select.replaceChildren(new Option("Design geometry", ""));
        for (const study of studies)
          this.select.add(
            new Option(
              `${study.kind === "motion" ? "Motion" : study.measurements.provisional ? "Live" : "STRESS" in study.fields ? "Structural" : "NDTEMP" in study.fields ? "Thermal" : "Pressure" in study.fields ? "Flow" : "Mesh"} · ${study.operation_id} · ${study.execution_id.slice(-6)}`,
              `${study.execution_id}/${study.operation_id}`,
            ),
          );
        this.select.value = selected;
        this.trigger.textContent = `Simulation${studies.length ? ` · ${studies.length}` : ""}`;
        if (
          this.current &&
          !studies.some((study) => `${study.execution_id}/${study.operation_id}` === selected)
        ) {
          this.reset();
          if (studies.length) this.select.selectedIndex = 1;
          await this.choose();
        }
        if (!this.current && studies.length && !this.panel.hidden) {
          this.select.selectedIndex = 1;
          await this.choose();
        }
      }
      const updated = studies.find(
        (study) =>
          study.execution_id === this.current?.execution_id &&
          study.operation_id === this.current.operation_id,
      );
      if (
        updated?.measurements.provisional &&
        updated.measurements.preview_available &&
        updated.measurements.preview_version !== this.current?.measurements.preview_version
      ) {
        this.current = updated;
        this.cache.clear();
        if (!this.loading) await this.showFrame(0);
      }
      const active = value.jobs.filter(
        (job: unknown) =>
          record(job) && ["queued", "running", "cancel_requested"].includes(String(job.state)),
      );
      this.message.textContent =
        active.length && !this.current?.measurements.provisional
          ? `${active.length} study running / queued · awaiting published native results`
          : this.current
            ? this.qualification(this.current)
            : studies.length
              ? "Choose a study to inspect its native results."
              : "No simulation results on this revision.";
    } catch (error) {
      if (generation === this.generation)
        this.message.textContent =
          error instanceof Error ? error.message : "Simulation unavailable";
    } finally {
      this.polling = false;
    }
  }
  private qualification(study: Study): string {
    const m = study.measurements;
    if (m.provisional)
      return "LIVE · provisional native fields · not converged or accepted evidence";
    if (study.kind === "motion")
      return `Constraints: ${String(m.constraint_status ?? "not evaluated")} · collisions: ${String(m.collision_status ?? "not evaluated")}`;
    const adequacy = record(m.solution_adequacy)
      ? m.solution_adequacy.status
      : typeof m.solution_adequacy === "string"
        ? m.solution_adequacy
        : "not evaluated";
    return `Solved fields · adequacy: ${String(adequacy ?? "not evaluated")} · visualization does not certify the design`;
  }
  private async choose(): Promise<void> {
    const chosen = this.select.value;
    this.reset();
    this.current =
      this.studies.find((study) => `${study.execution_id}/${study.operation_id}` === chosen) ??
      null;
    this.timeline.value = "0";
    this.field.replaceChildren();
    this.component.replaceChildren();
    if (!this.current) return;
    for (const part of this.model()?.children ?? []) {
      part.updateMatrix();
      this.originals.set(part, { matrix: part.matrix.clone(), visible: part.visible });
    }
    if (!this.current.measurements.provisional || this.current.measurements.preview_available)
      await this.showFrame(0);
    else
      this.message.textContent = "Meshing / solving · waiting for the first complete native frame";
  }
  private async showFrame(index: number): Promise<void> {
    const study = this.current;
    if (!study) return;
    const generation = this.generation;
    const request = ++this.frameRequest;
    this.loading = true;
    try {
      if (study.kind === "motion" && this.samples.length) {
        this.motionFrame(index);
        return;
      }
      let surface = this.cache.get(index);
      if (!surface) {
        const response = await fetch(
          `${this.baseUrl()}/${encodeURIComponent(study.execution_id)}/${encodeURIComponent(study.operation_id)}?frame=${index}`,
        );
        if (!response.ok) throw new Error("Native result frame could not be loaded");
        const value: unknown = await response.json();
        if (generation !== this.generation || request !== this.frameRequest) return;
        if (
          !record(value) ||
          value.workspace_id !== this.workspace ||
          value.source_revision !== this.revision
        )
          throw new Error("Result revision does not match the design");
        if (study.kind === "motion") {
          if (!record(value.simulation) || !Array.isArray(value.simulation.samples))
            throw new Error("Motion has no samples");
          this.samples = value.simulation.samples.map((sample: unknown) => {
            if (
              !record(sample) ||
              typeof sample.time_s !== "number" ||
              !Number.isFinite(sample.time_s) ||
              !record(sample.poses_mm)
            )
              throw new Error("Invalid motion sample");
            for (const pose of Object.values(sample.poses_mm)) poseMatrix(pose);
            return { time_s: sample.time_s, poses_mm: sample.poses_mm };
          });
          if (
            !this.samples.length ||
            this.samples.some((sample, i) => i > 0 && sample.time_s <= this.samples[i - 1]!.time_s)
          )
            throw new Error("Motion sample times are invalid");
          this.timeline.max = String(this.samples.length - 1);
          this.motionFrame(index);
          return;
        }
        surface = parseSurface(value);
        if (this.cache.size >= 3) this.cache.delete(this.cache.keys().next().value!);
        this.cache.set(index, surface);
      }
      this.surface = surface;
      this.field.disabled = false;
      this.component.disabled = false;
      this.scale.disabled = !surface.fields.DISP;
      this.section.disabled = false;
      this.timeline.max = String(Math.max(0, study.frames.length - 1));
      this.timeline.value = String(index);
      this.timeline.disabled = Number(this.timeline.max) === 0;
      this.play.disabled = this.timeline.disabled;
      const previous = this.field.value;
      this.field.replaceChildren();
      for (const name of Object.keys(surface.fields)) this.field.add(new Option(name, name));
      if (surface.fields[previous]) this.field.value = previous;
      this.components();
      this.draw();
      this.timeLabel(study.frames[index]?.time ?? 0);
      this.message.textContent = this.qualification(study);
    } catch (error) {
      if (generation === this.generation) {
        this.setPlaying(false);
        this.message.textContent = error instanceof Error ? error.message : "Result unavailable";
      }
    } finally {
      if (request === this.frameRequest) this.loading = false;
    }
  }
  private timeLabel(time: number): void {
    const unit =
      this.current?.kind === "motion" ? "s" : String(this.current?.measurements.time_unit ?? "s");
    this.panel.querySelector("[data-time-label]")!.textContent =
      `${unit === "load_factor" ? "Load factor" : "t"} = ${time.toPrecision(5)} ${unit === "load_factor" ? "" : unit} · sample ${Number(this.timeline.value) + 1} / ${Number(this.timeline.max) + 1}`;
  }
  private motionFrame(index: number, fraction = 0): void {
    const sample = this.samples[index];
    const first = this.samples[0];
    if (!sample || !first) return;
    for (const [part, original] of this.originals) {
      const pose = sample.poses_mm[part.name];
      const initial = first.poses_mm[part.name];
      if (!pose || !initial) continue;
      const nextPose = this.samples[index + 1]?.poses_mm[part.name];
      const transform = (
        nextPose && fraction > 0 ? interpolatePose(pose, nextPose, fraction) : poseMatrix(pose)
      )
        .multiply(poseMatrix(initial).invert())
        .multiply(original.matrix);
      transform.decompose(part.position, part.quaternion, part.scale);
      part.updateMatrixWorld(true);
    }
    this.timeline.value = String(index);
    this.timeline.disabled = this.samples.length < 2;
    this.play.disabled = this.timeline.disabled;
    const nextTime = this.samples[index + 1]?.time_s ?? sample.time_s;
    this.timeLabel(sample.time_s + (nextTime - sample.time_s) * fraction);
    if (this.current) this.message.textContent = this.qualification(this.current);
  }
  private components(): void {
    const old = this.component.value;
    this.component.replaceChildren();
    const field = this.surface?.fields[this.field.value];
    this.vectors.disabled = field?.components !== 3;
    if (!field) return;
    if (field.components > 1) this.component.add(new Option("Magnitude", "-1"));
    const meta = this.current?.fields[this.field.value];
    const names = record(meta) && Array.isArray(meta.component_names) ? meta.component_names : [];
    for (let i = 0; i < field.components; i++)
      this.component.add(
        new Option(
          String(names[i] ?? (field.components === 1 ? "Value" : `Component ${i + 1}`)),
          String(i),
        ),
      );
    if (Array.from(this.component.options).some((option) => option.value === old))
      this.component.value = old;
  }
  private draw(): void {
    const surface = this.surface;
    if (!surface || !this.current) return;
    this.clearOverlay();
    const root = new THREE.Group();
    const geometry = new THREE.BufferGeometry();
    const positions = new Float32Array(surface.positions);
    const displacement = surface.fields.DISP;
    const scale = Math.max(0, Math.min(10000, Number(this.scale.value) || 0));
    if (displacement && displacement.components >= 3)
      for (let i = 0; i < positions.length; i++)
        positions[i] =
          positions[i]! +
          displacement.values[Math.floor(i / 3) * displacement.components + (i % 3)]! * scale;
    geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    geometry.setIndex(surface.triangles);
    geometry.computeVertexNormals();
    const field = surface.fields[this.field.value];
    const component = Number(this.component.value);
    let low = Infinity;
    let high = -Infinity;
    if (field) {
      const values: number[] = [];
      for (let i = 0; i < positions.length / 3; i++) {
        const offset = i * field.components;
        const value =
          component === -1
            ? Math.hypot(...field.values.slice(offset, offset + field.components))
            : field.values[offset + component]!;
        values.push(value);
        low = Math.min(low, value);
        high = Math.max(high, value);
      }
      const lut = new Lut("cooltowarm", 256).setMin(low).setMax(high === low ? low + 1 : high);
      const colors: number[] = [];
      for (const value of values) {
        const color = lut.getColor(value);
        colors.push(color.r, color.g, color.b);
      }
      geometry.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));
    }
    geometry.computeBoundingBox();
    const bounds = geometry.boundingBox!;
    const plane = new THREE.Plane(
      new THREE.Vector3(-1, 0, 0),
      bounds.getCenter(new THREE.Vector3()).x,
    );
    const material = new THREE.MeshStandardMaterial({
      color: field ? 0xffffff : 0x9faab7,
      vertexColors: !!field,
      metalness: 0,
      roughness: 0.75,
      side: THREE.DoubleSide,
      clippingPlanes: this.section.checked ? [plane] : [],
    });
    root.add(new THREE.Mesh(geometry, material));
    if (this.vectors.checked && field?.components === 3) {
      const stride = Math.max(1, Math.ceil(positions.length / 3 / 160));
      const length = bounds.getSize(new THREE.Vector3()).length() * 0.05;
      for (let i = 0; i < positions.length / 3; i += stride) {
        const direction = new THREE.Vector3().fromArray(field.values, i * 3);
        if (!direction.lengthSq()) continue;
        const origin = new THREE.Vector3().fromArray(positions, i * 3);
        if (this.section.checked && plane.distanceToPoint(origin) < 0) continue;
        root.add(
          new THREE.ArrowHelper(
            direction.normalize(),
            origin,
            length,
            0x243f68,
            length * 0.25,
            length * 0.12,
          ),
        );
      }
    }
    for (const [part, original] of this.originals)
      part.visible = part.name === this.current.object_id ? false : original.visible;
    this.scene.add(root);
    this.overlay = root;
    const meta = this.current.fields[this.field.value];
    const unit = record(meta) && typeof meta.unit === "string" ? meta.unit : "unit not recorded";
    this.legend.textContent = field
      ? `${this.field.value} · ${unit}\n${low.toPrecision(4)} — ${high.toPrecision(4)}\nSurface range · per frame${scale && displacement ? ` · deformation ×${scale}` : ""}`
      : "Solver mesh";
  }
  private setPlaying(value: boolean): void {
    this.playing = value && Number(this.timeline.max) > 0;
    this.play.textContent = this.playing ? "Pause" : "Play";
    this.elapsed = 0;
    this.previous = performance.now();
    this.motionTime = this.samples[Number(this.timeline.value)]?.time_s ?? 0;
    if (value && Number(this.timeline.value) === Number(this.timeline.max)) {
      this.timeline.value = "0";
      this.motionTime = 0;
      void this.showFrame(0);
    }
  }
  tick(now: number): void {
    if (!this.playing || this.loading || !this.current) return;
    const delta = ((now - this.previous) / 1000) * Number(this.speed.value);
    this.elapsed += delta;
    this.previous = now;
    if (this.current.kind === "motion") {
      this.motionTime += delta;
      const last = this.samples.at(-1);
      if (!last) return;
      if (this.motionTime >= last.time_s) {
        this.motionFrame(this.samples.length - 1);
        this.setPlaying(false);
        return;
      }
      const nextIndex = this.samples.findIndex((sample) => sample.time_s > this.motionTime);
      const index = Math.max(0, nextIndex - 1);
      const first = this.samples[index]!;
      const next = this.samples[index + 1]!;
      this.motionFrame(index, (this.motionTime - first.time_s) / (next.time_s - first.time_s));
      return;
    }
    const index = Number(this.timeline.value);
    const times = this.current.frames.map((frame) => frame.time);
    const next = index + 1;
    if (next >= times.length) {
      this.setPlaying(false);
      return;
    }
    if (this.elapsed >= Math.max(0.016, times[next]! - times[index]!)) {
      this.elapsed = 0;
      void this.showFrame(next);
    }
  }
  visibleBounds(): THREE.Box3 | null {
    return this.overlay ? new THREE.Box3().setFromObject(this.overlay) : null;
  }
  dispose(): void {
    window.clearInterval(this.poll);
    this.reset();
    this.panel.remove();
    this.trigger.remove();
  }
}
