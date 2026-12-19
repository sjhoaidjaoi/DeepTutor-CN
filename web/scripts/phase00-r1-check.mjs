#!/usr/bin/env node

import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { chromium } from "@playwright/test";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(scriptDir, "..", "..");
const outputDir = path.join(repoRoot, "docs-cn", "phase-00-r1");
const screenshotDir = path.join(outputDir, "screenshots");
const baseUrl = process.env.DEEPTUTOR_WEB_URL || "http://127.0.0.1:3782";
const chromePath =
  process.env.DEEPTUTOR_CHROME_PATH ||
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const chatSession = "unified_1796559278247_53b6e76e";

mkdirSync(screenshotDir, { recursive: true });

const browser = await chromium.launch({
  executablePath: chromePath,
  headless: true,
});
const context = await browser.newContext({
  colorScheme: "light",
  locale: "zh-CN",
  viewport: { width: 1440, height: 1000 },
});
const page = await context.newPage();

const consoleErrors = [];
const pageErrors = [];
const httpErrors = [];
const failedRequests = [];

page.on("console", (message) => {
  if (message.type() === "error") consoleErrors.push(message.text());
});
page.on("pageerror", (error) => pageErrors.push(error.message));
page.on("response", (response) => {
  if (response.status() >= 400) {
    httpErrors.push({ url: response.url(), status: response.status() });
  }
});
page.on("requestfailed", (request) => {
  failedRequests.push({
    url: request.url(),
    error: request.failure()?.errorText || "unknown",
  });
});

async function capture(route, screenshotName) {
  const response = await page.goto(`${baseUrl}${route}`, {
    waitUntil: "domcontentloaded",
    timeout: 60_000,
  });
  await page.waitForTimeout(1_500);
  await page.screenshot({
    path: path.join(screenshotDir, screenshotName),
    fullPage: false,
  });
  const details = await page.evaluate(() => ({
    title: document.title,
    url: location.href,
    bodyText: (document.body?.innerText || "").replace(/\s+/g, " ").slice(0, 30_000),
    backgroundColor: getComputedStyle(document.body).backgroundColor,
  }));
  return { route, status: response?.status() ?? null, ...details };
}

const pages = [];
pages.push(await capture("/", "home-light.png"));
await page.emulateMedia({ colorScheme: "dark" });
await page.waitForTimeout(800);
const darkHome = await page.evaluate(() => ({
  backgroundColor: getComputedStyle(document.body).backgroundColor,
  colorScheme: getComputedStyle(document.documentElement).colorScheme,
}));
await page.screenshot({
  path: path.join(screenshotDir, "home-dark.png"),
  fullPage: false,
});
await page.emulateMedia({ colorScheme: "light" });

pages.push(await capture("/settings/connections", "providers.png"));
pages.push(await capture("/settings/llm", "language-models.png"));
pages.push(await capture("/settings/task-models", "task-models.png"));
pages.push(await capture("/settings/embedding", "embedding-models.png"));
pages.push(await capture(`/chat/${chatSession}`, "chat-multiturn.png", 2_500));
pages.push(await capture("/knowledge-bases/phase00-r1-smoke", "knowledge-base.png", 2_500));

const sensitiveInputs = await page.evaluate(() =>
  [...document.querySelectorAll("input")].filter((input) => input.type === "password").length,
);

const result = {
  generatedAt: new Date().toISOString(),
  baseUrl,
  chromeExecutable: chromePath,
  chatSession,
  pages: pages.map((item) => ({
    route: item.route,
    status: item.status,
    title: item.title,
    url: item.url,
    backgroundColor: item.backgroundColor,
    bodyContainsChineseThreadAnswer: item.bodyText.includes("线程安全"),
    bodyContainsKnowledgeFact: item.bodyText.includes("R1-ORBIT-731"),
    bodyMentionsDashScope: item.bodyText.includes("DashScope"),
  })),
  darkHome,
  passwordInputCount: sensitiveInputs,
  consoleErrors,
  pageErrors,
  httpErrors,
  failedRequests,
  unexpectedFailedRequests: failedRequests.filter(
    (request) => request.error !== "net::ERR_ABORTED",
  ),
  passed:
    pages.every((item) => item.status === 200) &&
    consoleErrors.length === 0 &&
    pageErrors.length === 0 &&
    httpErrors.length === 0 &&
    failedRequests.every((request) => request.error === "net::ERR_ABORTED"),
};

writeFileSync(
  path.join(outputDir, "web-regression.json"),
  `${JSON.stringify(result, null, 2)}\n`,
  "utf8",
);
console.log(JSON.stringify(result, null, 2));
await browser.close();

if (!result.passed) process.exitCode = 1;
