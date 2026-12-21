import { defineConfig } from "@playwright/test";

// One end-to-end test: the real Python server serving the built UI, driven through a demo scenario.
const PORT = 8799;

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    trace: "off",
    launchOptions: process.env.PW_CHROMIUM ? { executablePath: process.env.PW_CHROMIUM } : {},
  },
  webServer: {
    command: `cd .. && ${process.env.DIAGNOSE_PY ?? "uv run python"} -m diagnose serve --no-open --port ${PORT}`,
    url: `http://127.0.0.1:${PORT}/api/health`,
    env: { DIAGNOSE_WEB_DIST: "web/dist" },
    reuseExistingServer: false,
    timeout: 60_000,
  },
});
