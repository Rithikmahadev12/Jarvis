"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — PREVIEW HOST
//
// A lead may not enter the approval gate until a real, unique, live
// preview URL exists for it. That is the whole point: the gate offers
// the owner "call" and "email", and both branches hand the business
// that same link. Dialling with no link is dialling with nothing.
//
// The page is copied under data/sites/<slug>/ and served by the existing
// /sites static mount. Each preview carries a hit counter so the owner
// can see whether a business actually opened it.
// ═══════════════════════════════════════════════════════════════

const fs   = require("fs");
const path = require("path");
const crypto = require("crypto");

const SITES = path.join(__dirname, "data", "sites");
const INDEX = path.join(__dirname, "data", "previews.json");

function readIndex() {
  try { return JSON.parse(fs.readFileSync(INDEX, "utf8")); } catch { return {}; }
}
function writeIndex(v) {
  fs.mkdirSync(path.dirname(INDEX), { recursive: true });
  try { fs.writeFileSync(INDEX, JSON.stringify(v, null, 2)); } catch { /* non-fatal */ }
}

const slugFor = (name) =>
  (String(name || "business").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40) || "business");

/** Unique, human-legible slug: firestone-complete-auto-care-3f9a21 */
function newSlug(name) {
  const index = readIndex();
  for (let i = 0; i < 20; i++) {
    const slug = `${slugFor(name)}-${crypto.randomBytes(3).toString("hex")}`;
    if (!index[slug] && !fs.existsSync(path.join(SITES, slug))) return slug;
  }
  return `${slugFor(name)}-${crypto.randomBytes(6).toString("hex")}`;
}

/** Absolute URL the business would be given. */
function publicUrl(slug, base) {
  const root = String(base || process.env.JARVIS_PUBLIC_URL || process.env.RENDER_EXTERNAL_URL || "").trim().replace(/\/+$/, "");
  return `${root}/sites/${slug}/`;
}

/**
 * publish({ sourceDir, business, leadId, base }) → { ok, slug, url }
 * Refuses to publish an empty or missing page.
 */
function publish({ sourceDir, business = {}, leadId = "", base = "" } = {}) {
  const from = String(sourceDir || "");
  const index = fs.existsSync(path.join(from, "index.html"));
  if (!from || !index) return { ok: false, error: "no index.html to publish" };

  const slug = newSlug(business.name);
  const dest = path.join(SITES, slug);
  fs.mkdirSync(SITES, { recursive: true });
  fs.cpSync(from, dest, { recursive: true });

  const rec = {
    slug, leadId: leadId || slug, business: business.name || "",
    createdAt: new Date().toISOString(), hits: 0, firstHitAt: "",
  };
  const all = readIndex();
  all[slug] = rec;
  writeIndex(all);
  return { ok: true, slug, url: publicUrl(slug, base) };
}

/** Called from a request for the page. Counts one hit per preview. */
function hit(slug) {
  const all = readIndex();
  const rec = all[slug];
  if (!rec) return null;
  rec.hits = (rec.hits || 0) + 1;
  if (!rec.firstHitAt) rec.firstHitAt = new Date().toISOString();
  writeIndex(all);
  return rec;
}

function get(slug) { return readIndex()[String(slug || "")] || null; }
function byLead(leadId) {
  return Object.values(readIndex()).filter((r) => r.leadId === leadId).sort((a, b) => String(b.createdAt).localeCompare(String(a.createdAt)))[0] || null;
}
function remove(slug) {
  const all = readIndex();
  delete all[slug];
  writeIndex(all);
  try { fs.rmSync(path.join(SITES, slug), { recursive: true, force: true }); } catch { /* gone */ }
  return true;
}

module.exports = { publish, hit, get, byLead, remove, newSlug, publicUrl, SITES };
