import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests",
  testMatch: "phase02-9-retrieval.browser.spec.ts",
  workers: 1,
  timeout: 90_000,
  reporter: [["list"], ["json", { outputFile: process.env.P029_REPORT }]],
  use: { baseURL: process.env.P029_WEB, channel: "msedge", trace: "retain-on-failure" },
});
