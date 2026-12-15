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


const extOf = (b) => ((b[0] === 0xff && b[1] === 0xd8) ? "jpg" : b.subarray(1, 4).toString() === "PNG" ? "png" : "webp");
const rankBy = (seed, key) => crypto.createHash("sha256").update(`${seed}|${key}`).digest("hex");

function templateOf(siteDir) {
  try { return JSON.parse(fs.readFileSync(path.join(siteDir, "..", "website.json"), "utf8")); } catch { return {}; }
}

/** Free stock photos for a trade (Pexels). Returns [] with no key, no network, or no match. */
async function stockUrls(industry, seed, fetchImpl, n) {
  const key = process.env.PEXELS_API_KEY;
  if (!key || !industry || n <= 0) return [];
  try {
    const res = await fetchImpl(`https://api.pexels.com/v1/search?query=${encodeURIComponent(industry)}&per_page=15&size=medium`, { headers: { Authorization: key }, signal: AbortSignal.timeout(10_000) });
    if (!res.ok) return [];
    const data = await res.json();
    return (data.photos || []).map((p) => p && p.src && (p.src.large || p.src.medium)).filter(Boolean)
      .sort((a, b) => rankBy(seed, a).localeCompare(rankBy(seed, b))).slice(0, n);
  } catch { return []; }
}

async function download(url, fetchImpl, seen) {
  try {
    const res = await fetchImpl(url, { signal: AbortSignal.timeout(10_000) });
    if (!res.ok || Number(res.headers.get("content-length") || 0) > MAX_BYTES) return null;
    const buf = Buffer.from(await res.arrayBuffer());
    const k = crypto.createHash("sha256").update(buf).digest("hex");
    if (!isPhoto(buf) || seen.has(k)) return null;
    seen.add(k);
    return buf;
  } catch { return null; }
}

/** Generic template: collect photos (their own first, then stock) and re-render the page with them. */
async function personalizeGeneric(siteDir, business, fetchImpl) {
  const Copy = require("./revamp-copy"), Generic = require("./revamp-generic");
  const meta = templateOf(siteDir);
  const content = business.content || (meta.business && meta.business.content);
  if (!content) return { own: 0, stock: 0 };
  const WANT = 3, seen = new Set(), got = [];
  for (const url of business.images || []) {
    if (got.length >= WANT) break;
    const buf = await download(url, fetchImpl, seen);
    if (buf) got.push({ buf, stock: false });
  }
  const own = got.length;
  // Reuse the stock photos picked at preview time so edits and delivery match the preview.
  const PEXELS = /^https:\/\/images\.pexels\.com\//;
  const saved = (Array.isArray(business.stock) ? business.stock : []).filter((u) => typeof u === "string" && PEXELS.test(u));
  const stockPick = saved.length ? saved : await stockUrls(business.industry, business.name, fetchImpl, WANT - own);
  const stockUsed = [];
  for (const url of stockPick) {
    if (got.length >= WANT) break;
    const buf = await download(url, fetchImpl, seen);
    if (buf) { got.push({ buf, stock: true }); stockUsed.push(url); }
  }
  const dir = path.join(siteDir, "images");
  fs.mkdirSync(dir, { recursive: true });
  const photos = got.map((g, i) => {
    const file = `images/photo-${i + 1}.${extOf(g.buf)}`;
    fs.writeFileSync(path.join(siteDir, file), g.buf);
    return { file, alt: g.stock ? "Stock photograph, for illustration only" : `${business.name}`, stock: g.stock };
  });
  const html = Generic.render({ business: { ...business, content }, content, photos, stockCredit: photos.some((p) => p.stock) });
  fs.writeFileSync(path.join(siteDir, "index.html"), html);
  return { own, stock: got.length - own, stockUrls: stockUsed };
}

/** Mutates the generated site folder. Never throws for a bad image: the stock photo stays. */
async function personalize(siteDir, business, { fetchImpl = fetch } = {}) {
  fs.writeFileSync(path.join(siteDir, "favicon.svg"), faviconSvg(business.name, business.theme_color));
  if (templateOf(siteDir).template === "generic") return personalizeGeneric(siteDir, business, fetchImpl);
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
