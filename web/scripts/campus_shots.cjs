// Screenshot harness for the campus beta UI verification.
// Usage: node web/scripts/campus_shots.cjs [outDir]
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

const OUT = process.argv[2] || path.join(__dirname, "..", "..", "artifacts", "ui-shots");
const BASE = process.env.SHOT_BASE || "http://127.0.0.1:3782";

async function launch() {
  for (const channel of ["msedge", "chrome"]) {
    try {
      return await chromium.launch({ channel, headless: true });
    } catch (err) {
      console.log(`channel ${channel} unavailable: ${err.message.split("\n")[0]}`);
    }
  }
  throw new Error("no browser channel available");
}

async function shot(page, name) {
  const file = path.join(OUT, `${name}.png`);
  await page.screenshot({ path: file, fullPage: false });
  console.log(`saved ${file}`);
}

(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await launch();
  const errors = [];

  const desktop = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await desktop.newPage();
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(msg.text().slice(0, 300));
  });
  page.on("pageerror", (err) => errors.push(`pageerror: ${String(err).slice(0, 300)}`));

  await page.goto(BASE, { waitUntil: "domcontentloaded", timeout: 60000 });
  await page.waitForTimeout(2500);
  console.log("landed on:", page.url());
  await shot(page, "01-desktop-home");

  const bodyText = await page.innerText("body").catch(() => "");
  console.log("body head:", bodyText.replace(/\s+/g, " ").slice(0, 240));

  // Try the chat surface.
  await page.goto(`${BASE}/chat`, { waitUntil: "domcontentloaded", timeout: 60000 }).catch(() => {});
  await page.waitForTimeout(1500);
  console.log("chat url:", page.url());
  await shot(page, "02-desktop-chat");

  await page.goto(`${BASE}/knowledge-bases`, { waitUntil: "domcontentloaded", timeout: 60000 }).catch(() => {});
  await page.waitForTimeout(1500);
  console.log("kb url:", page.url());
  await shot(page, "03-desktop-knowledge");

  // Dark mode
  await page.goto(BASE, { waitUntil: "domcontentloaded", timeout: 60000 }).catch(() => {});
  await page.waitForTimeout(1200);
  await page.evaluate(() => {
    document.documentElement.classList.add("dark");
    localStorage.setItem("theme", "dark");
  });
  await page.waitForTimeout(800);
  await shot(page, "04-desktop-dark");

  // Mobile
  const mobile = await browser.newContext({
    viewport: { width: 390, height: 844 },
    deviceScaleFactor: 3,
    isMobile: true,
    hasTouch: true,
  });
  const mpage = await mobile.newPage();
  await mpage.goto(BASE, { waitUntil: "domcontentloaded", timeout: 60000 }).catch(() => {});
  await mpage.waitForTimeout(2000);
  await shot(mpage, "05-mobile-home");

  fs.writeFileSync(path.join(OUT, "console-errors.json"), JSON.stringify(errors, null, 2));
  await browser.close();
})().catch((err) => {
  console.error("SHOT FAILURE:", err);
  process.exit(1);
});

