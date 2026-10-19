import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

function record(value: unknown): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value))
    throw new Error("Invalid API object");
  return value as Record<string, unknown>;
}

function text(value: unknown): string {
  if (typeof value !== "string" || value.length === 0) throw new Error("Invalid API identifier");
  return value;
}

async function createScene(request: APIRequestContext, count: number, nested = false) {
  const created = await request.post("/api/workspaces", {
    data: { idempotency_key: crypto.randomUUID() },
  });
  expect(created.ok()).toBeTruthy();
  const workspace = record(await created.json());
  const workspaceId = text(workspace.workspace_id);
  let revisionId = text(workspace.result_revision);
  const artifacts: string[] = [];
  const objectIds: string[] = [];
  for (let index = 0; index < count; index++) {
    const id = `part-${index}`;
    const response = await request.post("/api/execute", {
      data: {
        workspace_id: workspaceId,
        source_revision: revisionId,
        expected_revision: revisionId,
        target_pointer: "main",
        idempotency_key: id,
        operations: [
          {
            id,
            name: nested ? "geometry.sphere" : "geometry.box",
            version: 1,
            arguments: nested
              ? { radius: 10 - index * 5, unit: "mm" }
              : { size: { value: [20 + index * 5, 10, 5], unit: "mm" } },
          },
        ],
      },
    });
    expect(response.ok()).toBeTruthy();
    const result = record(await response.json());
    revisionId = text(result.result_revision);
    const output = record(record(result.outputs)[id]);
    artifacts.push(text(output.artifact_id));
    objectIds.push(text(output.object_id));
  }
  return { workspaceId, revisionId, artifacts, objectIds };
}

async function open(page: Page, workspaceId: string) {
  const url = `/#${encodeURIComponent(workspaceId)}`;
  if (page.url().endsWith(url)) await page.reload();
  else await page.goto(url);
}

test("keeps the viewport clear within the minimal shell on narrow screens", async ({
  page,
  request,
}) => {
  const design = await createScene(request, 1);
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page, design.workspaceId);
  await expect(page.locator("#status")).toContainText(design.revisionId);
  await expect(page.locator("input:visible, select:visible, #inspection:visible")).toHaveCount(0);
  await expect(page.locator("#model-panel")).toBeHidden();
  await expect(page.locator("#history-panel")).toBeHidden();
  await expect(page.locator("#selection-card")).toBeHidden();
  await expect(page.locator("#theme")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "History" })).toBeVisible();
  await expect(page.getByRole("button", { name: /X-ray/i })).toHaveCount(0);
  const canvas = await page.locator("#canvas").boundingBox();
  expect(canvas?.width).toBe(390);
  expect(canvas?.height).toBe(844);
  expect(canvas?.y).toBe(0);
});

test("X toggles X-ray without adding an on-screen control", async ({ page, request }) => {
  const design = await createScene(request, 1);
  await open(page, design.workspaceId);
  const canvas = page.locator("#canvas");
  await expect(canvas).toHaveAttribute("data-xray", "false");
  const opaqueScene = await canvas.screenshot();
  await canvas.focus();
  await page.keyboard.press("x");
  await expect(canvas).toHaveAttribute("data-xray", "true");
  await expect(page.locator("#render-state")).toHaveText("X-ray · on");
  const xrayScene = await canvas.screenshot();
  expect(Buffer.compare(opaqueScene, xrayScene)).not.toBe(0);
  await page.keyboard.press("x");
  await expect(canvas).toHaveAttribute("data-xray", "false");
  await expect(page.locator("#render-state")).toHaveText("Studio preview");
});

test("hover identifies and highlights the complete engineering part", async ({ page, request }) => {
  const design = await createScene(request, 1);
  await open(page, design.workspaceId);
  await expect(page.locator("#status")).toContainText(design.revisionId);
  const canvas = page.locator("#canvas");
  const unhighlighted = await canvas.screenshot();
  await page.mouse.move(640, 360);
  await expect(canvas).toHaveAttribute("data-hovered-object", design.objectIds[0]!);
  await expect(page.getByRole("tooltip")).toHaveText("Box");
  const highlighted = await canvas.screenshot();
  expect(Buffer.compare(unhighlighted, highlighted)).not.toBe(0);
});

test("history previews immutable revisions and promotes with the current-head guard", async ({
  page,
  request,
}) => {
  const design = await createScene(request, 1);
  const original = design.revisionId;
  async function execute(
    sourceRevision: string,
    pointer: string,
    id: string,
    name: string,
    arguments_: Record<string, unknown>,
  ) {
    const response = await request.post("/api/execute", {
      data: {
        workspace_id: design.workspaceId,
        source_revision: sourceRevision,
        expected_revision: sourceRevision,
        target_pointer: pointer,
        idempotency_key: id,
        operations: [{ id, name, version: 1, arguments: arguments_ }],
      },
    });
    expect(response.ok()).toBeTruthy();
    return record(await response.json());
  }
  await execute(original, "main", "fork-history", "revision.fork", { pointer: "experiment" });
  await execute(original, "main", "add-main", "geometry.sphere", { radius: 4, unit: "mm" });
  const workspace = record(
    await (await request.get(`/api/workspaces/${design.workspaceId}`)).json(),
  );
  const mainHead = text(workspace.main_revision);
  const experiment = await execute(original, "experiment", "add-experiment", "geometry.box", {
    size: { value: [12, 8, 6], unit: "mm" },
  });
  const experimentRevision = text(experiment.result_revision);

  await open(page, design.workspaceId);
  await expect(page.locator("#status")).toContainText(mainHead);
  await page.getByRole("button", { name: "History" }).click();
  const tree = page.getByRole("tree");
  await expect(tree.locator("[role=treeitem]")).toHaveCount(4);
  await expect(tree.locator(`[data-revision-id="${experimentRevision}"]`)).toContainText(
    "experiment",
  );
  await tree.locator(`[data-revision-id="${original}"]`).click();
  await expect(page.locator("#status")).toHaveText(`Revision ${original} · 1 object · history`);
  await page.getByRole("button", { name: "Make current" }).click();
  await expect(page.locator("#status")).toHaveText(`Revision ${original} · 1 object`);
  const current = record(await (await request.get(`/api/workspaces/${design.workspaceId}`)).json());
  expect(current.main_revision).toBe(original);
  expect(record(current.pointers).experiment).toBeTruthy();
});

test("follows the system theme and supports two-finger orbit, Shift-pan and pinch zoom", async ({
  page,
  request,
}) => {
  test.setTimeout(60000);
  await page.emulateMedia({ colorScheme: "light" });
  await page.addInitScript(() => localStorage.setItem("ugde-theme", "dark"));
  const design = await createScene(request, 1);
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await open(page, design.workspaceId);
  await expect(page.locator("#status")).toContainText(design.revisionId);
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await expect(page.locator("html")).toHaveCSS("background-color", "rgb(237, 237, 237)");
  await expect(page.locator("#theme")).toHaveCount(0);
  await page.screenshot({ path: "../.data/viewer-glass-light.png" });
  await page.emulateMedia({ colorScheme: "dark" });
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.locator("html")).toHaveCSS("background-color", "rgb(26, 26, 26)");
  await page.screenshot({ path: "../.data/viewer-glass-dark.png" });
  await page.reload();
  await expect(page.locator("#status")).toContainText(design.revisionId);
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  const view = async () =>
    page.locator("canvas").evaluate((element) => {
      const canvas = element as HTMLCanvasElement;
      const position = canvas.dataset.cameraPosition!.split(",").map(Number);
      const target = canvas.dataset.cameraTarget!.split(",").map(Number);
      return { position, target, radius: Math.hypot(...position.map((n, i) => n - target[i]!)) };
    });
  const before = await view();
  await page.mouse.move(600, 400);
  await page.mouse.wheel(45, 25);
  await expect.poll(async () => (await view()).position.join()).not.toBe(before.position.join());
  const orbited = await view();
  expect(orbited.target).toEqual(before.target);
  expect(orbited.radius).toBeCloseTo(before.radius, 6);
  await page.keyboard.down("Shift");
  await page.mouse.wheel(35, 20);
  await page.keyboard.up("Shift");
  await expect.poll(async () => (await view()).target.join()).not.toBe(before.target.join());
  expect((await view()).radius).toBeCloseTo(before.radius, 6);
  const panned = await view();
  await page
    .locator("canvas")
    .dispatchEvent("wheel", { deltaY: 20, deltaMode: 0, ctrlKey: true, cancelable: true });
  await expect.poll(async () => (await view()).radius).not.toBe(panned.radius);
  expect(errors).toEqual([]);
});

test("loads every real object preview before announcing a revision", async ({ page, request }) => {
  const scene = await createScene(request, 2);
  const loaded: string[] = [];
  const errors: string[] = [];
  page.on("response", (response) => {
    if (response.url().includes("/artifacts/") && response.ok()) loaded.push(response.url());
  });
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto(`/#${scene.workspaceId}`);
  await expect(page.locator("#status")).toHaveText(`Revision ${scene.revisionId} · 2 objects`);
  for (const artifact of scene.artifacts)
    expect(loaded.some((url) => url.endsWith(artifact))).toBeTruthy();
  await expect(page.locator("#canvas")).toBeVisible();
  expect(errors).toEqual([]);
});

test("a missing later preview keeps the previous complete scene", async ({ page, request }) => {
  const previous = await createScene(request, 2);
  const broken = await createScene(request, 2);
  await page.goto(`/#${previous.workspaceId}`);
  await expect(page.locator("#status")).toHaveText(`Revision ${previous.revisionId} · 2 objects`);
  await page.route(`**/artifacts/${broken.artifacts[1]}`, (route) =>
    route.fulfill({ status: 500, body: "missing preview fixture" }),
  );
  await open(page, broken.workspaceId);
  await expect(page.locator("#status")).toContainText("An object preview could not be loaded");
  await expect(page.locator("#status")).toContainText(
    `Showing Revision ${previous.revisionId} · 2 objects`,
  );
});

test("superseded requests cannot replace the newly selected scene", async ({ page, request }) => {
  const slow = await createScene(request, 2);
  const current = await createScene(request, 1);
  const response = await request.get(
    `/api/workspaces/${slow.workspaceId}/artifacts/${slow.artifacts[0]}`,
  );
  const bytes = await response.body();
  let release: () => void = () => {};
  let markStarted: () => void = () => {};
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const started = new Promise<void>((resolve) => {
    markStarted = resolve;
  });
  let handled: Promise<void> | undefined;
  await page.route(`**/artifacts/${slow.artifacts[0]}`, (route) => {
    handled = (async () => {
      markStarted();
      await gate;
      await route.fulfill({ status: 200, contentType: "model/gltf-binary", body: bytes });
    })();
    return handled;
  });
  await page.goto("/");
  await open(page, slow.workspaceId);
  await started;
  await open(page, current.workspaceId);
  await expect(page.locator("#status")).toHaveText(`Revision ${current.revisionId} · 1 object`);
  release();
  await handled;
  await expect(page.locator("#status")).toHaveText(`Revision ${current.revisionId} · 1 object`);
});

test("loads rebuilt parameterized geometry as a new revision", async ({ page, request }) => {
  const scene = await createScene(request, 1);
  let revisionId = scene.revisionId;
  async function mutate(id: string, name: string, args: Record<string, unknown>) {
    const response = await request.post("/api/execute", {
      data: {
        workspace_id: scene.workspaceId,
        source_revision: revisionId,
        expected_revision: revisionId,
        target_pointer: "main",
        idempotency_key: id,
        operations: [{ id, name, version: 1, arguments: args }],
      },
    });
    expect(response.ok()).toBeTruthy();
    const result = record(await response.json());
    revisionId = text(result.result_revision);
    return record(record(result.outputs)[id]);
  }
  await mutate("width", "document.set_parameter", {
    name: "width",
    definition: { value: 40, unit: "mm" },
  });
  const original = await mutate("bound", "geometry.box", {
    size: { value: [{ parameter: "width" }, 10, 5], unit: "mm" },
  });
  await page.goto(`/#${scene.workspaceId}`);
  await expect(page.locator("#status")).toHaveText(`Revision ${revisionId} · 2 objects`);
  const loaded: string[] = [];
  const errors: string[] = [];
  page.on("response", (response) => {
    if (response.url().includes("/artifacts/") && response.ok()) loaded.push(response.url());
  });
  page.on("pageerror", (error) => errors.push(error.message));
  await mutate("widen", "document.set_parameter", {
    name: "width",
    definition: { value: 60, unit: "mm" },
  });
  const response = await request.get(
    `/api/workspaces/${scene.workspaceId}/revisions/${revisionId}`,
  );
  const objects = record(record(await response.json()).document).objects;
  if (!Array.isArray(objects)) throw new Error("Expected revision objects");
  const rebuilt = record(objects[1]);
  expect(rebuilt.id).toBe(original.object_id);
  expect(rebuilt.preview_artifact_id).not.toBe(original.artifact_id);
  await open(page, scene.workspaceId);
  await expect(page.locator("#status")).toHaveText(`Revision ${revisionId} · 2 objects`);
  expect(loaded.some((url) => url.endsWith(text(rebuilt.preview_artifact_id)))).toBeTruthy();
  expect(errors).toEqual([]);
});

test("keeps main until an alternative is promoted, then loads its preview", async ({
  page,
  request,
}) => {
  const scene = await createScene(request, 1);
  const snapshot = await request.get(
    `/api/workspaces/${scene.workspaceId}/revisions/${scene.revisionId}`,
  );
  const objects = record(record(await snapshot.json()).document).objects;
  if (!Array.isArray(objects)) throw new Error("Expected revision objects");
  const objectId = text(record(objects[0]).id);
  async function execute(
    id: string,
    name: string,
    args: Record<string, unknown>,
    pointer = "main",
  ) {
    const response = await request.post("/api/execute", {
      data: {
        workspace_id: scene.workspaceId,
        source_revision: scene.revisionId,
        expected_revision: scene.revisionId,
        target_pointer: pointer,
        idempotency_key: id,
        operations: [{ id, name, version: 1, arguments: args }],
      },
    });
    expect(response.ok()).toBeTruthy();
    return record(await response.json());
  }
  await execute("fork", "revision.fork", { pointer: "wide" });
  const alternative = await execute(
    "widen",
    "document.set_width",
    { object_id: objectId, width: 40, unit: "mm" },
    "wide",
  );
  await page.goto(`/#${scene.workspaceId}`);
  await expect(page.locator("#status")).toHaveText(`Revision ${scene.revisionId} · 1 object`);
  const loaded: string[] = [];
  page.on("response", (response) => {
    if (response.url().includes("/artifacts/") && response.ok()) loaded.push(response.url());
  });
  await execute("promote", "revision.promote", {
    revision_id: text(alternative.result_revision),
  });
  await open(page, scene.workspaceId);
  await expect(page.locator("#status")).toHaveText(
    `Revision ${text(alternative.result_revision)} · 1 object`,
  );
  const previewId = text(record(record(alternative.outputs).widen).artifact_id);
  expect(loaded.some((url) => url.endsWith(previewId))).toBeTruthy();
  const original = await request.get(
    `/api/workspaces/${scene.workspaceId}/artifacts/${scene.artifacts[0]}`,
  );
  expect(original.ok()).toBeTruthy();
});

test("loads the final complete batch revision and its current previews", async ({
  page,
  request,
}) => {
  const scene = await createScene(request, 0);
  const response = await request.post("/api/execute", {
    data: {
      workspace_id: scene.workspaceId,
      source_revision: scene.revisionId,
      expected_revision: scene.revisionId,
      target_pointer: "main",
      idempotency_key: "batch",
      operations: [
        {
          id: "first",
          name: "geometry.box",
          version: 1,
          arguments: { size: { value: [20, 10, 5], unit: "mm" } },
        },
        {
          id: "widen",
          name: "document.set_width",
          version: 1,
          arguments: {
            object_id: { result: "first", output: "object" },
            width: 30,
            unit: "mm",
          },
        },
        {
          id: "second",
          name: "geometry.sphere",
          version: 1,
          arguments: { radius: 3, unit: "mm" },
        },
      ],
    },
  });
  expect(response.ok()).toBeTruthy();
  const result = record(await response.json());
  const outputs = record(result.outputs);
  const loaded: string[] = [];
  const errors: string[] = [];
  page.on("response", (item) => {
    if (item.url().includes("/artifacts/") && item.ok()) loaded.push(item.url());
  });
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto(`/#${scene.workspaceId}`);
  await expect(page.locator("#status")).toHaveText(
    `Revision ${text(result.result_revision)} · 2 objects`,
  );
  for (const id of ["widen", "second"])
    expect(loaded.some((url) => url.endsWith(text(record(outputs[id]).artifact_id)))).toBeTruthy();
  expect(loaded.some((url) => url.endsWith(text(record(outputs.first).artifact_id)))).toBeFalsy();
  expect(errors).toEqual([]);
});

test("loads native CAD arrays and split solids as a complete revision", async ({
  page,
  request,
}) => {
  test.skip(process.env.UGDE_REQUIRE_OCC !== "1", "Requires the qualified OpenCASCADE worker");
  const created = await request.post("/api/workspaces", {
    data: { idempotency_key: crypto.randomUUID() },
  });
  expect(created.ok()).toBeTruthy();
  const workspace = record(await created.json());
  const workspaceId = text(workspace.workspace_id);
  const revision = text(workspace.result_revision);
  const reference = (result: string) => ({ result, output: "object" });
  const response = await request.post("/api/execute", {
    data: {
      workspace_id: workspaceId,
      source_revision: revision,
      expected_revision: revision,
      target_pointer: "main",
      idempotency_key: "native-cad",
      operations: [
        {
          id: "box",
          name: "geometry.cad_box",
          version: 1,
          arguments: { size: { value: [20, 20, 10], unit: "mm" } },
        },
        {
          id: "shell",
          name: "geometry.cad_shell",
          version: 1,
          arguments: {
            object_id: reference("box"),
            faces: [{ center: [10, 10, 10], expected_count: 1 }],
            thickness: -2,
            unit: "mm",
          },
        },
        {
          id: "array",
          name: "geometry.cad_linear_array",
          version: 1,
          arguments: {
            object_id: reference("shell"),
            count: 3,
            step: { value: [25, 0, 0], unit: "mm" },
          },
        },
        {
          id: "other",
          name: "geometry.cad_box",
          version: 1,
          arguments: { size: { value: [20, 20, 10], unit: "mm" } },
        },
        {
          id: "split",
          name: "geometry.cad_split",
          version: 1,
          arguments: {
            object_id: reference("other"),
            plane: { origin: { value: [7, 0, 0], unit: "mm" }, normal: [1, 0, 0] },
          },
        },
        {
          id: "move",
          name: "geometry.cad_translate",
          version: 1,
          arguments: {
            object_id: reference("split"),
            translation: { value: [0, 40, 0], unit: "mm" },
          },
        },
      ],
    },
  });
  expect(response.ok()).toBeTruthy();
  const result = record(await response.json());
  expect(result.status).toBe("succeeded");
  const outputs = record(result.outputs);
  expect(record(record(outputs.array).measurements).solid_count).toBe(3);
  expect(record(record(outputs.move).measurements).solid_count).toBe(2);
  const artifacts = [
    text(record(outputs.array).artifact_id),
    text(record(outputs.move).artifact_id),
  ];
  const loaded: string[] = [];
  const errors: string[] = [];
  page.on("response", (item) => {
    if (item.url().includes("/artifacts/") && item.ok()) loaded.push(item.url());
  });
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto(`/#${workspaceId}`);
  await expect(page.locator("#status")).toHaveText(
    `Revision ${text(result.result_revision)} · 2 objects`,
  );
  for (const artifact of artifacts)
    expect(loaded.some((url) => url.endsWith(artifact))).toBeTruthy();
  await expect(page.locator("#canvas")).toBeVisible();
  expect(errors).toEqual([]);
});

test("loads a prescribed CAD joint configuration as separate parts", async ({ page, request }) => {
  test.skip(process.env.UGDE_REQUIRE_OCC !== "1", "Requires the qualified OpenCASCADE worker");
  const created = record(
    await (
      await request.post("/api/workspaces", { data: { idempotency_key: crypto.randomUUID() } })
    ).json(),
  );
  const workspaceId = text(created.workspace_id);
  let revisionId = text(created.result_revision);
  const parts: string[] = [];
  for (const id of ["base", "arm"]) {
    const response = await request.post("/api/execute", {
      data: {
        workspace_id: workspaceId,
        source_revision: revisionId,
        expected_revision: revisionId,
        target_pointer: "main",
        idempotency_key: id,
        operations: [
          {
            id,
            name: "geometry.cad_box",
            version: 1,
            arguments: { size: { value: [20, 5, 5], unit: "mm" } },
          },
        ],
      },
    });
    expect(response.ok()).toBeTruthy();
    const result = record(await response.json());
    revisionId = text(result.result_revision);
    parts.push(text(record(record(result.outputs)[id]).object_id));
  }
  const response = await request.post("/api/execute", {
    data: {
      workspace_id: workspaceId,
      source_revision: revisionId,
      expected_revision: revisionId,
      target_pointer: "main",
      idempotency_key: "assembly",
      operations: [
        {
          id: "assembly",
          name: "assembly.define",
          version: 1,
          arguments: {
            unit: "mm",
            root_id: parts[0],
            parts: parts.map((object_id, index) => ({
              object_id,
              frames: [{ name: "mount", origin: index === 0 ? [20, 0, 0] : [0, 0, 0] }],
            })),
            joints: [
              {
                id: "hinge",
                kind: "revolute",
                parent_id: parts[0],
                child_id: parts[1],
                parent_frame: "mount",
                child_frame: "mount",
                unit: "deg",
                position: 90,
                lower: -180,
                upper: 180,
              },
            ],
          },
        },
      ],
    },
  });
  expect(response.ok()).toBeTruthy();
  const result = record(await response.json());
  await page.goto(`/#${workspaceId}`);
  await expect(page.locator("#status")).toHaveText(
    `Revision ${text(result.result_revision)} · 2 objects`,
  );
  await expect(page.locator("canvas")).toBeVisible();
});

test("X-ray clicks cycle through enclosed parts without changing normal selection", async ({
  page,
  request,
}) => {
  test.setTimeout(60000);
  const design = await createScene(request, 2, true);
  await open(page, design.workspaceId);
  await expect(page.locator("#status")).toContainText(design.revisionId);
  const canvas = page.locator("#canvas");
  await page.mouse.click(640, 360);
  await expect(canvas).toHaveAttribute("data-selected-objects", design.objectIds[0]!);
  await page.mouse.click(640, 360);
  await expect(canvas).toHaveAttribute("data-selected-objects", design.objectIds[0]!);
  await page.keyboard.press("x");
  await page.mouse.click(640, 360);
  await page.mouse.click(640, 360);
  await expect(canvas).toHaveAttribute("data-selected-objects", design.objectIds[1]!);
  await page.mouse.click(640, 360);
  await expect(canvas).toHaveAttribute("data-selected-objects", design.objectIds[0]!);
  await page.keyboard.press("x");
  await page.mouse.click(640, 360);
  await expect(canvas).toHaveAttribute("data-selected-objects", design.objectIds[0]!);
});
