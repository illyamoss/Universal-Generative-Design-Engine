import { expect, test, type APIRequestContext } from "@playwright/test";

interface Design {
  workspace_id: string;
  result_revision: string;
}
async function mutate(
  request: APIRequestContext,
  design: Design,
  name: string,
  arguments_: Record<string, unknown>,
  object?: Record<string, unknown>,
) {
  const id = crypto.randomUUID();
  const response = await request.post("/api/execute", {
    data: {
      workspace_id: design.workspace_id,
      source_revision: design.result_revision,
      expected_revision: design.result_revision,
      target_pointer: "main",
      idempotency_key: id,
      operations: [{ id, name, version: 1, arguments: arguments_, ...(object ? { object } : {}) }],
    },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  const result = (await response.json()) as {
    result_revision: string;
    outputs: Record<string, { object_id?: string }>;
  };
  design.result_revision = result.result_revision;
  return result.outputs[id]?.object_id ?? "";
}
async function namedDesign(request: APIRequestContext) {
  const created = await request.post("/api/workspaces", {
    data: { idempotency_key: crypto.randomUUID(), name: "FPV frame" },
  });
  const design = (await created.json()) as Design;
  const group = await mutate(request, design, "document.create_group", { name: "Frame assembly" });
  const part = await mutate(
    request,
    design,
    "geometry.box",
    { size: { value: [20, 10, 5], unit: "mm" } },
    { name: "Front-left arm", parent_id: group, color: "#b15d3f" },
  );
  return { design, group, part };
}

test("named hierarchy, click selection and explicit MCP focus synchronize without selecting on drag", async ({
  page,
  request,
}) => {
  test.setTimeout(75000);
  const { design, part } = await namedDesign(request);
  await page.goto(`/#${design.workspace_id}`);
  await expect(page.locator("#status")).toContainText(design.result_revision);
  await page.mouse.move(640, 360);
  await expect(page.getByRole("tooltip")).toHaveText("Front-left arm");
  await page.mouse.click(640, 360);
  await expect(page.locator("#canvas")).toHaveAttribute("data-selected-objects", part);
  await expect(page.locator("#part-focus")).toContainText("MCP focus ready");
  const contextId = await page.locator("#part-focus").getAttribute("data-context-id");
  const context = (await (
    await request.get(`/api/workspaces/${design.workspace_id}/context?context_id=${contextId}`)
  ).json()) as { focus_details: { object: { id: string; label: string } }[] };
  expect(context.focus_details[0]?.object).toMatchObject({ id: part, label: "Front-left arm" });
  await page.getByRole("button", { name: "Model", exact: true }).click();
  await expect(page.getByRole("treeitem", { name: "Front-left arm" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await expect(page.getByRole("treeitem", { name: "Frame assembly" })).toBeVisible();
  await expect(page.locator("#part-details")).toContainText("box");
  await expect(page.locator("#part-details")).toContainText("20 mm");
  await page.screenshot({ path: "test-results/project-browser.png" });
  await page.mouse.move(800, 500);
  await page.mouse.down();
  await page.mouse.move(850, 520);
  await page.mouse.up();
  await expect(page.locator("#canvas")).toHaveAttribute("data-selected-objects", part);
  const oldToken = await page.locator("#part-focus").getAttribute("data-selection-token");
  await mutate(request, design, "document.configure_object", {
    object_id: part,
    name: "Refined front-left arm",
  });
  await expect(page.locator("#status")).toContainText(design.result_revision, { timeout: 15000 });
  await expect(page.locator("#canvas")).toHaveAttribute("data-selected-objects", part);
  await expect(page.locator("#part-focus")).toContainText(
    "Refined front-left arm · MCP focus ready",
  );
  await expect(page.locator("#part-focus")).not.toHaveAttribute("data-selection-token", oldToken!);
  await page.keyboard.press("Escape");
  await expect(page.locator("#canvas")).toHaveAttribute("data-selected-objects", "");
});

test("authored colors update live and visibility and X-ray remain temporary", async ({
  page,
  request,
}) => {
  test.setTimeout(90000); // Multiple controlled screenshots under software WebGL.
  const { design, part } = await namedDesign(request);
  await page.goto(`/#${design.workspace_id}`);
  await expect(page.locator("#status")).toContainText(design.result_revision);
  await page.mouse.move(1100, 700);
  const firstColor = await page.locator("#canvas").screenshot();
  await mutate(request, design, "appearance.set", { object_ids: [part], color: "#315d9c" });
  await expect(page.locator("#status")).toContainText(design.result_revision, { timeout: 15000 });
  const secondColor = await page.locator("#canvas").screenshot();
  expect(Buffer.compare(firstColor, secondColor)).not.toBe(0);
  await page.getByRole("button", { name: "Model", exact: true }).click();
  await page.getByRole("treeitem", { name: "Front-left arm" }).click();
  await expect(page.locator("#part-focus")).toContainText("MCP focus ready");
  await page.getByRole("button", { name: "Hide Front-left arm" }).click();
  const hidden = await page.locator("#canvas").screenshot();
  expect(Buffer.compare(secondColor, hidden)).not.toBe(0);
  await page.getByRole("button", { name: "Show all", exact: true }).click();
  await expect(page.getByRole("button", { name: "Hide Front-left arm" })).toBeVisible();
  await page.keyboard.press("x");
  await expect(page.locator("#canvas")).toHaveAttribute("data-xray", "true");
  await page.keyboard.press("x");
  await expect(page.locator("#canvas")).toHaveAttribute("data-xray", "false");
  await expect(page.locator("#status")).toContainText(design.result_revision);
});

test("historical preview restores the matching model names and colors", async ({
  page,
  request,
}) => {
  test.setTimeout(60000);
  const { design, part } = await namedDesign(request);
  const previous = design.result_revision;
  await mutate(request, design, "document.configure_object", {
    object_id: part,
    name: "Revised arm",
    color: "#315d9c",
  });
  await page.goto(`/#${design.workspace_id}`);
  await expect(page.locator("#status")).toContainText(design.result_revision);
  await page.getByRole("button", { name: "Model", exact: true }).click();
  const current = page.getByRole("treeitem", { name: "Revised arm" });
  await expect(current.locator(".model-marker")).toHaveCSS("color", "rgb(49, 93, 156)");
  await page.getByRole("button", { name: "History", exact: true }).click();
  await page.locator(`[data-revision-id="${previous}"]`).click();
  await expect(page.locator("#status")).toContainText(`${previous} · 1 object · history`, {
    timeout: 15000,
  });
  await page.getByRole("button", { name: "Model", exact: true }).click();
  const old = page.getByRole("treeitem", { name: "Front-left arm" });
  await expect(old).toBeVisible();
  await expect(old.locator(".model-marker")).toHaveCSS("color", "rgb(177, 93, 63)");
  await expect(page.locator("#canvas")).toHaveAttribute("data-selected-objects", "");
});

test("a project can open before any geometry exists", async ({ page, request }) => {
  const response = await request.post("/api/workspaces", {
    data: { idempotency_key: crypto.randomUUID(), name: "Empty design" },
  });
  const design = (await response.json()) as Design;
  await mutate(request, design, "document.create_group", { name: "Airframe" });
  await page.goto(`/#${design.workspace_id}`);
  await expect(page.locator("#status")).toContainText("0 objects");
  await page.getByRole("button", { name: "Model", exact: true }).click();
  await expect(page.getByRole("treeitem", { name: "Airframe" })).toBeVisible();
});

test("minimal dock, selection card and reversible keyboard isolation", async ({
  page,
  request,
}) => {
  test.setTimeout(90000);
  const { design, part } = await namedDesign(request);
  const other = await mutate(
    request,
    design,
    "geometry.box",
    {
      size: { value: [5, 5, 5], unit: "mm" },
    },
    { name: "Rear mount" },
  );
  await page.goto(`/#${design.workspace_id}`);
  await expect(page.locator("#status")).toContainText(design.result_revision);
  await expect(page.locator("#selection-card")).toBeHidden();
  const full = await page.locator("#canvas").boundingBox();
  await page.getByRole("button", { name: "Model", exact: true }).click();
  const docked = await page.locator("#canvas").boundingBox();
  expect(docked).toEqual(full);
  await page.getByRole("treeitem", { name: "Front-left arm" }).click();
  await expect(page.locator("#selection-card")).toBeVisible();
  await expect(page.locator("#selection-summary")).toContainText("20 × 10 × 5 mm");
  await expect(page.locator("#selection-expanded")).not.toHaveAttribute("open", "");
  await page.getByRole("button", { name: "Hide Rear mount", exact: true }).click();
  await page.keyboard.press("c");
  await expect(page.locator("#canvas")).toHaveAttribute("data-visible-objects", part);
  await expect(page.locator("#canvas")).toHaveAttribute("data-isolated", "true");
  await page.keyboard.press("Escape");
  await expect(page.locator("#selection-card")).toBeHidden();
  await expect(page.locator("#canvas")).toHaveAttribute("data-visible-objects", part);
  await page.keyboard.press("c");
  await expect(page.locator("#canvas")).toHaveAttribute("data-isolated", "false");
  await expect(page.locator("#canvas")).toHaveAttribute("data-visible-objects", part);
  await page.getByRole("button", { name: "Show all", exact: true }).click();
  await expect(page.locator("#canvas")).toHaveAttribute("data-visible-objects", `${part},${other}`);
  await page.getByRole("treeitem", { name: "Front-left arm" }).click();
  await page.getByRole("treeitem", { name: "Rear mount" }).click({ modifiers: ["Shift"] });
  await expect(page.locator("#selection-summary")).toContainText("2 parts selected");
  await page.getByRole("searchbox", { name: "Search parts" }).fill("c");
  await expect(page.locator("#canvas")).toHaveAttribute("data-isolated", "false");
  await page.getByRole("searchbox", { name: "Search parts" }).fill("");
  await page.getByRole("button", { name: "History", exact: true }).click();
  await expect(page.locator("#model-panel")).toBeHidden();
  await expect(page.locator("#history-panel")).toBeVisible();
  await page.getByRole("button", { name: "Model", exact: true }).click();
  await expect(page.locator("#history-panel")).toBeHidden();
  await page.setViewportSize({ width: 600, height: 800 });
  await page.getByRole("treeitem", { name: "Front-left arm" }).click();
  await expect(page.locator("#model-panel")).toBeHidden();
  await expect(page.locator("#selection-card")).toBeVisible();
  await page.screenshot({ path: "test-results/minimal-selection-card.png" });
});

test("glass help and floating cards dismiss outside without swallowing the first click", async ({
  page,
  request,
}) => {
  test.setTimeout(75000);
  const { design, part } = await namedDesign(request);
  await page.goto(`/#${design.workspace_id}`);
  await expect(page.locator("#status")).toContainText(design.result_revision);

  const help = page.locator("#shortcut-help");
  const helpButton = help.locator("summary");
  await expect
    .poll(() => helpButton.evaluate((element) => getComputedStyle(element).backdropFilter))
    .toContain("blur");
  await helpButton.click();
  await expect(help).toHaveAttribute("open", "");
  await expect
    .poll(() =>
      page.locator("#hint").evaluate((element) => getComputedStyle(element).backdropFilter),
    )
    .toContain("blur");

  const workspaceTrigger = page.locator("#workspace-trigger");
  await workspaceTrigger.click();
  await expect(help).not.toHaveAttribute("open", "");
  await expect(page.locator("#workspace-menu")).toBeVisible();
  await page.locator("#new-workspace").click();
  await expect(page.locator("#create-form")).toBeVisible();
  await page.getByRole("button", { name: "History", exact: true }).click();
  await expect(page.locator("#workspace-menu")).toBeHidden();
  await expect(page.locator("#history-panel")).toBeVisible();
  await page.getByRole("button", { name: "History", exact: true }).click();
  await expect(page.locator("#history-panel")).toBeHidden();

  const modelTrigger = page.getByRole("button", { name: "Model", exact: true });
  await modelTrigger.click();
  await expect(page.locator("#model-panel")).toBeVisible();
  const simulationTrigger = page.getByRole("button", { name: "Simulation", exact: true });
  await simulationTrigger.click();
  await expect(page.locator("#model-panel")).toBeHidden();
  await expect(page.locator("#simulation-panel")).toBeVisible();
  await simulationTrigger.click();
  await expect(page.locator("#simulation-panel")).toBeHidden();
  await modelTrigger.click();
  await expect(page.locator("#model-panel")).toBeVisible();
  await page.getByRole("treeitem", { name: "Front-left arm" }).click();
  await expect(page.locator("#selection-card")).toBeVisible();
  await workspaceTrigger.click();
  await expect(page.locator("#selection-card")).toBeHidden();
  await expect(page.locator("#canvas")).toHaveAttribute("data-selected-objects", part);
  await expect(page.locator("#workspace-menu")).toBeVisible();
  await workspaceTrigger.click();
  await expect(page.locator("#workspace-menu")).toBeHidden();
});
