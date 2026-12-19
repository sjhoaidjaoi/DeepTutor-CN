import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: './tests/e2e',
  testMatch: 'phase02-7-r1-usage.spec.ts',
  fullyParallel: false,
  workers: 1,
  timeout: 180_000,
  expect: { timeout: 15_000 },
  reporter: [['list'], ['json', { outputFile: 'phase02-7-r1-playwright.json' }]],
  use: {
    baseURL: process.env.PHASE02_7_R1_BASE_URL || 'http://127.0.0.1:13028',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    channel: 'msedge',
    ...devices['Desktop Chrome'],
  },
})
