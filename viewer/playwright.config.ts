import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  workers: 1,
  use: {
    baseURL: "http://127.0.0.1:15173",
    headless: true,
    launchOptions: { args: ["--enable-unsafe-swiftshader"] },
  },
  webServer: [
    {
      command: "../.venv/bin/uvicorn design_engine.api.server:app --host 127.0.0.1 --port 18000",
      url: "http://127.0.0.1:18000/api/capabilities",
      env: { UGDE_DATA_DIR: "../.data/browser-tests" },
      timeout: 30000,
    },
    {
      command: "npm run dev -- --config vite.e2e.config.ts --port 15173 --strictPort",
      url: "http://127.0.0.1:15173",
      timeout: 30000,
    },
  ],
});
