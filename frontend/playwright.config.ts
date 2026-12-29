import { defineConfig } from "@playwright/test";
import { resolve } from "node:path";

// End-to-end tests against the real app with deterministic fake models (backend/tests/e2e_server.py).
// Uses the installed Microsoft Edge (no browser download). Run: npm run e2e
const API_PORT = 8011;
const WEB_PORT = 5180;
const E2E_DATA = resolve(import.meta.dirname, "../data/e2e");
const PY = resolve(import.meta.dirname, process.platform === "win32" ? "../backend/.venv/Scripts/python.exe" : "../backend/.venv/bin/python");
const SERVER = resolve(import.meta.dirname, "../backend/tests/e2e_server.py");

export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: { baseURL: `http://localhost:${WEB_PORT}`, channel: "msedge", reducedMotion: "reduce", viewport: { width: 1400, height: 950 }, trace: "retain-on-failure" },
  webServer: [
    { command: `"${PY}" "${SERVER}" "${E2E_DATA}" ${API_PORT}`,
      url: `http://127.0.0.1:${API_PORT}/v1/health`, timeout: 240_000, reuseExistingServer: false },
    { command: `npx vite --port ${WEB_PORT} --strictPort`, url: `http://localhost:${WEB_PORT}`, env: { API_URL: `http://127.0.0.1:${API_PORT}` },
      timeout: 60_000, reuseExistingServer: false },
  ],
});
