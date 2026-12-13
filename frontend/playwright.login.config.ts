import { defineConfig } from '@playwright/test'

// Checks the real sign-in against Keycloak. Unlike `npm run e2e` it does NOT start anything:
// bring the stack up first with `./dev.sh start` (login on). It only reads data.
export default defineConfig({
  testDir: './e2e-login',
  workers: 1,
  timeout: 60_000,
  expect: { timeout: 15_000 },
  reporter: [['list']],
  use: { baseURL: 'http://localhost:5173', channel: 'chrome', trace: 'retain-on-failure', screenshot: 'only-on-failure' },
})
