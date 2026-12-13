import { defineConfig } from '@playwright/test'

// End-to-end tests drive the real UI against a real backend. They start their OWN servers on
// separate ports (backend 8100, frontend 5199) with login switched off and the in-memory store,
// so they never touch your development data. They use the Chrome installed on the machine.
const API = 'http://localhost:8100'
const WEB = 'http://localhost:5199'

export default defineConfig({
  testDir: './e2e',
  // The ontology draft is shared by everyone, so tests must run one at a time.
  workers: 1,
  fullyParallel: false,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: [['list'], ['html', { open: 'never' }]],
  use: {
    baseURL: WEB,
    channel: 'chrome',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  webServer: [
    {
      command: '.venv/bin/uvicorn app.main:app --port 8100',
      cwd: '../backend',
      url: `${API}/api/health`,
      env: { EASY_AUTH: 'off', EASY_STORE: 'memory' },
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: 'npx vite --port 5199 --strictPort',
      url: WEB,
      env: { VITE_AUTH: 'off', API_URL: API },
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
})
