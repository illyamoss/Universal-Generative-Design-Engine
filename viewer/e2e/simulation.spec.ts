import { expect, test } from "@playwright/test";

test("selects, pauses, seeks and changes simulation playback speed without changing the viewport", async ({
  page,
  request,
}) => {
  test.setTimeout(60000);
  const created = await request.post("/api/workspaces", {
    data: { idempotency_key: crypto.randomUUID() },
  });
  const workspace = (await created.json()) as { workspace_id: string; result_revision: string };
  const made = await request.post("/api/execute", {
    data: {
      workspace_id: workspace.workspace_id,
      source_revision: workspace.result_revision,
      expected_revision: workspace.result_revision,
      target_pointer: "main",
      idempotency_key: "part",
      operations: [
        {
          id: "part",
          name: "geometry.box",
          version: 1,
          arguments: { size: { value: [20, 20, 20], unit: "mm" } },
        },
      ],
    },
  });
  const result = (await made.json()) as {
    result_revision: string;
    outputs: { part: { object_id: string } };
  };
  const base = `/api/workspaces/${workspace.workspace_id}/revisions/${result.result_revision}/simulations`;
  const studies = [
    {
      execution_id: "exec_fields",
      operation_id: "heat",
      kind: "field",
      object_id: result.outputs.part.object_id,
      fields: { NDTEMP: { unit: "K", components: 1 }, DISP: { unit: "m", components: 3 } },
      measurements: { solution_adequacy: { status: "pass" } },
      frames: [{ time: 0.1 }, { time: 0.2 }],
    },
  ];
  let liveVersion = 0;
  const motionStudy = {
    execution_id: "exec_motion",
    operation_id: "motion",
    kind: "motion",
    object_id: null,
    fields: {},
    measurements: { constraint_status: "pass", collision_status: "pass" },
    frames: [],
  };
  await page.route(`**${base}**`, async (route) => {
    if (new URL(route.request().url()).pathname === base) {
      await route.fulfill({
        json: {
          workspace_id: workspace.workspace_id,
          source_revision: result.result_revision,
          studies: liveVersion
            ? [
                {
                  ...studies[0],
                  execution_id: "exec_live",
                  measurements: {
                    provisional: true,
                    preview_version: liveVersion,
                    preview_available: true,
                  },
                  frames: [{ time: 0.1 }],
                },
                ...studies,
                motionStudy,
              ]
            : [...studies, motionStudy],
          jobs: [],
        },
      });
    } else if (new URL(route.request().url()).pathname.endsWith("/exec_motion/motion")) {
      await route.fulfill({
        json: {
          workspace_id: workspace.workspace_id,
          source_revision: result.result_revision,
          simulation: {
            samples: [
              {
                time_s: 0,
                poses_mm: {
                  [result.outputs.part.object_id]: [
                    [1, 0, 0, 0],
                    [0, 1, 0, 0],
                    [0, 0, 1, 0],
                  ],
                },
              },
              {
                time_s: 2,
                poses_mm: {
                  [result.outputs.part.object_id]: [
                    [0, -1, 0, 20],
                    [1, 0, 0, 0],
                    [0, 0, 1, 0],
                  ],
                },
              },
            ],
          },
        },
      });
    } else {
      const frame = new URL(route.request().url()).searchParams.get("frame");
      await route.fulfill({
        json: {
          workspace_id: workspace.workspace_id,
          source_revision: result.result_revision,
          coordinate_unit: "m",
          time: frame === "1" ? 0.2 : 0.1,
          positions: [0, 0, 0, 0.02, 0, 0, 0, 0.02, 0, 0, 0, 0.02],
          triangles: [0, 2, 1, 0, 1, 3, 1, 2, 3, 2, 0, 3],
          fields: {
            NDTEMP: {
              components: 1,
              values:
                liveVersion === 2
                  ? [350, 360, 370, 380]
                  : frame === "1"
                    ? [310, 320, 330, 340]
                    : [300, 310, 320, 330],
            },
            DISP: { components: 3, values: [0, 0, 0, 0.001, 0, 0, 0, 0.001, 0, 0, 0, 0.001] },
          },
        },
      });
    }
  });
  await page.goto(`/#${workspace.workspace_id}`);
  await expect(page.locator("#status")).toContainText("1 object");
  const bounds = await page.locator("canvas").boundingBox();
  const panel = page.locator("#simulation-panel");
  await expect(panel).toBeVisible();
  await expect(panel).toHaveAttribute("data-time", "0.2");
  await expect(page.getByRole("button", { name: "Play simulation", exact: true })).toBeVisible();
  await page.waitForTimeout(300);
  await expect(panel).toHaveAttribute("data-time", "0.2");
  const selection = panel.locator(".simulation-list");
  await expect(selection.locator("li")).toHaveCount(2);
  await expect(panel.locator("select")).toHaveCount(0);
  await expect(page.getByLabel("Result field")).toHaveCount(0);
  await selection.locator('[data-simulation="exec_fields/heat"]').click();
  await expect(panel).toHaveAttribute("data-time", "0.1");
  await page.getByLabel("Simulation position").fill("1");
  await expect(panel).toHaveAttribute("data-time", "0.2");
  await expect(panel).toHaveAttribute("data-result", /NDTEMP · K.*340.0/);
  await page.getByLabel("Simulation position").fill("0");
  await expect(panel).toHaveAttribute("data-time", "0.1");
  await expect(page.getByRole("button", { name: "Play simulation", exact: true })).toBeVisible();
  expect(await page.locator("canvas").boundingBox()).toEqual(bounds);
  await page.getByRole("button", { name: "Stop simulation", exact: true }).click();
  await expect(panel).not.toHaveAttribute("data-result");
  await selection.locator('[data-simulation="exec_motion/motion"]').click();
  await page.getByRole("button", { name: "Playback speed 0.25×", exact: true }).click();
  await page.getByRole("button", { name: "Play simulation", exact: true }).click();
  await page.getByRole("button", { name: "Pause simulation", exact: true }).click();
  const pausedTime = await panel.getAttribute("data-time");
  await page.waitForTimeout(2200);
  await expect(panel).toHaveAttribute("data-time", pausedTime!);
  expect(Number(pausedTime)).toBeLessThan(2);
  await page.getByRole("button", { name: "Playback speed 4×", exact: true }).click();
  await page.getByRole("button", { name: "Play simulation", exact: true }).click();
  await page.waitForTimeout(1100);
  await expect(page.getByRole("button", { name: "Pause simulation", exact: true })).toBeVisible();
  expect(Number(await panel.getAttribute("data-time"))).toBeLessThan(2);
  await page.getByRole("button", { name: "Stop simulation", exact: true }).click();
  await expect(panel).not.toHaveAttribute("data-time");
  liveVersion = 1;
  const live = selection.locator('[data-simulation="exec_live/heat"]');
  await expect(live).toContainText("Live (provisional)", { timeout: 10000 });
  await expect(live).toHaveAttribute("aria-pressed", "true");
  await expect(panel).toHaveAttribute("data-result", /330.0/);
  liveVersion = 2;
  await expect(panel).toHaveAttribute("data-result", /380.0/, { timeout: 10000 });
  liveVersion = 0;
  await expect(live).toHaveCount(0, { timeout: 10000 });
  await expect(panel).not.toHaveAttribute("data-result");
  expect(await page.locator("canvas").boundingBox()).toEqual(bounds);
  await selection.locator('[data-simulation="exec_fields/heat"]').click();
  await expect(panel).toHaveAttribute("data-result", /NDTEMP/);
  const continued = await request.post("/api/execute", {
    data: {
      workspace_id: workspace.workspace_id,
      source_revision: result.result_revision,
      expected_revision: result.result_revision,
      target_pointer: "main",
      idempotency_key: crypto.randomUUID(),
      operations: [
        {
          id: "next-part",
          name: "geometry.sphere",
          version: 1,
          arguments: { radius: 2, unit: "mm" },
        },
      ],
    },
  });
  expect(continued.ok()).toBeTruthy();
  const next = (await continued.json()) as { result_revision: string };
  await expect(page.locator("#status")).toContainText(next.result_revision, { timeout: 15000 });
  await expect(panel).toBeHidden();
  await expect(panel).not.toHaveAttribute("data-result");
  await expect(page.locator("#simulation-trigger")).toHaveAttribute("aria-expanded", "false");
  await page.locator("#history-trigger").click();
  await expect(page.locator("#simulation-panel")).toBeHidden();
});
