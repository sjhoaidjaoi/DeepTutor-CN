#!/usr/bin/env node
// Run from the source checkout: npm --prefix web run sync:logo
// sharp is installed with Next.js. Keep the approved source images untouched.
import { copyFile, mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import sharp from "sharp";

const webRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

const publicRoot = path.join(webRoot, "public");
const targetRoot = path.join(publicRoot, "brand");
await mkdir(targetRoot, { recursive: true });

// 知翎 · Original vector mark and outlined wordmark. No system font dependency.
const symbol = mono => `
<defs>
  <linearGradient id="wing" x1="0" y1="1" x2="0.85" y2="0">
    <stop stop-color="#2444e8"/><stop offset=".54" stop-color="#2878ff"/><stop offset="1" stop-color="#1ac6e4"/>
  </linearGradient>
  <linearGradient id="leaf" x2=".2" y2="1">
    <stop stop-color="#559bff"/><stop offset="1" stop-color="#344af0"/>
  </linearGradient>
</defs>
<path fill="${mono || 'url(#leaf)'}" d="M7 36Q6 32 11 33C32 36 45 47 46 66L46 91C42 83 32 78 22 75Q17 73 16 68Z"/>
<path fill="${mono || 'url(#wing)'}" d="M51 90V61C51 37 67 24 91 15Q96 13 95 18L91 34Q89 41 83 44L66 54L84 49Q88 48 87 52L83 64Q82 70 75 73Q57 80 51 90Z"/>
<path fill="${mono || '#ff9c39'}" d="M39 7Q40 3 42 7C44 16 47 19 56 21Q60 22 56 24C47 26 44 29 42 38Q40 42 39 38C37 29 34 26 25 24Q21 22 25 21C34 19 37 16 39 7Z"/>`
const word = mono => `<g fill="none" stroke="${mono || '#2959dc'}" stroke-width="7.6" stroke-linecap="round" stroke-linejoin="round">
<path d="M15 13Q13 24 6 33M13 23H41M26 23V44Q26 69 6 85M5 48H43M25 58L43 78M54 82V23H86V82M55 76H85"/>
<path d="M105 39Q117 28 124 13L143 35M120 37L127 44M108 54H140L124 76M115 69L133 86"/>
<path d="M150 19H166V79Q166 87 155 84M149 35L154 44M148 68L164 54M176 19H193V79Q193 87 182 84M176 35L181 44M175 68L191 54"/>
</g>`
function svg(kind, mono) {
  const width = {logo:100,word:200,full:312}[kind]
  const artwork = kind === 'logo' ? symbol(mono) : kind === 'word' ? word(mono)
    : symbol(mono) + '<g transform="translate(110 0)">' + word(mono) + '</g>'
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} 100">${artwork}</svg>`
}
for (const color of ['color','black']) {
  for (const kind of ['logo','word','full']) {
    const vector = svg(kind, color === 'black' ? '#111111' : '')
    await sharp(Buffer.from(vector), {density: 600}).resize({width: {logo:512,word:1200,full:1600}[kind]})
      .png().toFile(path.join(targetRoot, color+'-'+kind+'.png'))
    if (color === 'color') await writeFile(path.join(targetRoot, 'zhiling-'+kind+'.svg'), vector)
  }
}
await writeFile(path.join(webRoot,'app/icon.svg'),svg('logo',''))

// Keep old URLs useful for images embedded in already-saved notes/documents.
for (const [alias, source] of Object.entries({
  "logo.png": "color-logo.png",
  "logo_black.png": "black-logo.png",
  "banner.png": "color-word.png",
  "logo-ver2.png": "color-logo.png",
})) {
  await copyFile(path.join(targetRoot, source), path.join(publicRoot, alias));
}

for (const [name, size] of [["favicon-16x16.png", 16], ["favicon-32x32.png", 32], ["apple-touch-icon.png", 180]]) {
  await sharp(path.join(targetRoot, "color-logo.png")).resize(size, size).png().toFile(path.join(targetRoot, name));
  await copyFile(path.join(targetRoot, name), path.join(publicRoot, name));
}
