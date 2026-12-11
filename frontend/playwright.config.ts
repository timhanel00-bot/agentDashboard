/**
 * End-to-end walk-through (`make e2e`): the built app on the fake runtime, driven in headless
 * Chromium with real pointer events. Not part of `make check`.
 *
 *   E2E_HOME   state directory for the run (wiped first; default: a temp dir)
 *   E2E_PORT   port of the app (default 8750)
 *   E2E_REUSE  set to reuse an already running app on that port instead of starting one
 *   E2E_SHOTS  directory for screenshots of the main screens (none when unset)
 */
import { defineConfig } from '@playwright/test';
import os from 'node:os';
import path from 'node:path';

const port = Number(process.env.E2E_PORT ?? 8750);
const home = process.env.E2E_HOME ?? path.join(os.tmpdir(), `agentDashboard-e2e-${port}`);
process.env.E2E_HOME = home;
const root = path.resolve(import.meta.dirname, '..');

export default defineConfig({
  testDir: 'e2e',
  timeout: 120_000,
  expect: { timeout: 10_000 },
  workers: 1,
  fullyParallel: false,
  reporter: [['list']],
  outputDir: path.join(home, 'test-results'),
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    viewport: { width: 1366, height: 768 },
    trace: 'retain-on-failure',
  },
  webServer: {
    // A fresh state directory and the fake runtime only (TEROK_PYTHON= disables terok).
    command: `rm -rf "${home}" && mkdir -p "${home}" && exec "${root}/bin/agentDashboard" --port ${port} --log-level warning`,
    url: `http://127.0.0.1:${port}/api/health`,
    reuseExistingServer: Boolean(process.env.E2E_REUSE),
    timeout: 60_000,
    env: {
      AGENT_DASHBOARD_HOME: home,
      TEROK_PYTHON: '',
      PYTHONDONTWRITEBYTECODE: '1',
      // sharing.spec.ts shares files it creates under <home>/sources; the home directory stays
      // allowed for the path picker as before.
      AGENT_DASHBOARD_FS_ROOTS: [path.join(home, 'sources'), os.homedir()].join(path.delimiter),
      // Never the computeMCP gateway of this computer: an empty configuration path and a port
      // nothing listens on (compute.spec.ts answers the bridge API from a fixture).
      AGENT_DASHBOARD_COMPUTEMCP_CONFIG: path.join(home, 'no-computemcp'),
      AGENT_DASHBOARD_COMPUTEMCP_URL: 'http://127.0.0.1:9',
    },
    stdout: 'ignore',
    stderr: 'pipe',
  },
});
