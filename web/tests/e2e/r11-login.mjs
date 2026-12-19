// Invoked by scripts.r11_browser. Credentials arrive over stdin only.
import { chromium, expect } from "@playwright/test";
import { readFileSync } from "node:fs";

const { password, site } = JSON.parse(readFileSync(0, "utf8"));
const browser = await chromium.launch({ channel: "msedge", headless: true });
try {
  const context = await browser.newContext();
  const page = await context.newPage();
  await context.route("**/*", route => {
    const url = new URL(route.request().url());
    return url.hostname === "127.0.0.1" ? route.continue() : route.abort();
  });
  await page.goto(site + "/login");
  await page.locator("#username").fill("operator");
  await page.locator("#password").fill(password);
  const login = page.waitForResponse(r => new URL(r.url()).pathname === "/api/auth/login");
  await page.locator("form button[type=submit]").click();
  expect((await login).status()).toBe(200);
  await page.waitForURL(/\/chat/);
  const probe = await page.context().newPage();
  await probe.goto(site + "/api/auth/status");
  const status = () => probe.evaluate(async () => (await fetch("/api/auth/status")).json());
  expect((await status()).authenticated).toBe(true);
  console.log("Playwright Edge login and chat navigation OK");
  await expect.poll(async () => (await status()).authenticated, {timeout: 20000}).toBe(false);
  expect(await probe.evaluate(async () => (await fetch("/api/notebooks")).status)).toBe(401);
  await page.goto(site + "/chat");
  await page.waitForURL(/\/login/);
  console.log("Revoked cookie rejected, login visible after reload");
} finally {
  await browser.close();
}
