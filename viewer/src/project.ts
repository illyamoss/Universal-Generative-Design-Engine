/** Revision-owned model navigation and an explicit per-viewer MCP context. */
export interface ModelNode {
  id: string;
  name: string;
  parent_id: string | null;
  kind: "assembly" | "part" | "instance";
  definition_id: string | null;
  path: string[];
  appearance: { color: string } | null;
}
export function parseModelTree(value: unknown, workspace: string, revision: string): ModelNode[] {
  if (
    !isRecord(value) ||
    value.workspace_id !== workspace ||
    value.revision_id !== revision ||
    !Array.isArray(value.nodes)
  )
    throw new Error("Model tree identity is invalid");
  const ids = new Set<string>();
  const nodes = value.nodes.map((entry: unknown): ModelNode => {
    if (
      !isRecord(entry) ||
      typeof entry.id !== "string" ||
      !entry.id ||
      ids.has(entry.id) ||
      typeof entry.name !== "string" ||
      !["assembly", "part", "instance"].includes(String(entry.kind)) ||
      (entry.parent_id !== null && typeof entry.parent_id !== "string") ||
      (entry.definition_id !== null && typeof entry.definition_id !== "string") ||
      !Array.isArray(entry.path) ||
      !entry.path.every((item: unknown) => typeof item === "string")
    )
      throw new Error("Model tree node is invalid");
    ids.add(entry.id);
    let appearance: { color: string } | null = null;
    if (entry.appearance !== null) {
      if (
        !isRecord(entry.appearance) ||
        typeof entry.appearance.color !== "string" ||
        !/^#[0-9a-f]{6}$/i.test(entry.appearance.color)
      )
        throw new Error("Part appearance is invalid");
      appearance = { color: entry.appearance.color };
    }
    return {
      id: entry.id,
      name: entry.name,
      parent_id: entry.parent_id,
      definition_id: entry.definition_id,
      path: entry.path,
      kind: entry.kind as ModelNode["kind"],
      appearance,
    };
  });
  const byId = new Map(nodes.map((node) => [node.id, node]));
  for (const node of nodes) {
    const visited = new Set([node.id]);
    let parent = node.parent_id;
    while (parent) {
      const ancestor = byId.get(parent);
      if (!ancestor || ancestor.kind !== "assembly" || visited.has(parent))
        throw new Error("Invalid containment tree");
      visited.add(parent);
      parent = ancestor.parent_id;
    }
  }
  return nodes;
}
export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export class ProjectBrowser {
  readonly selected = new Set<string>();
  private nodes: ModelNode[] = [];
  private workspace = "";
  private revision = "";
  private contextId: string | null = null;
  private generation = 0;
  private pending: Promise<void> = Promise.resolve();
  private readonly hidden = new Set<string>();
  private readonly collapsed = new Set<string>();
  private isolated = false;
  private readonly isolatedIds = new Set<string>();
  private filter = "";
  private historical = false;
  private card: HTMLElement;
  private isolationStatus: HTMLElement;
  private panel: HTMLElement;
  private tree: HTMLElement;
  private details: HTMLElement;
  private focus: HTMLElement;
  private resources: HTMLElement;

  get isOpen(): boolean {
    return !this.panel.hidden;
  }

  get hasVisibleCard(): boolean {
    return !this.card.hidden;
  }

  constructor(
    private readonly selectScene: (ids: Set<string>) => void,
    private readonly visibility: (
      hidden: Set<string>,
      isolated: boolean,
      selected: Set<string>,
    ) => void,
    private readonly dimensions: (id: string) => string | null,
  ) {
    const trigger = document.createElement("button");
    trigger.id = "model-trigger";
    trigger.type = "button";
    trigger.textContent = "Model";
    trigger.setAttribute("aria-expanded", "false");
    trigger.setAttribute("aria-controls", "model-panel");
    document.querySelector(".header-actions")!.prepend(trigger);
    this.panel = document.createElement("aside");
    this.panel.id = "model-panel";
    this.panel.hidden = true;
    this.panel.className = "model-panel";
    this.panel.setAttribute("aria-label", "Project model");
    this.panel.innerHTML = `<div class="model-heading"><span>DESIGN STRUCTURE</span><button type="button" aria-label="Close model browser">×</button></div><input id="model-search" type="search" aria-label="Search parts" placeholder="Search parts…"><div id="model-tree" role="tree" aria-label="Assembly and parts"></div><div class="model-actions"><button id="isolate-part" type="button">Isolate selection</button><button id="show-parts" type="button">Show all</button></div>`;
    document.querySelector("#app")!.append(this.panel);
    const resources = document.createElement("details");
    resources.className = "project-evidence";
    resources.innerHTML = `<summary>Studies and deliverables</summary><div class="project-records"></div>`;
    this.panel.append(resources);
    this.resources = resources.querySelector(".project-records")!;
    resources.addEventListener("toggle", () => {
      if (resources.open) void this.refreshRecords();
    });
    this.tree = this.panel.querySelector("#model-tree")!;
    this.tree.addEventListener("keydown", (event) => {
      if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
      const items = Array.from(this.tree.querySelectorAll<HTMLButtonElement>(".model-node"));
      const current = items.indexOf(document.activeElement as HTMLButtonElement);
      const index =
        event.key === "Home"
          ? 0
          : event.key === "End"
            ? items.length - 1
            : Math.max(
                0,
                Math.min(items.length - 1, current + (event.key === "ArrowDown" ? 1 : -1)),
              );
      items[index]?.focus();
      event.preventDefault();
    });
    this.card = document.createElement("section");
    this.card.id = "selection-card";
    this.card.hidden = true;
    this.card.setAttribute("aria-label", "Selected part");
    this.card.innerHTML = `<div id="selection-summary"></div><details id="selection-expanded"><summary>Details</summary><div id="part-details"></div></details>`;
    document.querySelector("#viewport")!.append(this.card);
    this.details = this.card.querySelector("#part-details")!;
    this.isolationStatus = document.createElement("button");
    this.isolationStatus.id = "isolation-status";
    this.isolationStatus.hidden = true;
    this.isolationStatus.textContent = "Isolated · C to restore";
    this.isolationStatus.addEventListener("click", () => this.toggleIsolation());
    document.querySelector("#viewport")!.append(this.isolationStatus);
    this.panel
      .querySelector<HTMLInputElement>("#model-search")!
      .addEventListener("input", (event) => {
        this.filter = (event.target as HTMLInputElement).value.toLowerCase();
        this.render();
      });
    this.focus = document.createElement("div");
    this.focus.id = "part-focus";
    this.focus.setAttribute("role", "status");
    this.card.append(this.focus);
    const heartbeat = window.setInterval(() => {
      if (this.contextId)
        void fetch(`/api/viewer-contexts/${this.contextId}/heartbeat`, { method: "POST" }).catch(
          (error: unknown) => console.debug(error),
        );
    }, 30000);
    window.addEventListener("pagehide", () => window.clearInterval(heartbeat));
    trigger.addEventListener("click", () => {
      this.setOpen(this.panel.hidden);
    });
    this.panel.querySelector(".model-heading button")!.addEventListener("click", () => {
      this.setOpen(false);
    });
    this.panel.querySelector("#isolate-part")!.addEventListener("click", () => {
      this.toggleIsolation();
    });
    this.panel.querySelector("#show-parts")!.addEventListener("click", () => {
      this.hidden.clear();
      this.isolated = false;
      this.updateVisibility();
      this.render();
    });
  }

  load(workspace: string, revision: string, nodes: ModelNode[], preserveSelection = false): void {
    const retain = preserveSelection && this.workspace === workspace;
    this.historical = !preserveSelection;
    this.generation++;
    this.workspace = workspace;
    this.revision = revision;
    this.nodes = nodes;
    const available = new Set(
      nodes.filter((node) => node.kind !== "assembly").map((node) => node.id),
    );
    if (retain) {
      for (const id of this.selected) if (!available.has(id)) this.selected.delete(id);
      for (const id of this.hidden) if (!available.has(id)) this.hidden.delete(id);
      for (const id of this.isolatedIds) if (!available.has(id)) this.isolatedIds.delete(id);
      if (!this.isolatedIds.size) this.isolated = false;
    } else {
      this.selected.clear();
      this.hidden.clear();
      this.isolated = false;
    }
    this.details.replaceChildren();
    this.focus.textContent = "";
    this.selectScene(this.selected);
    this.updateVisibility();
    this.render();
    this.publish();
    void this.inspect();
    void this.refreshRecords();
  }

  setOpen(open: boolean): void {
    this.panel.hidden = !open;
    try {
      localStorage.setItem("ugde-navigation", open ? "model" : "closed");
    } catch (error) {
      console.debug("Navigation preference unavailable", error);
    }
    document.querySelector("#model-trigger")!.setAttribute("aria-expanded", String(open));
    if (open) {
      const simulation = document.querySelector<HTMLElement>("#simulation-panel");
      if (simulation) simulation.hidden = true;
      document.querySelector("#simulation-trigger")?.setAttribute("aria-expanded", "false");
      document.querySelector<HTMLElement>("#history-panel")!.hidden = true;
      document.querySelector("#history-trigger")!.setAttribute("aria-expanded", "false");
    }
    document.querySelector("#app")!.classList.toggle("sidebar-open", open);
  }

  dismissCard(): void {
    this.card.hidden = true;
  }

  toggleIsolation(): void {
    if (!this.isolated && !this.selected.size) return;
    this.isolated = !this.isolated;
    this.isolatedIds.clear();
    if (this.isolated) for (const id of this.selected) this.isolatedIds.add(id);
    this.updateVisibility();
  }

  select(id: string | null, additive = false): void {
    if (!additive) this.selected.clear();
    if (id) {
      if (additive && this.selected.has(id)) this.selected.delete(id);
      else this.selected.add(id);
    }
    this.selectScene(this.selected);
    this.render();
    this.updateVisibility();
    this.publish();
    void this.inspect();
    this.tree.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: "nearest" });
    if (id && window.innerWidth <= 700) this.setOpen(false);
  }

  private render(): void {
    this.tree.replaceChildren();
    const matching = new Set<string>();
    if (this.filter) {
      for (const node of this.nodes) {
        if (!node.path.join(" / ").toLowerCase().includes(this.filter)) continue;
        matching.add(node.id);
        let parent = node.parent_id;
        while (parent) {
          matching.add(parent);
          parent = this.nodes.find((ancestor) => ancestor.id === parent)?.parent_id ?? null;
        }
      }
    }
    const append = (parent: string | null, depth: number): void => {
      for (const node of this.nodes.filter((item) => item.parent_id === parent)) {
        if (this.filter && !matching.has(node.id)) continue;
        const row = document.createElement("div");
        row.className = "model-row";
        row.style.paddingLeft = `${depth * 14}px`;
        const button = document.createElement("button");
        button.type = "button";
        button.className = "model-node";
        button.setAttribute("role", "treeitem");
        button.setAttribute("aria-level", String(depth + 1));
        button.dataset.objectId = node.id;
        if (node.kind === "assembly")
          button.setAttribute(
            "aria-expanded",
            String(!this.collapsed.has(node.id) || Boolean(this.filter)),
          );
        button.setAttribute("aria-selected", String(this.selected.has(node.id)));
        button.title = `${node.path.join(" / ")} · ${node.id}`;
        const icon = document.createElement("span");
        icon.className = "model-marker";
        icon.textContent =
          node.kind === "assembly"
            ? this.collapsed.has(node.id)
              ? "▸"
              : "▾"
            : node.kind === "instance"
              ? "◇"
              : "◆";
        if (node.appearance) icon.style.color = node.appearance.color;
        const name = document.createElement("span");
        name.textContent = node.name;
        button.append(icon, name);
        button.addEventListener("click", (event) => {
          if (node.kind === "assembly") {
            if (this.collapsed.has(node.id)) this.collapsed.delete(node.id);
            else this.collapsed.add(node.id);
            this.render();
          } else this.select(node.id, event.shiftKey);
        });
        row.append(button);
        if (node.kind !== "assembly") {
          const hide = document.createElement("button");
          hide.type = "button";
          hide.className = "part-visibility";
          hide.setAttribute(
            "aria-label",
            `${this.hidden.has(node.id) ? "Show" : "Hide"} ${node.name}`,
          );
          hide.textContent = this.hidden.has(node.id) ? "○" : "●";
          hide.addEventListener("click", () => {
            if (this.hidden.has(node.id)) this.hidden.delete(node.id);
            else this.hidden.add(node.id);
            this.updateVisibility();
            this.render();
          });
          row.append(hide);
        }
        this.tree.append(row);
        if (node.kind === "assembly" && (!this.collapsed.has(node.id) || this.filter))
          append(node.id, depth + 1);
      }
    };
    append(null, 0);
  }

  private updateVisibility(): void {
    this.isolationStatus.hidden = !this.isolated;
    this.visibility(this.hidden, this.isolated, this.isolatedIds);
  }

  private publish(): void {
    const selection = {
      workspace_id: this.workspace,
      revision_id: this.revision,
      object_ids: [...this.selected],
    };
    const generation = ++this.generation;
    const names = this.nodes.filter((node) => this.selected.has(node.id)).map((node) => node.name);
    this.focus.textContent = names.length ? `Selected: ${names.join(", ")} · sharing focus…` : "";
    this.pending = this.pending
      .catch(() => {})
      .then(async () => {
        const response = await fetch(
          this.contextId ? `/api/viewer-contexts/${this.contextId}` : "/api/viewer-contexts",
          {
            method: this.contextId ? "PUT" : "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(selection),
          },
        );
        if (!response.ok) throw new Error("Focus sharing failed");
        const value: unknown = await response.json();
        if (
          !isRecord(value) ||
          typeof value.context_id !== "string" ||
          typeof value.selection_token !== "string"
        )
          throw new Error("Invalid focus response");
        this.contextId = value.context_id;
        if (generation === this.generation) {
          this.focus.dataset.contextId = value.context_id;
          this.focus.dataset.selectionToken = value.selection_token;
          this.focus.textContent = names.length
            ? `Selected: ${names.join(", ")} · MCP focus ready`
            : "";
        }
      })
      .catch((error: unknown) => {
        if (generation === this.generation && names.length)
          this.focus.textContent = `${names.join(", ")} · focus unavailable`;
        console.warn("Viewer selection was not shared", error);
      });
  }

  private async refreshRecords(): Promise<void> {
    const workspace = this.workspace;
    if (!workspace) return;
    try {
      const response = await fetch(`/api/workspaces/${workspace}/context`);
      const context: unknown = await response.json();
      if (workspace !== this.workspace || !isRecord(context)) return;
      this.resources.replaceChildren();
      const add = (label: string, revision: string, href?: string): void => {
        const row = document.createElement(href ? "a" : "div");
        row.textContent = `${label} · ${revision === this.revision ? "this revision" : "earlier revision"}`;
        if (row instanceof HTMLAnchorElement && href) {
          row.href = href;
          row.target = "_blank";
          row.rel = "noopener";
        }
        this.resources.append(row);
      };
      if (Array.isArray(context.recent_studies))
        for (const study of context.recent_studies) {
          if (
            isRecord(study) &&
            typeof study.state === "string" &&
            typeof study.source_revision === "string"
          )
            add(`Analysis · ${study.state}`, study.source_revision);
        }
      if (Array.isArray(context.deliverables_and_evidence))
        for (const artifact of context.deliverables_and_evidence) {
          if (
            !isRecord(artifact) ||
            typeof artifact.artifact_id !== "string" ||
            typeof artifact.source_revision !== "string" ||
            typeof artifact.media_type !== "string"
          )
            continue;
          const category = artifact.media_type.includes("zip")
            ? "Delivery package"
            : artifact.media_type.startsWith("image/")
              ? "Snapshot"
              : "Engineering evidence";
          add(
            category,
            artifact.source_revision,
            `/api/workspaces/${workspace}/artifacts/${artifact.artifact_id}`,
          );
        }
      if (!this.resources.childNodes.length)
        this.resources.textContent = "No studies or deliverables yet.";
    } catch (error) {
      console.debug("Project records unavailable", error);
    }
  }

  private async inspect(): Promise<void> {
    const selection = [...this.selected];
    const revision = this.revision;
    this.details.replaceChildren();
    this.card.hidden = selection.length === 0;
    const summary = this.card.querySelector<HTMLElement>("#selection-summary")!;
    summary.replaceChildren();
    const nodes = this.nodes.filter((node) => this.selected.has(node.id));
    const heading = document.createElement("h2");
    heading.textContent = nodes.length === 1 ? nodes[0]!.name : `${nodes.length} parts selected`;
    const swatch = document.createElement("span");
    swatch.className = "selection-swatch";
    swatch.style.background =
      nodes.length === 1 ? (nodes[0]!.appearance?.color ?? "#aeb8c4") : "#aeb8c4";
    heading.prepend(swatch);
    const path = document.createElement("p");
    path.className = "selection-path";
    path.textContent =
      nodes.length === 1
        ? nodes[0]!.path.slice(0, -1).join(" / ") || "Project root"
        : nodes.map((node) => node.name).join(", ");
    const scope = document.createElement("p");
    scope.className = "selection-scope";
    scope.textContent = nodes.some((node) => node.definition_id)
      ? "This instance · shared definition"
      : "Selected part";
    summary.append(heading, path, scope);
    if (selection.length === 1) {
      const size = this.dimensions(selection[0]!);
      if (size) {
        const dimensions = document.createElement("p");
        dimensions.textContent = size;
        dimensions.title = "Preview axis-aligned bounding dimensions";
        summary.append(dimensions);
      }
    }
    if (this.historical) {
      const historical = document.createElement("p");
      historical.className = "historical-selection";
      historical.textContent = "Historical revision · focus is pinned to this version";
      summary.append(historical);
    }
    if (selection.length !== 1) return;
    try {
      const response = await fetch(
        `/api/workspaces/${this.workspace}/revisions/${revision}/parts/${selection[0]}`,
      );
      const data: unknown = await response.json();
      if (
        revision !== this.revision ||
        [...this.selected].join() !== selection.join() ||
        !isRecord(data)
      )
        return;
      if (isRecord(data.editability) && data.editability.shared_definition === true)
        scope.textContent = "Shared definition · edits affect linked instances";
      if (Array.isArray(data.instances) && data.instances.length) {
        const quantity = document.createElement("p");
        quantity.textContent = `${data.instances.length + 1} occurrences in project`;
        summary.append(quantity);
      }
      const object = isRecord(data.object) ? data.object : {};
      if (typeof object.description === "string" && object.description) {
        const description = document.createElement("p");
        description.textContent = object.description;
        summary.append(description);
      }
      const title = document.createElement("h3");
      title.textContent = "Features and dimensions";
      const features = Array.isArray(data.features) ? data.features : [];
      const history = document.createElement("ul");
      history.className = "feature-list";
      for (const feature of features) {
        if (!isRecord(feature) || typeof feature.name !== "string") continue;
        const row = document.createElement("li");
        row.textContent = feature.name.split(".").at(-1)!.replace(/^cad_/, "").replaceAll("_", " ");
        row.title = typeof feature.id === "string" ? feature.id : "";
        history.append(row);
      }
      const properties = document.createElement("dl");
      properties.className = "part-properties";
      if (isRecord(data.parameters))
        for (const [name, quantity] of Object.entries(data.parameters)) {
          if (
            !isRecord(quantity) ||
            typeof quantity.value !== "number" ||
            typeof quantity.unit !== "string"
          )
            continue;
          const label = document.createElement("dt");
          label.textContent = name.split(".").at(-1)!.replaceAll("_", " ");
          const value = document.createElement("dd");
          value.textContent = `${new Intl.NumberFormat(undefined, { maximumFractionDigits: 4 }).format(quantity.value)} ${quantity.unit}`;
          properties.append(label, value);
        }
      this.details.append(title, history, properties);
    } catch (error) {
      console.debug("Part details unavailable", error);
    }
  }
}
