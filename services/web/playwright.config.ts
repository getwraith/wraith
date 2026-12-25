import { defineConfig, devices } from "@playwright/test";

/**
 * Browser E2E specs for the running Wraith stack. Start the stack first (for
 * example `docker compose -f compose.quickstart.yaml up -d`) and run:
 *
 *   WRAITH_E2E_BASE_URL=http://localhost:8080 npx playwright test
 *
 * The suite assumes a fresh instance (no users yet) unless a setup spec is
 * skipped with WRAITH_E2E_SKIP_SETUP=1.
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: process.env.WRAITH_E2E_BASE_URL || "http://localhost:3000",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
