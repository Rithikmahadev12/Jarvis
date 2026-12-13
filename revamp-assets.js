"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — Website revamp: make each preview look like THAT business
// Own tab icon (initials + their colour), their own photos where the old
// site has usable ones, and the stock photos reshuffled for the rest.
// ═══════════════════════════════════════════════════════════════
const fs = require("fs");
const path = require("path");
const crypto = require("crypto");

const MIN_BYTES = 30 * 1024, MAX_BYTES = 3 * 1024 * 1024;
const SKIP = /logo|icon|sprite|badge|pixel|avatar|banner-ad|yelp|google|facebook|bbb|review|star/i;

/** Photo URLs from the business's own page, absolute, likely-photos only. */
function ownImageUrls(html, baseUrl) {
  const out = [];
  for (const m of String(html || "").matchAll(/<img\b[^>]*>/gi)) {
    const src = (m[0].match(/\b(?:data-src|src)=["']([^"']+)["']/i) || [])[1];
    if (!src || SKIP.test(src) || /\.(svg|gif)(\?|$)/i.test(src)) continue;
    try {
      const u = new URL(src.replace(/&amp;/g, "&"), baseUrl);
      // public web addresses only: no localhost, bare IPs or internal names
      if (!/^https?:$/.test(u.protocol) || !/\.[a-z]{2,}$/i.test(u.hostname) || /\.(local|internal)$/i.test(u.hostname)) continue;
      out.push(u.href);
    } catch { /* bad src */ }
  }
  return [...new Set(out)].slice(0, 20);
}

const isPhoto = (b) =>
  b.length >= MIN_BYTES && b.length <= MAX_BYTES &&
  ((b[0] === 0xff && b[1] === 0xd8) || b.subarray(1, 4).toString() === "PNG" || b.subarray(8, 12).toString() === "WEBP");

function faviconSvg(name, color) {
  const words = String(name).replace(/\b(llc|inc|co|the)\b\.?/gi, " ").match(/[A-Za-z0-9]+/g) || ["B"];
  const initials = words.slice(0, 2).map((w) => w[0]).join("").toUpperCase();
  const fill = /^#[0-9a-f]{6}$/i.test(color || "") ? color : "#2563eb";
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="${fill}"/>` +
    `<text x="32" y="43" font-family="Arial,sans-serif" font-size="30" font-weight="700" fill="#fff" text-anchor="middle">${initials}</text></svg>`;
}

/** Mutates the generated site folder. Never throws for a bad image: the stock photo stays. */
async function personalize(siteDir, business, { fetchImpl = fetch } = {}) {
  fs.writeFileSync(path.join(siteDir, "favicon.svg"), faviconSvg(business.name, business.theme_color));
  const dir = path.join(siteDir, "images");
  if (!fs.existsSync(dir)) return { own: 0 };
  const slots = fs.readdirSync(dir).filter((f) => /\.jpe?g$/i.test(f)).sort();
  // hero first, so their best photo lands at the top of the page
  slots.sort((a, b) => Number(b.startsWith("hero")) - Number(a.startsWith("hero")));

  // Same business → same order every rebuild (preview and delivery must match).
  const rank = (f) => crypto.createHash("sha256").update(`${business.name}|${f}`).digest("hex");
  const stock = slots.map((f) => fs.readFileSync(path.join(dir, f)));
  const shuffled = slots.map((f, i) => [rank(f), stock[i]]).sort((a, b) => a[0].localeCompare(b[0])).map((x) => x[1]);

  const photos = [], seen = new Set();
  for (const url of business.images || []) {
    if (photos.length >= slots.length) break;
    try {
      const res = await fetchImpl(url, { signal: AbortSignal.timeout(10_000) });
      if (!res.ok || Number(res.headers.get("content-length") || 0) > MAX_BYTES) continue;
      const buf = Buffer.from(await res.arrayBuffer());
      const key = crypto.createHash("sha256").update(buf).digest("hex");
      if (isPhoto(buf) && !seen.has(key)) { seen.add(key); photos.push(buf); }
    } catch { /* keep the stock photo */ }
  }
  slots.forEach((f, i) => fs.writeFileSync(path.join(dir, f), photos[i] || shuffled[i]));
  return { own: photos.length };
}

module.exports = { ownImageUrls, faviconSvg, personalize };
