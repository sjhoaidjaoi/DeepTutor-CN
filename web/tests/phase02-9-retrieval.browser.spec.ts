import { expect, test, type Page } from "@playwright/test";
import path from "node:path";
import { readFile, writeFile } from "node:fs/promises";

const api = process.env.P029_API;
const screenshots = process.env.P029_SCREENSHOTS ?? ".";
const note = "TCP/IP 的拥塞控制调整发送窗口。HTTP 429 表示请求过多。";

async function requestCount(page: Page) {
  const response = await page.request.get(process.env.P029_RECEIPTS!);
  expect(response.ok()).toBe(true);
  return (await response.json()).length as number;
}

async function createCourse(page: Page, name: string) {
  const base = `${api}/api/knowledge-bases`;
  const response = await page.request.post(base, {
    multipart: {
      name,
      rag_provider: "llamaindex",
      files: { name: "networks.txt", mimeType: "text/plain", buffer: Buffer.from(note) },
    },
  });
  expect(response.ok(), await response.text()).toBe(true);
  const details = `${base}/${name}`;
  await expect.poll(async () => {
    const state = await page.request.get(`${details}/indexing-run`);
    return (await state.json()).run?.state ?? "waiting";
  }, { timeout: 45_000 }).toMatch(/completed|partial/);
  return details;
}

async function search(page: Page, query: string, mode = "keyword") {
  await page.getByRole("textbox", { name: /检索词|Search query/ }).fill(query);
  await page.getByRole("combobox", { name: /检索模式|Retrieval mode/ }).selectOption(mode);
  const request = page.waitForResponse(
    (response) => response.url().includes("/retrieval-preview"),
  );
  await page.getByRole("button", { name: /^(检索|Search)$/ }).click();
  const response = await request;
  expect(response.ok(), await response.text()).toBe(true);
  return response.json();
}

async function openPreview(page: Page, name: string) {
  await page.goto(`/knowledge-bases/${name}`);
  await page.getByRole("button", { name: /Retrieval preview|检索预览/ }).click();
}

test("published keyword results point to a live document and disappear after deletion", async ({ page }) => {
  const endpoint = await createCourse(page, "phase029-keyword");
  await page.goto("/knowledge-bases/phase029-keyword");
  await expect(page.getByText("networks.txt", { exact: true }).first()).toBeVisible();
  await page.screenshot({ path: path.join(screenshots, "documents.png") });
  await page.getByRole("button", { name: /Index versions|索引版本/ }).click();
  await expect(page.getByText("version-1", { exact: false }).first()).toBeVisible();
  await page.screenshot({ path: path.join(screenshots, "published-index.png") });
  await openPreview(page, "phase029-keyword");
  const result = await search(page, "HTTP 429");
  expect(result.preview.index.version).toBe("version-1");
  expect(result.preview.channels.keyword).toBe("available");
  expect(result.preview.sufficiency).toBe("SUFFICIENT");
  expect(result.sources[0]).toMatchObject({ source: "networks.txt", retrieval_ranks: { keyword: 1 } });
  expect(result.sources[0].source_digest).toMatch(/^[0-9a-f]{64}$/);
  const source = page.getByRole("link", { name: "networks.txt" });
  await expect(source).toBeVisible();
  const href = await source.getAttribute("href");
  expect(await (await page.request.get(new URL(href!, page.url()).href)).text()).toBe(note);
  await page.screenshot({ path: path.join(screenshots, "keyword-source.png") });

  const removed = await page.request.delete(`${endpoint}/files/networks.txt`);
  expect(removed.ok(), await removed.text()).toBe(true);
  const empty = await search(page, "HTTP 429");
  expect(empty.sources).toEqual([]);
  expect(empty.preview.sufficiency).toBe("INSUFFICIENT");
  await expect(page.getByRole("status").filter({ hasText: /未找到足够依据|limited evidence/ })).toBeVisible();
  await page.screenshot({ path: path.join(screenshots, "insufficient.png") });
});

test("hybrid preview calls the configured loopback embedding and fits a dark mobile viewport", async ({ page }) => {
  await createCourse(page, "phase029-hybrid");
  await openPreview(page, "phase029-hybrid");
  const before = await requestCount(page);
  const result = await search(page, "TCP/IP", "hybrid");
  expect(result.preview.channels).toEqual({ keyword: "available", semantic: "available" });
  expect(result.sources[0]).toMatchObject({
    source: "networks.txt", retrieval_ranks: { keyword: 1, semantic: 1 },
  });
  expect(await requestCount(page)).toBe(before + 1);
  await expect(page.getByRole("link", { name: "networks.txt" })).toBeVisible();
  await page.screenshot({ path: path.join(screenshots, "hybrid.png") });
  await page.emulateMedia({ colorScheme: "dark" });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByRole("link", { name: "networks.txt" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  await page.screenshot({ path: path.join(screenshots, "hybrid-mobile.png") });
});

test("an incompatible active model is blocked before any query embedding", async ({ page }) => {
  await createCourse(page, "phase029-mismatch");
  await openPreview(page, "phase029-mismatch");
  const catalogPath = process.env.P029_CATALOG!;
  const original = await readFile(catalogPath, "utf-8");
  const changed = JSON.parse(original);
  changed.services.embedding.profiles[0].models[0].model = "different-vector-space";
  const before = await requestCount(page);
  try {
    await writeFile(catalogPath, JSON.stringify(changed));
    const result = await search(page, "HTTP 429", "semantic");
    expect(result.preview.channels.semantic).toBe("index_identity_unverified");
    expect(result.sources).toEqual([]);
    expect(await requestCount(page)).toBe(before);
    await expect(page.getByRole("alert").filter({ hasText: /不兼容|incompatible/ })).toBeVisible();
    await page.screenshot({ path: path.join(screenshots, "model-incompatible.png") });
  } finally {
    await writeFile(catalogPath, original);
  }
});

test("budget zero prevents any semantic preview HTTP calls", async ({ page }) => {
  await createCourse(page, "phase029-budget");
  await openPreview(page, "phase029-budget");
  const budgetUrl = `${api}/api/settings/model-budget`;
  const disabled = await page.request.put(budgetUrl, { data: { enabled: true, embedding_max_calls: 0 } });
  expect(disabled.ok(), await disabled.text()).toBe(true);
  const before = await requestCount(page);
  try {
    const result = await search(page, "HTTP 429", "semantic");
    expect(result.preview.channels.semantic).toBe("budget_exhausted");
    expect(await requestCount(page)).toBe(before);
    await expect(page.getByRole("alert").filter({ hasText: /预算已耗尽|budget is exhausted/ })).toBeVisible();
    await page.screenshot({ path: path.join(screenshots, "budget-exhausted.png") });
  } finally {
    await page.request.put(budgetUrl, { data: { enabled: false } });
  }
});
