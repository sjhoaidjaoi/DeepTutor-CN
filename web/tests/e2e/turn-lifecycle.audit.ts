import { writeFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

import { assistantActivity, sendPrompt } from "./fixtures/runtime";

const integrationFixtureAvailable =
  process.env.DEEPTUTOR_TURN_E2E_FIXTURE === "1";

const campus = process.env.R2_LOOPBACK_FIXTURE === "1";
if (campus) test.use({ channel: "msedge", ignoreHTTPSErrors: true });

test.describe("v2 turn lifecycle", () => {
  test.beforeEach(async ({ page }) => {
    if (!campus) {
      await page.goto("/");
      return;
    }
    test.setTimeout(60000);
    page.setDefaultTimeout(10000);
    await page
      .context()
      .route("**/*", (route) =>
        new URL(route.request().url()).hostname === "127.0.0.1"
          ? route.continue()
          : route.abort(),
      );
    await page.addInitScript(() =>
      localStorage.setItem("deeptutor-language", "en"),
    );
    await page.goto("/login");
    await page.locator("#username").fill("bob");
    await page.locator("#password").fill(process.env.R2_LOGIN!);
    const ready = page.waitForResponse(
      (r) => r.url().includes("/knowledge-bases/list") && r.ok(),
    );
    await page.locator("form button[type=submit]").click();
    await page.waitForURL(/\/chat/);
    await ready;
    await expect(page.locator(".dt-composer-surface")).toContainText(
      /offline/i,
    );
  });
  test.skip(
    !integrationFixtureAvailable,
    "Requires the deterministic backend turn fixture added with the multi-worker acceptance phase.",
  );

  function completedActivity(page: import("@playwright/test").Page) {
    // The English locale renders "DeepTutor responded." as "Done".
    return page.locator('[aria-live="polite"][role=status], button[aria-live="polite"][aria-expanded]')
      .filter({ hasText: /^Done(?:\s*·|$)/ });
  }

  test("uses the canonical activity and ask-user surfaces", async ({
    page,
  }) => {
    await sendPrompt(page, "Explain replay-safe turns");

    const activity = assistantActivity(page);
    await expect(activity.last()).toContainText(
      /DeepTutor (?:Exploring|Reasoning|Planning|Quizzing|Reflecting)/i,
    );

    if (campus)
      await page.getByRole("button", { name: /Something else/ }).click();
    const answer = campus
      ? page.getByPlaceholder("Your answer")
      : page.getByRole("textbox", { name: /answer/i });
    await answer.fill("Continue");
    await page
      .getByRole("button", { name: campus ? /^submit$/i : /answer|submit/i })
      .click();
    if (campus)
      await expect(
        page.getByText("Answer received", { exact: true }),
      ).toBeVisible();
    if (campus) await expect(completedActivity(page).last()).toBeVisible();
    else await expect(activity.last()).toContainText(
      /DeepTutor (?:Exploring|Reasoning|Planning|responded)/i,
    );
  });

  test("recovers without replacing the canonical activity surface", async ({
    page,
  }) => {
    const start = Date.now();
    let firstContent!: () => void;
    const contentReceived = new Promise<void>(resolve => { firstContent = resolve; });
    let starts = 0;
    let originalTurn = "";
    const subscriptions: string[] = [];
    const log = (...event: unknown[]) => console.log("RECOVERY", Date.now() - start, ...event);
    if (campus) {
      page.on("request", r => {
        const path = new URL(r.url()).pathname;
        if (path.startsWith("/api/")) log("request", path);
      });
      page.on("response", async r => {
        const path = new URL(r.url()).pathname;
        if (path.startsWith("/api/")) log("response", r.status(), path);
        if (/^\/api\/sessions\/[^/]+$/.test(path) && r.ok()) {
          const data = await r.json().catch(() => null);
          log("history", data?.status, JSON.stringify(data?.active_turns?.map(
            (t: { turn_id?: string; id?: string }) => t.turn_id ?? t.id)));
        }
      });
      page.on("websocket", ws => {
        log("socket", new URL(ws.url()).pathname);
        ws.on("close", () => log("closed"));
        const record = (dir: string, payload: string | Buffer) => {
            try {
              const f = JSON.parse(String(payload));
              log(dir, f.type, f.turn_id, f.seq);
              if (dir === "framereceived" && f.type === "content" && f.turn_id === originalTurn)
                firstContent();
              if (dir === "framesent" && f.type === "start_turn") starts++;
              if (dir === "framereceived" && f.type === "session" && !originalTurn)
                originalTurn = f.turn_id;
              if (dir === "framesent" && f.type === "subscribe_turn")
                subscriptions.push(f.turn_id);
            } catch { log(dir, "non-json"); }
        };
        ws.on("framesent", ({ payload }) => record("framesent", payload));
        ws.on("framereceived", ({ payload }) => record("framereceived", payload));
      });
      page.on("domcontentloaded", () => log("DOM"));
      page.on("pageerror", e => log("error", e.name));
    }
    await sendPrompt(page, "Start a long turn");

    const activity = assistantActivity(page);
    await expect(activity.last()).toBeVisible();
    if (campus) {
      await contentReceived;
      await expect(page.getByText("R2stream", { exact: true })).toBeVisible();
      await page.waitForURL(/\/chat\/[^/?]+/);
      log("active", new URL(page.url()).pathname);
      await page.context().setOffline(true);
      log("offline");
      await page.context().setOffline(false);
      const reload = Date.now();
      log("online");
      // The document load event precedes the authenticated session fetch.
      // Require the original active turn before checking the composer.
      const session = new URL(page.url()).pathname.split("/").pop();
      const snapshot = page.waitForResponse(r =>
        new URL(r.url()).pathname === "/api/sessions/" + session && r.request().method() === "GET");
      await page.reload();
      log("load");
      const response = await snapshot;
      expect(response.ok()).toBe(true);
      const data = await response.json();
      expect(data.status).toBe("running");
      expect(data.active_turns).toHaveLength(1);
      expect(originalTurn).toBeTruthy();
      expect(data.active_turns[0].turn_id ?? data.active_turns[0].id).toBe(originalTurn);
      await expect(page.getByRole("button", { name: /stop generating/i })).toBeVisible();
      log("stop-visible-ms", Date.now() - reload);
      await expect.poll(() => subscriptions).toContain(originalTurn);
      if (process.env.F1_LOG && !test.info().repeatEachIndex)
        await page.screenshot({ path: process.env.F1_LOG + "-recovered.png" });
      expect(originalTurn).toMatch(/^[A-Za-z0-9_-]+$/);
      const barrier = process.env.R2_RESUME_PATH! + "-" + originalTurn;
      writeFileSync(barrier, "ready", { flag: "wx" });
      await expect(page.getByText("R2stream resumed", { exact: true })).toBeVisible({
        timeout: 15000,
      });
      await expect(activity.last()).toBeVisible();
      await expect(page.getByRole("button", { name: /retry/i })).toHaveCount(0);
      writeFileSync(barrier + ".finish", "ready", { flag: "wx" });
      await expect(
        page.getByText("R2stream resumed complete", { exact: true }),
      ).toBeVisible({
        timeout: 15000,
      });
    } else {
      await page.getByRole("button", { name: /drop connection/i }).click();
    }
    if (campus) {
      expect(starts).toBe(1);
      expect(subscriptions).toEqual([originalTurn]);
      await expect(page.getByText("R2stream resumed complete", { exact: true })).toHaveCount(1);
      await expect(completedActivity(page)).toHaveCount(1);
      // Once complete the standard message actions include Regenerate ("Retry").
      await expect(page.getByRole("button", { name: /^retry$/i })).toHaveCount(1);
      await expect(page.getByRole("alert").filter({ hasText: /retry/i })).toHaveCount(0);
    } else {
      await expect(activity.last()).toContainText(/DeepTutor/i);
      await expect(page.getByRole("button", { name: /retry/i })).toHaveCount(0);
    }
  });

  test("stops through the composer's existing turn control", async ({
    page,
  }) => {
    let activeId = "";
    let loaded = false;
    let firstFrame!: () => void;
    let replayFrame!: () => void;
    const started = new Promise<void>(resolve => { firstFrame = resolve; });
    const resumed = new Promise<void>(resolve => { replayFrame = resolve; });
    if (campus) {
      page.on("websocket", socket => {
        const replay = loaded;
        socket.on("framereceived", ({ payload }) => {
          const frame = JSON.parse(String(payload));
          if (frame.type !== "content" || !frame.turn_id) return;
          if (!replay) {
            activeId = frame.turn_id;
            firstFrame();
          } else if (frame.turn_id === activeId) {
            replayFrame();
          }
        });
      });
    }
    await sendPrompt(page, "Start a cancellable turn");
    if (campus) {
      await started;
      await expect(page.getByText("R2stream", { exact: true })).toBeVisible();
      await page.waitForURL(/\/chat\/[^/?]+/);
      const session = new URL(page.url()).pathname.split("/").pop();
      const ready = page.waitForResponse(r =>
        new URL(r.url()).pathname === "/api/sessions/" + session && r.ok());
      loaded = true;
      await page.reload();
      await ready;
      await resumed;
      console.log("CANCEL replayed", activeId);
      await expect(page.getByRole("button", { name: /stop generating/i })).toBeVisible();
    }
    await page
      .getByRole("button", { name: /^(stop generating|cancel)$/i })
      .click();

    await expect(
      page.getByRole("button", { name: /stop generating/i }),
    ).toHaveCount(0);
    await expect(page.getByRole("button", { name: /^send$/i })).toBeVisible();
  });
});
