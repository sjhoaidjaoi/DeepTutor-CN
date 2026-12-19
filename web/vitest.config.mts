import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

const webRoot = path.dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  resolve: {
    alias: {
      "@": webRoot,
    },
  },
  test: {
    environment: "jsdom",
    environmentOptions: {
      jsdom: { url: "http://localhost/" },
    },
    setupFiles: ["./tests/setup/rendered.ts"],
    include: ["tests/**/*.spec.ts", "tests/**/*.spec.tsx"],
    // Playwright browser suites live under tests/ as well; they use
    // @playwright/test's runner and must never be collected by Vitest.
    // They are executed by the dedicated playwright*.config.ts entry points.
    exclude: [
      "**/node_modules/**",
      "**/dist/**",
      "**/*.browser.spec.ts",
      "tests/e2e/**",
    ],
    clearMocks: true,
    restoreMocks: true,
  },
});
