import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: './tests',
  testMatch: 'phase02-8-r1-security.browser.spec.ts',
  fullyParallel: false,
  workers: 1,
  timeout: 600_000,
  expect: { timeout: 30_000 },
  reporter: [
    ['list'],
    ['json', { outputFile: process.env.PHASE02_8_R1_PLAYWRIGHT_JSON || 'phase02-8-r1-playwright.json' }],
  ],
  use: {
    baseURL: process.env.PHASE02_8_R1_BASE_URL || 'http://127.0.0.1:13048',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    channel: 'msedge',
    ...devices['Desktop Chrome'],
  },
})
