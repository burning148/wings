import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig, devices } from "@playwright/test";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const repoRoot = path.resolve(__dirname, "..");
const backendDir = path.join(repoRoot, "backend");
const frontendDistDir = path.join(__dirname, "dist");

const E2E_PORT = 8019;
const E2E_BASE_URL = `http://127.0.0.1:${E2E_PORT}`;
const E2E_DATABASE_URL =
  process.env.WINGS_EVAL_DATABASE_URL ??
  process.env.DATABASE_URL ??
  "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval";

function resolveWebServerCommand(): string {
  const candidates = [
    path.join(backendDir, ".venv", "Scripts", "python.exe"),
    path.join(backendDir, ".venv", "bin", "python"),
    ...(process.platform === "win32"
      ? ["d:\\project\\wings\\backend\\.venv\\Scripts\\python.exe"]
      : []),
  ];
  const pythonExe = candidates.find((candidate) => fs.existsSync(candidate));
  if (pythonExe) {
    return `"${pythonExe}" -m wings.api.bootstrap`;
  }
  return "uv run python -m wings.api.bootstrap";
}

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 45_000,
  expect: {
    timeout: 15_000,
  },
  reporter: [["list"], ["html", { open: "never", outputFolder: "playwright-report" }]],
  use: {
    baseURL: E2E_BASE_URL,
    trace: "retain-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
  webServer: {
    command: resolveWebServerCommand(),
    cwd: backendDir,
    url: `${E2E_BASE_URL}/readyz`,
    reuseExistingServer: false,
    timeout: 60_000,
    env: {
      ...process.env,
      APP_ENV: "local",
      APP_HOST: "127.0.0.1",
      APP_PORT: String(E2E_PORT),
      APP_WORKERS: "1",
      ALLOW_SANDBOX_RESET: "true",
      DEMO_ACCESS_TOKEN: "",
      WINGS_USE_FAKE_PROVIDER: "true",
      DATABASE_URL: E2E_DATABASE_URL,
      FRONTEND_DIST_DIR: frontendDistDir,
      CONFIG_DIR: path.join(repoRoot, "config"),
      PYTHONPATH: path.join(backendDir, "src"),
    },
  },
});
