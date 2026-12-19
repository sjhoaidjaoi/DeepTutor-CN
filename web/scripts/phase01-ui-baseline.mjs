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
const chatSession =
  process.env.DEEPTUTOR_CHAT_SESSION || "unified_1796559278247_53b6e76e";
const chromePath =
  process.env.DEEPTUTOR_CHROME_PATH ||
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";

mkdirSync(screenshotDir, { recursive: true });

const pagesToCapture = [
  ["home", "/"],
  ["chat", "/chat"],
  ["chat-history", `/chat/${chatSession}`],
  ["workspace", "/space"],
  ["providers", "/settings/connections"],
  ["language-models", "/settings/llm"],
  ["task-models", "/settings/task-models"],
  ["embedding-models", "/settings/embedding"],
  ["knowledge-base", "/knowledge-bases"],
  ["learning", "/learning"],
  ["notes", "/co-writer"],
  ["calendar", "/calendar"],
  ["task-board", "/kanban"],
];

const viewports = [
  { id: "desktop", width: 1440, height: 900 },
  { id: "mobile", width: 390, height: 844 },
];

const browser = await chromium.launch({
  executablePath: chromePath,
  headless: true,
});
const results = [];
const consoleErrors = [];
const pageErrors = [];
const httpErrors = [];
const failedRequests = [];
const requestCounts = new Map();
let activeRoute = "";

async function openPage(route) {
  const page = await browser.newPage({
    colorScheme: "light",
    locale: "zh-CN",
    reducedMotion: "reduce",
  });
  page.on("console", (message) => {
    if (message.type() === "error") {
      consoleErrors.push({
        route: activeRoute,
        message: message.text(),
        location: message.location(),
      });
    }
  });
  page.on("pageerror", (error) => {
    pageErrors.push({ route: activeRoute, message: error.message });
  });
  page.on("request", (request) => {
    requestCounts.set(request.url(), (requestCounts.get(request.url()) || 0) + 1);
  });
  page.on("requestfailed", (request) => {
    failedRequests.push({
      route: activeRoute,
      url: request.url(),
      resourceType: request.resourceType(),
      navigation: request.isNavigationRequest(),
      error: request.failure()?.errorText || "unknown",
    });
  });
  page.on("response", (response) => {
    if (response.status() >= 400) {
      httpErrors.push({
        route: activeRoute,
        url: response.url(),
        status: response.status(),
      });
    }
  });
  return page;
}

for (const viewport of viewports) {
  for (const [name, route] of pagesToCapture) {
    activeRoute = `${viewport.id}:${route}`;
    const page = await openPage(route);
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    const started = performance.now();
    const response = await page.goto(`${baseUrl}${route}`, {
      waitUntil: "domcontentloaded",
      timeout: 60_000,
    });
    const navigationMs = Math.round(performance.now() - started);
    await page.waitForTimeout(2_000);
    const metrics = await page.evaluate(() => {
      const root = document.documentElement;
      const bodyText = (document.body?.innerText || "").replace(/\s+/g, " ").trim();
      const visibleButtons = [...document.querySelectorAll("button")].filter((button) => {
        const style = getComputedStyle(button);
        const rect = button.getBoundingClientRect();
        return style.visibility !== "hidden" && style.display !== "none" && rect.width > 0 && rect.height > 0;
      });
      return {
        title: document.title,
        url: location.href,
        bodyTextLength: bodyText.length,
        scrollWidth: root.scrollWidth,
        clientWidth: root.clientWidth,
        horizontalOverflow: root.scrollWidth > root.clientWidth + 1,
        visibleButtonCount: visibleButtons.length,
        disabledButtonCount: visibleButtons.filter((button) => button.disabled).length,
        backgroundColor: getComputedStyle(document.body).backgroundColor,
      };
    });
    await page.screenshot({
      path: path.join(screenshotDir, `${viewport.id}-${name}.png`),
      fullPage: false,
    });
    results.push({
      viewport,
      name,
      route,
      status: response?.status() ?? null,
      navigationMs,
      ...metrics,
    });
    await page.close();
  }
}

activeRoute = "desktop:theme";
const themePage = await openPage("/");
await themePage.setViewportSize({ width: 1440, height: 900 });
await themePage.goto(baseUrl, { waitUntil: "domcontentloaded", timeout: 60_000 });
await themePage.waitForTimeout(1_000);
const lightBackground = await themePage.evaluate(
  () => getComputedStyle(document.body).backgroundColor,
);
await themePage.screenshot({
  path: path.join(screenshotDir, "desktop-home-light-theme.png"),
  fullPage: false,
});
await themePage.emulateMedia({ colorScheme: "dark" });
await themePage.waitForTimeout(800);
const darkBackground = await themePage.evaluate(
  () => getComputedStyle(document.body).backgroundColor,
);
await themePage.screenshot({
  path: path.join(screenshotDir, "desktop-home-dark-theme.png"),
  fullPage: false,
});

activeRoute = "desktop:dialog-smoke";
await themePage.goto(`${baseUrl}/knowledge-bases`, {
  waitUntil: "domcontentloaded",
  timeout: 60_000,
});
await themePage.waitForTimeout(1_000);
const createButton = themePage.getByRole("button", { name: /New knowledge base|新建知识库/ }).first();
const dialogButtonVisible = await createButton.isVisible();
let dialogOpened = false;
let dialogClosed = false;
if (dialogButtonVisible) {
  await createButton.click();
  await themePage.waitForTimeout(500);
  dialogOpened = await themePage.getByRole("dialog").isVisible().catch(() => false);
  await themePage.keyboard.press("Escape");
  await themePage.waitForTimeout(300);
  dialogClosed = !(await themePage.getByRole("dialog").isVisible().catch(() => false));
}
await themePage.close();
await browser.close();

const repeatedRequests = [...requestCounts.entries()]
  .filter(([, count]) => count >= 8)
  .map(([url, count]) => ({ url, count }));
const blockingConsoleErrors = consoleErrors.filter(
  (item) => !String(item.location?.url || "").endsWith("/favicon.ico"),
);
const nonBlockingConsoleErrors = consoleErrors.filter(
  (item) => String(item.location?.url || "").endsWith("/favicon.ico"),
);

const navigationAborts = failedRequests.filter(
  (request) =>
    request.error === "net::ERR_ABORTED" &&
    (request.resourceType === "fetch" || request.resourceType === "xhr"),
);
const unexpectedFailedRequests = failedRequests.filter(
  (request) =>
    request.error !== "net::ERR_ABORTED" ||
    (!request.navigation &&
      !request.url.includes("/events") &&
      !request.url.includes("/stream") &&
      !request.url.includes("/ask-hint") &&
      !request.url.includes("/threads")),
);

const theme = {
  lightBackground,
  darkBackground,
  dialogButtonVisible,
  dialogOpened,
  dialogClosed,
};

const result = {
  generatedAt: new Date().toISOString(),
  baseUrl,
  browser: "Google Chrome 158.0.8127.108",
  viewports,
  pages: results,
  theme,
  consoleErrors,
  blockingConsoleErrors,
  nonBlockingConsoleErrors,
  pageErrors,
  httpErrors,
  failedRequests,
  navigationAborts,
  unexpectedFailedRequests,
  repeatedRequests,
  passed:
    results.every(
      (item) =>
        item.status === 200 &&
        item.bodyTextLength > 50 &&
        !item.horizontalOverflow,
    ) &&
    theme.dialogOpened &&
    theme.dialogClosed &&
    blockingConsoleErrors.length === 0 &&
    pageErrors.length === 0 &&
    httpErrors.length === 0 &&
    unexpectedFailedRequests.length === 0,
};

writeFileSync(
  path.join(outputDir, "ui-baseline.json"),
  `${JSON.stringify(result, null, 2)}\n`,
  "utf8",
);
console.log(JSON.stringify(result, null, 2));

if (!result.passed) process.exitCode = 1;
