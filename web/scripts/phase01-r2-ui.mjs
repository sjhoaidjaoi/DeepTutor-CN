#!/usr/bin/env node

import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { chromium } from "@playwright/test";

const baseUrl = process.env.R2_FRONTEND_URL;
const sessionId = process.env.R2_SESSION_ID;
const outputDir = process.env.R2_UI_OUTPUT_DIR;
const screenshotDir = path.join(outputDir, "screenshots");
const chromePath =
  process.env.DEEPTUTOR_CHROME_PATH ||
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
if (!baseUrl || !sessionId || !outputDir) {
  throw new Error("R2_FRONTEND_URL, R2_SESSION_ID and R2_UI_OUTPUT_DIR are required");
}
mkdirSync(screenshotDir, { recursive: true });

const pagesToCapture = [
  ["home", "/"],
  ["chat", "/chat"],
  ["chat-history", `/chat/${encodeURIComponent(sessionId)}`],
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

const consoleErrors = [];
const pageErrors = [];
const httpErrors = [];
const failedRequests = [];
const blockedExternalRequests = [];
const unexpectedWebSockets = [];
const pageResults = [];
const browser = await chromium.launch({
  executablePath: chromePath,
  headless: true,
  args: [
    "--host-resolver-rules=MAP * 0.0.0.0, EXCLUDE 127.0.0.1, EXCLUDE localhost",
    "--disable-breakpad",
    "--disable-crash-reporter",
    "--disable-features=Crashpad",
  ],
});
const context = await browser.newContext({
  locale: "zh-CN",
  reducedMotion: "reduce",
  serviceWorkers: "block",
});
const frontend = new URL(baseUrl);
await context.route("**/*", async (route) => {
  const url = new URL(route.request().url());
  const local =
    ["127.0.0.1", "localhost", "::1"].includes(url.hostname) &&
    String(url.port || (url.protocol === "https:" ? "443" : "80")) ===
      String(frontend.port || "80");
  if (local) return route.continue();
  blockedExternalRequests.push(url.toString());
  return route.abort("blockedbyclient");
});
await context.routeWebSocket(/.*/, async (socket) => {
  const url = new URL(socket.url());
  if (["127.0.0.1", "localhost", "::1"].includes(url.hostname)) {
    return socket.connectToServer();
  }
  unexpectedWebSockets.push(url.toString());
  await socket.close();
});

let activeRoute = "";
const page = await context.newPage();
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
page.on("response", (response) => {
  if (response.status() >= 400) {
    httpErrors.push({ route: activeRoute, url: response.url(), status: response.status() });
  }
});
page.on("requestfailed", (request) => {
  const failure = request.failure()?.errorText || "unknown";
  if (failure !== "net::ERR_ABORTED") {
    failedRequests.push({ route: activeRoute, url: request.url(), failure });
  }
});

for (const viewport of viewports) {
  await page.setViewportSize({ width: viewport.width, height: viewport.height });
  for (const colorScheme of ["light", "dark"]) {
    await page.emulateMedia({ colorScheme });
    for (const [name, route] of pagesToCapture) {
      activeRoute = `${viewport.id}:${colorScheme}:${route}`;
      const response = await page.goto(`${baseUrl}${route}`, {
        waitUntil: "domcontentloaded",
        timeout: 60_000,
      });
      await page.waitForTimeout(
        route.includes("/chat/") ? 1_800 : 2_500,
      );
      const metrics = await page.evaluate(() => {
        const root = document.documentElement;
        const bodyText = (document.body?.innerText || "").replace(/\s+/g, " ").trim();
        return {
          title: document.title,
          url: location.href,
          bodyTextLength: bodyText.length,
          bodyText: bodyText.slice(0, 12_000),
          scrollWidth: root.scrollWidth,
          clientWidth: root.clientWidth,
          horizontalOverflow: root.scrollWidth > root.clientWidth + 1,
          background: getComputedStyle(document.body).backgroundColor,
          codeBlockTheme: root.dataset.codeBlockTheme || "",
        };
      });
      await page.screenshot({
        path: path.join(
          screenshotDir,
          `${viewport.id}-${name}${colorScheme === "dark" ? "-dark" : ""}.png`,
        ),
        fullPage: false,
      });
      pageResults.push({
        viewport,
        colorScheme,
        name,
        route,
        status: response?.status() ?? null,
        ...metrics,
      });
    }
  }
}

await page.emulateMedia({ colorScheme: "light" });
await page.setViewportSize({ width: 1440, height: 900 });
activeRoute = "desktop:model-selector";
await page.goto(`${baseUrl}/chat/${encodeURIComponent(sessionId)}`, {
  waitUntil: "domcontentloaded",
});
await page.waitForTimeout(1_500);

activeRoute = "desktop:modelgo-promo";
const promo = page.locator('[role="region"]').filter({ hasText: /ModelGo/i }).first();
const promoVisible = await promo.isVisible().catch(() => false);
let promoDismissed = false;
let promoPersisted = false;
if (promoVisible) {
  await promo.getByRole("button").last().click();
  await page.waitForTimeout(300);
  promoDismissed = !(await promo.isVisible().catch(() => false));
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForTimeout(700);
  promoPersisted =
    (await page.evaluate(() =>
      localStorage.getItem("deeptutor.modelgo_sidebar_promo_dismissed_v1"),
    )) === "1";
}

activeRoute = "desktop:model-selector";
const selector = page.locator('button[aria-label="Select model"]').first();
const selectorVisible = await selector.isVisible().catch(() => false);
let modelSwitched = false;
let selectedLabel = "";
if (selectorVisible) {
  await selector.click();
  const alt = page.locator('[aria-label*="R2 Alt Model"]').first();
  if (await alt.isVisible().catch(() => false)) {
    await alt.click();
    await page.waitForTimeout(700);
    selectedLabel = (await selector.innerText()).replace(/\s+/g, " ").trim();
    modelSwitched =
      selectedLabel.includes("R2 Alt Model") ||
      selectedLabel.includes("r2-alt-model");
  }
}
await page.screenshot({
  path: path.join(screenshotDir, "desktop-model-selector.png"),
  fullPage: false,
});

activeRoute = "desktop:sidebar-history";
const sidebarHistory = page
  .locator("aside")
  .first()
  .getByText(/R2 fixture model response/i)
  .first();
const sidebarHistoryVisible = await sidebarHistory.isVisible().catch(() => false);

activeRoute = "desktop:notebook-code-theme";
await page.evaluate(() => {
  localStorage.setItem("deeptutor.code-block-theme", "dracula");
});
await page.reload({ waitUntil: "domcontentloaded" });
await page.waitForTimeout(700);
const hydratedCodeTheme = await page.evaluate(
  () => document.documentElement.dataset.codeBlockTheme || "",
);
await page.screenshot({
  path: path.join(screenshotDir, "desktop-notebook-code-theme.png"),
  fullPage: false,
});

const blockingConsoleErrors = consoleErrors.filter(
  (item) => !String(item.location?.url || "").endsWith("/favicon.ico"),
);
const sessionBody = pageResults.find(
  (item) =>
    item.viewport.id === "desktop" &&
    item.colorScheme === "light" &&
    item.name === "chat-history",
)?.bodyText || "";
const result = {
  generatedAt: new Date().toISOString(),
  baseUrl,
  sessionId,
  screenshots: screenshotDir,
  pageCount: pageResults.length,
  pages: pageResults,
  interactions: {
    selectorVisible,
    modelSwitched,
    selectedLabel,
    sidebarHistoryVisible,
    hydratedCodeTheme,
    promoVisible,
    promoDismissed,
    promoPersisted,
    sessionContainsFakeAnswer: sessionBody.includes("R2 fixture model response"),
  },
  consoleErrors,
  blockingConsoleErrors,
  pageErrors,
  httpErrors,
  failedRequests,
  blockedExternalRequests,
  unexpectedWebSockets,
  passed:
    pageResults.every(
      (item) =>
        item.status === 200 &&
        item.bodyTextLength > 50 &&
        !item.horizontalOverflow,
    ) &&
    selectorVisible &&
    modelSwitched &&
    sidebarHistoryVisible &&
    hydratedCodeTheme === "dracula" &&
    promoVisible &&
    promoDismissed &&
    promoPersisted &&
    sessionBody.includes("R2 fixture model response") &&
    blockingConsoleErrors.length === 0 &&
    pageErrors.length === 0 &&
    httpErrors.length === 0 &&
    failedRequests.length === 0 &&
    unexpectedWebSockets.length === 0,
};
writeFileSync(
  path.join(outputDir, "ui-regression.json"),
  `${JSON.stringify(result, null, 2)}\n`,
  "utf8",
);
console.log(JSON.stringify({
  passed: result.passed,
  pageCount: result.pageCount,
  interactions: result.interactions,
  blockingConsoleErrors: result.blockingConsoleErrors.length,
  pageErrors: result.pageErrors.length,
  httpErrors: result.httpErrors.length,
  failedRequests: result.failedRequests.length,
  blockedExternalRequests: result.blockedExternalRequests.length,
}));
await browser.close();
if (!result.passed) process.exitCode = 1;
