#!/usr/bin/env node

import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { chromium } from "@playwright/test";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(scriptDir, "..", "..");
const outputDir = path.join(repoRoot, "docs-cn", "phase-00");
const screenshotDir = path.join(outputDir, "screenshots");
const baseUrl = process.env.DEEPTUTOR_WEB_URL || "http://127.0.0.1:3782";
const chromePath =
  process.env.DEEPTUTOR_CHROME_PATH ||
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";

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
const failedRequests = [];
const httpErrors = [];

page.on("console", (message) => {
  if (message.type() === "error") {
    consoleErrors.push(message.text());
  }
});
page.on("pageerror", (error) => {
  pageErrors.push(error.message);
});
page.on("requestfailed", (request) => {
  failedRequests.push({
    url: request.url(),
    error: request.failure()?.errorText || "unknown",
  });
});
page.on("response", (response) => {
  if (response.status() >= 400) {
    httpErrors.push({ url: response.url(), status: response.status() });
  }
});

async function capture(route, screenshotName, waitMs = 1200) {
  const response = await page.goto(`${baseUrl}${route}`, {
    waitUntil: "domcontentloaded",
    timeout: 60_000,
  });
  await page.waitForTimeout(waitMs);
  await page.screenshot({
    path: path.join(screenshotDir, screenshotName),
    fullPage: false,
  });

  const details = await page.evaluate(() => {
    const links = [...document.querySelectorAll("a[href]")]
      .map((anchor) => ({
        href: anchor.getAttribute("href") || "",
        text: (anchor.textContent || "").replace(/\s+/g, " ").trim(),
      }))
      .filter((item) => item.href && item.text);
    const normalize = (value) =>
      (value || "").replace(/\s+/g, " ").trim().slice(0, 20_000);
    return {
      title: document.title,
      url: location.href,
      bodyText: normalize(document.body?.innerText),
      backgroundColor: getComputedStyle(document.body).backgroundColor,
      links,
    };
  });

  return {
    route,
    status: response?.status() ?? null,
    ...details,
  };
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

pages.push(await capture("/settings", "settings.png"));
pages.push(await capture("/settings#llm", "language-models.png"));
pages.push(await capture("/learning", "learning.png"));
pages.push(await capture("/knowledge-bases", "knowledge-bases.png"));

const result = {
  generatedAt: new Date().toISOString(),
  baseUrl,
  chromeExecutable: chromePath,
  pages: pages.map(({ links, ...rest }) => ({
    ...rest,
    navigationLinkCount: links.length,
    navigationHrefs: [...new Set(links.map((link) => link.href))].slice(0, 100),
  })),
  darkHome,
  consoleErrors,
  pageErrors,
  failedRequests,
  unexpectedFailedRequests: failedRequests.filter(
    (request) => request.error !== "net::ERR_ABORTED",
  ),
  httpErrors,
  passed:
    pages.every((item) => item.status === 200) &&
    pageErrors.length === 0 &&
    httpErrors.length === 0 &&
    failedRequests.every((request) => request.error === "net::ERR_ABORTED"),
};

writeFileSync(
  path.join(outputDir, "browser-evidence.json"),
  `${JSON.stringify(result, null, 2)}\n`,
  "utf8",
);

console.log(JSON.stringify(result, null, 2));
await browser.close();

if (!result.passed) {
  process.exitCode = 1;
}
