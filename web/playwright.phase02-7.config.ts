import { defineConfig } from '@playwright/test'
import fs from 'node:fs'

const BASE_URL = process.env.WEB_BASE_URL || 'http://127.0.0.1:13027'
const EDGE_PATH = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe'
const CHROME_PATH = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'
const EXECUTABLE = fs.existsSync(EDGE_PATH) ? EDGE_PATH : CHROME_PATH

export default defineConfig({
  testDir: './tests/e2e',
  testMatch: '**/phase02-7-usage.spec.ts',
  fullyParallel: false,
  workers: 1,
  timeout: 90_000,
  reporter: [['list']],
  use: {
    baseURL: BASE_URL,
    headless: true,
    launchOptions: { executablePath: EXECUTABLE },
  },
})
