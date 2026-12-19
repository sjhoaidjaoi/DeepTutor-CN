// Next's offline test hook serves the exact font files from an existing local build.
const { existsSync, readFileSync, readdirSync } = require("node:fs");
const path = require("node:path");
const { getFontAxes } = require("next/dist/compiled/@next/font/dist/google/get-font-axes");
const { getGoogleFontsUrl } = require("next/dist/compiled/@next/font/dist/google/get-google-fonts-url");

const web = path.resolve(__dirname, "..");
const families = ["Geist", "Lora"];

function responses(build) {
  const folder = path.join(web, build, "static");
  const styles = path.join(folder, "css");
  if (!existsSync(styles)) return null;
  const faces = readdirSync(styles)
    .filter((name) => name.endsWith(".css"))
    .flatMap((name) => Array.from(readFileSync(path.join(styles, name), "utf8").matchAll(/@font-face\{[^{}]+\}/g), (match) => match[0]));
  const output = {};
  for (const family of families) {
    const localFaces = new Set();
    for (const face of faces) {
      if (!face.includes(`font-family:${family};`)) continue;
      const asset = face.match(/src:url\(\/?_next\/static\/media\/([a-f\d]+-s(?:\.p)?\.woff2)\)/);
      if (!asset) continue;
      const filename = path.join(folder, "media", asset[1]);
      if (!existsSync(filename)) continue;
      // Next's hook recognizes absolute file paths by an initial slash.
      const localUrl = filename.replace(/^[a-z]:/i, "").replaceAll("\\", "/");
      const subset = asset[1].includes(".p.woff2") ? "latin" : "cached";
      localFaces.add(`/* ${subset} */\n${face.replace(asset[0], `\nsrc: url(${localUrl})`)}`);
    }
    if (localFaces.size === 0) return null;
    const axes = getFontAxes(family, ["variable"], ["normal"], undefined);
    output[getGoogleFontsUrl(family, axes, "swap")] = [...localFaces].join("\n");
  }
  return output;
}

const cachedBuilds = [".next-deeptutor", ".next"];
const distRoot = path.join(web, "dist");
if (existsSync(distRoot)) {
  cachedBuilds.push(
    ...readdirSync(distRoot, { withFileTypes: true })
      .filter((entry) => entry.isDirectory())
      .map((entry) => path.join("dist", entry.name))
      .sort()
      .reverse(),
  );
}
module.exports = cachedBuilds.map(responses).find(Boolean);
if (!module.exports) {
  throw new Error("Offline production build requires a local build cache with both Geist and Lora font assets");
}
