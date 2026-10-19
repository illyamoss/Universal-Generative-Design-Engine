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
  private list: HTMLElement;
  private playback: HTMLElement;
  private playButton: HTMLButtonElement;
  private timeline: HTMLInputElement;
  private speed = 1;
  private timeOutput: HTMLElement;
  private fieldName = "";
  private componentIndex = 0;
  private frameIndex = 0;
  private lastFrame = 0;
  private message: HTMLElement;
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
  private loopPlayback = true;
  private elapsed = 0;
  private previous = 0;
  private motionTime = 0;
  private loading = false;
  private polling = false;
  private poll: number;
  private frameRequest = 0;
  private resultError = "";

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
      <div data-message role="status">No simulations on this revision.</div>
      <ul class="simulation-list" aria-label="Simulations"></ul>
      <div class="simulation-transport" hidden>
        <input data-timeline type="range" min="0" max="0" step="1" value="0" aria-label="Simulation position">
        <div class="simulation-transport-row">
          <div class="simulation-transport-actions"><button data-play aria-label="Play simulation">▶</button><button data-stop aria-label="Stop simulation">■</button></div>
          <output data-time-output></output>

        </div>
        <div class="simulation-speed" role="group" aria-label="Playback speed">${[0.25, 0.5, 1, 2, 4].map((speed) => `<button type="button" data-speed="${speed}" aria-pressed="${speed === 1}" aria-label="Playback speed ${speed}×">${speed}×</button>`).join("")}</div>
      </div>`;
    document.querySelector("#app")!.append(this.panel);
    const get = <T extends Element>(selector: string): T => this.panel.querySelector<T>(selector)!;
    this.list = get(".simulation-list");
    this.playback = get(".simulation-transport");
    this.playButton = get("[data-play]");
    this.timeline = get("[data-timeline]");
    this.timeOutput = get("[data-time-output]");
    this.message = get("[data-message]");
    this.playButton.onclick = () => {
      if (!this.playing) this.loopPlayback = true;
      this.setPlaying(!this.playing);
    };
    get<HTMLButtonElement>("[data-stop]").onclick = () => {
      this.reset();
      this.renderList();
      this.message.textContent = "";
    };
    this.timeline.oninput = () => {
      const index = Number(this.timeline.value);
      this.setPlaying(false);
      this.motionTime = this.samples[index]?.time_s ?? 0;
      void this.showFrame(index);
    };
    for (const button of Array.from(this.panel.querySelectorAll<HTMLButtonElement>("[data-speed]")))
      button.onclick = () => {
        this.speed = Number(button.dataset.speed);
        this.previous = performance.now();
        for (const item of Array.from(
          this.panel.querySelectorAll<HTMLButtonElement>("[data-speed]"),
        ))
          item.setAttribute("aria-pressed", String(item === button));
      };
    this.trigger.setAttribute("aria-controls", "simulation-panel");
    this.trigger.setAttribute("aria-expanded", "false");
    this.trigger.onclick = () => {
      this.setOpen(this.panel.hidden);
      if (!this.panel.hidden) void this.refresh();
    };
    get<HTMLButtonElement>("[data-close]").onclick = () => {
      this.setOpen(false);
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
    this.setOpen(false);
    this.reset();
    this.workspace = workspace;
    this.revision = revision;
    this.studies = [];
    this.renderList();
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
    this.loading = false;
    this.fieldName = "";
    this.componentIndex = 0;
    this.frameIndex = 0;
    this.lastFrame = 0;
    this.motionTime = 0;
    this.timeOutput.textContent = "";
    this.resultError = "";
    this.panel.removeAttribute("data-result");
    this.panel.removeAttribute("data-time");
    this.syncPlayback();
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
        const previousKeys = new Set(
          this.studies.map((study) => `${study.execution_id}/${study.operation_id}`),
        );
        this.studies = studies;
        const added = studies.find(
          (study) => !previousKeys.has(`${study.execution_id}/${study.operation_id}`),
        );
        this.trigger.textContent = `Simulation${studies.length ? ` · ${studies.length}` : ""}`;
        if (
          this.current &&
          !studies.some(
            (study) =>
              study.execution_id === this.current?.execution_id &&
              study.operation_id === this.current.operation_id,
          )
        ) {
          this.reset();
        }
        this.renderList();
        if (added) {
          this.setOpen(true);
          await this.choose(added, true);
        }
      }
      const updated = studies.find(
        (study) =>
          study.execution_id === this.current?.execution_id &&
          study.operation_id === this.current.operation_id,
      );
      if (updated && this.current?.measurements.provisional && !updated.measurements.provisional) {
        this.studies = studies;
        await this.choose(updated, true);
      }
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
        this.resultError ||
        (active.length
          ? `${active.length} simulation${active.length === 1 ? "" : "s"} running / queued`
          : studies.length
            ? ""
            : "No simulations on this revision.");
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
  private renderList(): void {
    this.list.replaceChildren();
    for (const study of this.studies) {
      const kind =
        study.kind === "motion"
          ? "Motion"
          : "STRESS" in study.fields
            ? "Structural"
            : "NDTEMP" in study.fields
              ? "Thermal"
              : "Pressure" in study.fields
                ? "Flow"
                : "Mesh";
      const row = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "simulation-node";
      button.dataset.simulation = `${study.execution_id}/${study.operation_id}`;
      button.textContent = `${kind} · ${study.operation_id}${study.measurements.provisional ? " · Live (provisional)" : ""}`;
      button.title = `${study.execution_id}\n${this.qualification(study)}`;
      button.setAttribute(
        "aria-pressed",
        String(
          study.execution_id === this.current?.execution_id &&
            study.operation_id === this.current.operation_id,
        ),
      );
      button.onclick = () => {
        void this.choose(study);
      };
      row.append(button);
      this.list.append(row);
    }
    this.syncPlayback();
  }
  private syncPlayback(): void {
    this.playback.hidden = !this.current;
    this.playButton.disabled = this.lastFrame === 0;
    this.timeline.disabled = this.lastFrame === 0;
    this.timeline.max = String(this.lastFrame);
    this.timeline.value = String(this.frameIndex);
    this.playButton.textContent = this.playing ? "Ⅱ" : "▶";
    this.playButton.setAttribute(
      "aria-label",
      this.playing ? "Pause simulation" : "Play simulation",
    );
  }
  private async choose(study: Study, autoplay = false): Promise<void> {
    this.reset();
    this.current = study;
    this.renderList();
    for (const part of this.model()?.children ?? []) {
      part.updateMatrix();
      this.originals.set(part, { matrix: part.matrix.clone(), visible: part.visible });
    }
    if (!this.current.measurements.provisional || this.current.measurements.preview_available)
      await this.showFrame(0);
    else
      this.message.textContent = "Meshing / solving · waiting for the first complete native frame";
    this.syncPlayback();
    if (autoplay && this.current === study && !this.resultError) {
      this.loopPlayback = false;
      this.setPlaying(true);
    }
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
          this.lastFrame = this.samples.length - 1;
          this.motionFrame(index);
          return;
        }
        surface = parseSurface(value);
        if (this.cache.size >= 3) this.cache.delete(this.cache.keys().next().value!);
        this.cache.set(index, surface);
      }
      this.surface = surface;
      this.lastFrame = Math.max(0, study.frames.length - 1);
      this.frameIndex = index;
      if (!surface.fields[this.fieldName])
        this.fieldName =
          ["STRESS", "NDTEMP", "Pressure", "DISP"].find((name) => surface.fields[name]) ??
          Object.keys(surface.fields)[0] ??
          "";
      this.componentIndex = (surface.fields[this.fieldName]?.components ?? 1) > 1 ? -1 : 0;
      this.draw();
      this.timeLabel(study.frames[index]?.time ?? 0);
      this.message.textContent = "";
    } catch (error) {
      if (generation === this.generation) {
        this.setPlaying(false);
        this.resultError = error instanceof Error ? error.message : "Result unavailable";
        this.message.textContent = this.resultError;
      }
    } finally {
      if (request === this.frameRequest) this.loading = false;
    }
  }
  private timeLabel(time: number): void {
    this.panel.dataset.time = String(time);
    const total =
      this.current?.kind === "motion"
        ? this.samples.at(-1)?.time_s
        : this.current?.frames.at(-1)?.time;
    const unit = this.current?.measurements.time_unit === "load_factor" ? "load" : "s";
    this.timeOutput.textContent = `${time.toFixed(2)} / ${(total ?? time).toFixed(2)} ${unit}`;
    this.syncPlayback();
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
    this.frameIndex = index;
    const nextTime = this.samples[index + 1]?.time_s ?? sample.time_s;
    this.timeLabel(sample.time_s + (nextTime - sample.time_s) * fraction);
    this.message.textContent = "";
  }
  private draw(): void {
    const surface = this.surface;
    if (!surface || !this.current) return;
    this.clearOverlay();
    const root = new THREE.Group();
    const geometry = new THREE.BufferGeometry();
    const positions = new Float32Array(surface.positions);
    geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    geometry.setIndex(surface.triangles);
    geometry.computeVertexNormals();
    const field = surface.fields[this.fieldName];
    const component = this.componentIndex;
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
    const material = new THREE.MeshStandardMaterial({
      color: field ? 0xffffff : 0x9faab7,
      vertexColors: !!field,
      metalness: 0,
      roughness: 0.75,
      side: THREE.DoubleSide,
    });
    root.add(new THREE.Mesh(geometry, material));
    for (const [part, original] of this.originals)
      part.visible = part.name === this.current.object_id ? false : original.visible;
    this.scene.add(root);
    this.overlay = root;
    const meta = this.current.fields[this.fieldName];
    const unit = record(meta) && typeof meta.unit === "string" ? meta.unit : "unit not recorded";
    this.panel.dataset.result = field
      ? `${this.fieldName} · ${component === -1 ? "magnitude · " : ""}${unit} · ${low.toPrecision(4)} — ${high.toPrecision(4)}`
      : "Solver mesh";
    this.list.title = `${this.qualification(this.current)}\n${this.panel.dataset.result}`;
  }
  private setPlaying(value: boolean): void {
    this.playing = value && this.lastFrame > 0;
    this.elapsed = 0;
    this.previous = performance.now();
    if (value && this.lastFrame > 0 && this.frameIndex === this.lastFrame) {
      this.frameIndex = 0;
      this.motionTime = 0;
      void this.showFrame(0);
    }
    this.syncPlayback();
  }
  tick(now: number): void {
    if (!this.playing || this.loading || !this.current) return;
    const delta = ((now - this.previous) / 1000) * this.speed;
    this.elapsed += delta;
    this.previous = now;
    if (this.current.kind === "motion") {
      this.motionTime += delta;
      const last = this.samples.at(-1);
      if (!last) return;
      if (this.motionTime >= last.time_s) {
        if (!this.loopPlayback) {
          this.motionFrame(this.samples.length - 1);
          this.setPlaying(false);
          return;
        }
        const start = this.samples[0]!.time_s;
        this.motionTime = start + ((this.motionTime - start) % (last.time_s - start));
      }
      const nextIndex = this.samples.findIndex((sample) => sample.time_s > this.motionTime);
      const index = Math.max(0, nextIndex - 1);
      const first = this.samples[index]!;
      const next = this.samples[index + 1]!;
      this.motionFrame(index, (this.motionTime - first.time_s) / (next.time_s - first.time_s));
      return;
    }
    const index = this.frameIndex;
    const times = this.current.frames.map((frame) => frame.time);
    if (!this.loopPlayback && index === this.lastFrame) {
      this.setPlaying(false);
      return;
    }
    const next = (index + 1) % times.length;
    const duration = next === 0 ? times[1]! - times[0]! : times[next]! - times[index]!;
    if (this.elapsed >= Math.max(0.016, duration)) {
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
