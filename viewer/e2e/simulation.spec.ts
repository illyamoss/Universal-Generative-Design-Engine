import { expect, test } from "@playwright/test";

test("shows fields, native time playback and restores design without resizing the viewport", async ({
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
                time_s: 0.2,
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
  await page.locator("#simulation-trigger").click();
  await page.getByLabel("Simulation study").selectOption("exec_fields/heat");
  await expect(page.locator(".simulation-legend")).toContainText("NDTEMP · K");
  await expect(page.locator("[data-time-label]")).toContainText("0.10000");
  await page.getByText("Display options", { exact: true }).click();
  await page.getByLabel("Deformation scale").fill("5");
  await page.getByLabel("Play simulation").click();
  await expect(page.locator("[data-time-label]")).toContainText("0.20000");
  await expect(page.locator(".simulation-legend")).toContainText("340.0");
  expect(await page.locator("canvas").boundingBox()).toEqual(bounds);
  await page.getByLabel("Result field").selectOption("DISP");
  await page.getByLabel("Vectors", { exact: true }).check();
  await page.getByLabel("Cutaway", { exact: true }).check();
  await page.screenshot({ path: "../.data/simulation-viewer-test.png" });
  await page.getByLabel("Simulation study").selectOption("exec_motion/motion");
  await page.getByLabel("Play simulation").click();
  await expect(page.locator("[data-time-label]")).toContainText("0.20000");
  await expect(page.locator("[data-message]")).toContainText("collisions: pass");
  await page.getByLabel("Simulation study").selectOption({ label: "Design geometry" });
  await expect(page.locator(".simulation-legend")).toBeEmpty();
  liveVersion = 1;
  await expect(page.locator("[data-message]")).toContainText("LIVE", { timeout: 10000 });
  liveVersion = 2;
  await expect(page.locator(".simulation-legend")).toContainText("380.0", { timeout: 10000 });
  liveVersion = 0;
  await expect(page.locator("[data-message]")).not.toContainText("LIVE", { timeout: 10000 });
  expect(await page.locator("canvas").boundingBox()).toEqual(bounds);
  await page.locator("#history-trigger").click();
  await expect(page.locator("#simulation-panel")).toBeHidden();
});
