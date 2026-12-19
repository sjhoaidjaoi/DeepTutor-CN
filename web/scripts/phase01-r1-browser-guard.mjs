import assert from "node:assert/strict";
import { chromium } from "@playwright/test";

if (process.env.DEEPTUTOR_REGRESSION_MODE !== "OFFLINE") {
  throw new Error("Run this check through the Phase 01-R1 offline launcher");
}

const origin = "http://phase01-r1-ui.invalid";
const counts = { navigation: 0, background: 0, blocked: 0, websockets: 0 };
const browser = await chromium.launch({
  executablePath: "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
  headless: true,
  args: [
    "--disable-breakpad",
    "--disable-crash-reporter",
    "--disable-features=Crashpad",
  ],
});
try {
  const context = await browser.newContext({ serviceWorkers: "block" });
  await context.routeWebSocket(/.*/, (socket) => {
    counts.websockets++;
    return socket.close();
  });
  await context.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.origin === origin && url.pathname === "/") {
      counts.navigation++;
      return route.fulfill({ status: 200, contentType: "text/html", body: "<h1>Offline fixture</h1>" });
    }
    if (url.origin === origin && url.pathname === "/api/task-model") {
      counts.background++;
      return route.fulfill({ json: { source: "fixture" } });
    }
    counts.blocked++;
    return route.abort("blockedbyclient");
  });
  const page = await context.newPage();
  await page.goto(origin);
  const actual = await page.evaluate(async () => {
    const response = await fetch("/api/task-model");
    const attemptedProxy = await fetch("http://127.0.0.1:3782/fixture-denied")
      .then(() => "allowed", () => "blocked");
    const socketResult = await new Promise((resolve) => {
      const socket = new WebSocket("ws://phase01-r1-ui.invalid/fixture-denied");
      socket.onopen = () => resolve("allowed");
      socket.onclose = () => resolve("blocked");
    });
    return { fixture: await response.json(), attemptedProxy, socketResult };
  });
  assert.deepEqual(actual, { fixture: { source: "fixture" }, attemptedProxy: "blocked", socketResult: "blocked" });
  assert.equal(counts.navigation, 1);
  assert.equal(counts.background, 1);
  assert.ok(counts.blocked >= 1);
  assert.equal(counts.websockets, 1);
  console.log(JSON.stringify({ mode: "OFFLINE", counts }));
} finally {
  await browser.close();
}
