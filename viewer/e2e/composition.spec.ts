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

async function createScene(request: APIRequestContext, count: number) {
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
            name: "geometry.box",
            version: 1,
            arguments: { size: { value: [20 + index * 5, 10, 5], unit: "mm" } },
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
  await page.getByRole("textbox", { name: "Workspace ID" }).fill(workspaceId);
  await page.getByRole("button", { name: "Open", exact: true }).click();
}

test("keeps inspection reachable on a narrow viewport", async ({ page, request }) => {
  const scene = await createScene(request, 1);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await open(page, scene.workspaceId);

  const panel = page.locator("#inspection");
  await expect(panel).toBeVisible();
  const panelBox = await panel.boundingBox();
  const canvasBox = await page.locator("canvas").boundingBox();
  expect(panelBox).not.toBeNull();
  expect(canvasBox).not.toBeNull();
  expect(panelBox!.x).toBeGreaterThan(0);
  expect(panelBox!.y).toBeGreaterThan(100);
  expect(panelBox!.y + panelBox!.height).toBeLessThan(844);
  expect(canvasBox!.width).toBe(390);
  expect(canvasBox!.height).toBe(844);
  await expect(page.getByLabel("Selected object", { exact: true })).toBeVisible();
  await expect(page.getByLabel("Show analysis field")).toBeVisible();
});

test("inspection controls isolate, clip and reset when a revision loads", async ({
  page,
  request,
}) => {
  const scene = await createScene(request, 2);
  await page.goto("/");
  await open(page, scene.workspaceId);
  await expect(page.locator("#status")).toContainText(scene.revisionId);
  const initialCanvas = await page.locator("canvas").screenshot();
  const selected = page.getByLabel("Selected object", { exact: true });
  const options = selected.locator("option");
  await expect(options).toHaveCount(3);
  const value = await options.nth(1).getAttribute("value");
  if (!value) throw new Error("Object option has no identifier");
  await selected.selectOption(value);
  await page.getByLabel("Isolate selected object").check();
  await page.getByLabel("Clipping axis").selectOption("X");
  await page.getByLabel("Clipping position in millimeters").fill("8");
  await expect
    .poll(async () => Buffer.compare(initialCanvas, await page.locator("canvas").screenshot()))
    .not.toBe(0);
  await page.getByLabel("Camera view").selectOption("Top");
  await page.getByRole("button", { name: "Fit design" }).click();
  await expect(page.locator("canvas")).toBeVisible();
  await page.getByRole("button", { name: "Open", exact: true }).click();
  await expect(page.locator("#status")).toContainText(scene.revisionId);
  await expect(page.getByLabel("Isolate selected object")).not.toBeChecked();
  await expect(page.getByLabel("Clipping axis")).toHaveValue("");
  await expect(selected).toHaveValue("");
});

test("loads a revision-pinned analysis surface and can clear it", async ({ page, request }) => {
  const scene = await createScene(request, 1);
  await page.route("**/api/inspect", async (route) => {
    const body = record(route.request().postDataJSON());
    expect(body.source_revision).toBe(scene.revisionId);
    const operation = record(body.operation);
    expect(operation.name).toBe("inspection.result_overlay");
    const arguments_ = record(operation.arguments);
    expect(arguments_.field).toBe("NDTEMP");
    expect(arguments_.analysis_execution_id).toBe("thermal-run");
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        status: "succeeded",
        outputs: {
          overlay: {
            artifact_id: scene.artifacts[0],
            measurements: {
              field: "NDTEMP",
              component_name: "NDTEMP",
              field_unit: "K",
              visible_field_range: [300, 400],
            },
          },
        },
      }),
    });
  });
  await page.goto(`/#${scene.workspaceId}`);
  await expect(page.locator("#status")).toContainText(scene.revisionId);
  const fields = await page
    .getByLabel("Analysis field", { exact: true })
    .locator("option")
    .allTextContents();
  expect(fields).toContain("Pressure");
  expect(fields).toContain("Velocity");
  const objectId = scene.objectIds[0];
  if (!objectId) throw new Error("Expected one selected object");
  await page.getByLabel("Selected object", { exact: true }).selectOption(objectId);
  await page.getByLabel("Analysis execution ID").fill("thermal-run");
  await page.getByLabel("Analysis field", { exact: true }).selectOption("NDTEMP");
  await page.getByRole("button", { name: "Show analysis field" }).click();
  await expect(page.getByLabel("Analysis field status")).toContainText("NDTEMP.NDTEMP · K");
  await expect(page.getByLabel("Field legend")).toBeVisible();
  await page.getByRole("button", { name: "Clear analysis field" }).click();
  await expect(page.getByLabel("Field legend")).toBeHidden();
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
  await expect(page.getByLabel("Selected object", { exact: true }).locator("option")).toHaveCount(
    3,
  );
  await expect(page.locator("canvas")).toBeVisible();
});
