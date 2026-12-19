#!/usr/bin/env node

import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { chromium } from "@playwright/test";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(scriptDir, "..", "..");
const outputDir = path.join(repoRoot, "docs-cn", "phase-01");
const screenshotDir = path.join(outputDir, "screenshots");
const baseUrl = process.env.DEEPTUTOR_WEB_URL || "http://127.0.0.1:3782";
const chromePath =
  process.env.DEEPTUTOR_CHROME_PATH ||
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const kbName = "phase01-web-upload";
const fixture = path.join(
  repoRoot,
  "docs-cn",
  "phase-01",
  "test-fixtures",
  "web-upload-facts.md",
);

mkdirSync(screenshotDir, { recursive: true });

const browser = await chromium.launch({
  executablePath: chromePath,
  headless: true,
});
const page = await browser.newPage({
  viewport: { width: 1440, height: 900 },
  locale: "zh-CN",
  reducedMotion: "reduce",
});

const consoleErrors = [];
const pageErrors = [];
const httpErrors = [];
page.on("console", (message) => {
  if (message.type() === "error") consoleErrors.push(message.text());
});
page.on("pageerror", (error) => pageErrors.push(error.message));
page.on("response", (response) => {
  if (response.status() >= 400) {
    httpErrors.push({ url: response.url(), status: response.status() });
  }
});

await page.goto(`${baseUrl}/knowledge-bases`, {
  waitUntil: "domcontentloaded",
  timeout: 60_000,
});
await page.waitForTimeout(1_000);

const existing = await page.request.get(
  `${baseUrl}/api/knowledge-bases`,
);
const existingBodies = await existing.json();
const alreadyExists = Array.isArray(existingBodies)
  ? existingBodies.some((item) => item?.name === kbName)
  : false;

if (!alreadyExists) {
  const newButton = page
    .getByRole("button", { name: /New knowledge base|新建知识库/ })
    .first();
  await newButton.click();
  const dialog = page.getByRole("dialog");
  await dialog.waitFor({ state: "visible", timeout: 10_000 });
  await dialog.getByPlaceholder(/project-papers/).fill(kbName);
  await dialog.locator('input[type="file"]').first().setInputFiles(fixture);
  await page.waitForTimeout(300);
  await dialog.getByRole("button", { name: /^Create$/ }).click();
  await page.waitForTimeout(1_000);
}

let metadata;
for (let attempt = 0; attempt < 45; attempt += 1) {
  const response = await page.request.get(
    `${baseUrl}/api/knowledge-bases/${encodeURIComponent(kbName)}`,
  );
  if (response.ok()) {
    metadata = await response.json();
    if (metadata?.status === "ready") break;
  }
  await page.waitForTimeout(1_000);
}

await page.goto(
  `${baseUrl}/knowledge-bases/${encodeURIComponent(kbName)}`,
  { waitUntil: "domcontentloaded", timeout: 60_000 },
);
await page.waitForTimeout(1_500);
await page.screenshot({
  path: path.join(screenshotDir, "web-upload-knowledge-base.png"),
  fullPage: false,
});

const searchResponse = await page.request.get(
  `${baseUrl}/api/knowledge-bases/${encodeURIComponent(kbName)}?query=${encodeURIComponent("WINDWARD-KOALA-482")}`,
);
const detail = searchResponse.ok() ? await searchResponse.json() : null;

const result = {
  generatedAt: new Date().toISOString(),
  kbName,
  fixture,
  alreadyExisted: alreadyExists,
  metadata,
  detail,
  consoleErrors,
  pageErrors,
  httpErrors,
  passed:
    metadata?.status === "ready" &&
    metadata?.statistics?.rag_initialized === true &&
    metadata?.metadata?.embedding_status === "ready" &&
    metadata?.metadata?.embedding_dim === 1024 &&
    consoleErrors.length === 0 &&
    pageErrors.length === 0 &&
    httpErrors.length === 0,
};

writeFileSync(
  path.join(outputDir, "web-upload-evidence.json"),
  `${JSON.stringify(result, null, 2)}\n`,
  "utf8",
);
console.log(JSON.stringify(result, null, 2));
await browser.close();

if (!result.passed) process.exitCode = 1;
