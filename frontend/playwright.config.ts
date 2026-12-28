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
      command: `"${python}" fake_model.py`,
      cwd: path.join(__dirname, "e2e"),
      url: "http://127.0.0.1:8099/v1/models",
      reuseExistingServer: false,
    },
    {
      command: `"${python}" -m uvicorn app.main:app --port 8000`,
      cwd: backend,
      // The model settings point at the fake: tests must never reach the provider or use the
      // key configured in backend/.env (G36).
      env: {
        DATA_DIR: mkdtempSync(path.join(tmpdir(), "autobi-e2e-")),
        MAX_UPLOAD_MB: "1",
        NVIDIA_API_KEY: "fake-e2e-key",
        NVIDIA_BASE_URL: "http://127.0.0.1:8099/v1",
        NVIDIA_MODEL: "fake-model",
        LLM_FALLBACKS: "[]",
        LLM_SDK_MAX_RETRIES: "0",
        LLM_COOLDOWN_SECONDS: "0",
        CHAT_RATE_LIMIT_PER_MINUTE: "1000",
      },
      url: "http://127.0.0.1:8000/health",
      reuseExistingServer: false,
    },
    { command: "npm run start", url: "http://localhost:3000", reuseExistingServer: false },
  ],
});
