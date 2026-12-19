import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import test from "node:test";

test("all retrieval preview labels and warnings are translated", () => {
  const source = readFileSync("components/knowledge/KbRetrievalPreview.tsx", "utf8");
  const keys = new Set([...source.matchAll(/t\("(kb\.preview\.\w+)"\)/g)].map(m => m[1]));
  assert.equal(keys.size, 15);
  const english = JSON.parse(readFileSync("locales/en/app.json", "utf8"));
  for (const locale of readdirSync("locales", { withFileTypes: true })) {
    if (!locale.isDirectory()) continue;
    const dict = JSON.parse(readFileSync("locales/" + locale.name + "/app.json", "utf8"));
    console.log(locale.name, "missing from app", Object.keys(english).filter(k => !(k in dict)).length,
      "extra", Object.keys(dict).filter(k => !(k in english)).length);
    for (const key of keys) assert.ok(dict[key]?.trim(), locale.name + " " + key);
  }
});
