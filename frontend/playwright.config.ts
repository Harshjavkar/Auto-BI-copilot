import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { defineConfig, devices } from "@playwright/test";

const backend = path.join(__dirname, "..", "backend");
const python = path.join(backend, ".venv", "Scripts", "python.exe");

// Starts its own backend on a throwaway data folder, so it never touches real datasets.
export default defineConfig({
  testDir: "e2e",
  workers: 1, // the tests share one backend
  forbidOnly: true,
  use: { baseURL: "http://localhost:3000", trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: devices["Desktop Chrome"] }],
  webServer: [
    {
      command: `"${python}" -m uvicorn app.main:app --port 8000`,
      cwd: backend,
      env: { DATA_DIR: mkdtempSync(path.join(tmpdir(), "autobi-e2e-")), MAX_UPLOAD_MB: "1" },
      url: "http://127.0.0.1:8000/health",
      reuseExistingServer: false,
    },
    { command: "npm run start", url: "http://localhost:3000", reuseExistingServer: false },
  ],
});
