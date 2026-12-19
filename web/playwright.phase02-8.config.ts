import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: './tests',
  testMatch: 'phase02-8-multimodal.browser.spec.ts',
  fullyParallel: false,
  workers: 1,
  timeout: 300_000,
  expect: { timeout: 20_000 },
  reporter: [
    ['list'],
    ['json', { outputFile: process.env.PHASE02_8_PLAYWRIGHT_JSON || 'phase02-8-playwright.json' }],
  ],
  use: {
    baseURL: process.env.PHASE02_8_BASE_URL || 'http://127.0.0.1:13038',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    channel: 'msedge',
    ...devices['Desktop Chrome'],
  },
})
