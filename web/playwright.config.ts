import { defineConfig, devices } from 'playwright/test';
import { resolve } from 'node:path';

const baseURL = process.env.VANGO_E2E_BASE_URL || 'http://127.0.0.1:5999';
const startServer = process.env.VANGO_E2E_START_SERVER === '1';
const webRoot = import.meta.dirname;
const webAntdRoot = resolve(webRoot, 'apps/web-antd');

export default defineConfig({
  testDir: './e2e',
  timeout: 30_000,
  expect: { timeout: 10_000 },
  retries: process.env.CI ? 1 : 0,
  use: {
    baseURL,
    trace: 'retain-on-failure',
  },
  reporter: [['list']],
  webServer: startServer
    ? {
        command: 'pnpm exec vite --mode development --host 127.0.0.1 --port 5999',
        cwd: webAntdRoot,
        url: baseURL,
        // P00/P01 evidence must never run against an unknown, stale 5999 app.
        reuseExistingServer: false,
        // First-run dependency optimisation on this Windows workspace can
        // exceed two minutes; keep the gate cold-started instead of falling
        // back to a pre-existing dev server.
        timeout: 300_000,
      }
    : undefined,
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
});
