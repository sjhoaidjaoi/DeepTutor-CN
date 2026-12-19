const { chromium } = require("playwright");
(async () => {
  const browser = await chromium.launch({ channel: process.env.SHOT_CHANNEL || "msedge" });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const base = process.env.WEB_BASE_URL || "http://127.0.0.1:3782";
  await page.goto(`${base}/login`, { waitUntil: "domcontentloaded", timeout: 60000 }).catch(() => {});
  await page.waitForTimeout(2000);
  console.log("login url:", page.url());
  await page.screenshot({ path: process.env.SHOT_PATH || "06-desktop-login.png" });
  await browser.close();
})().catch((e) => { console.error(e.message); process.exit(1); });
