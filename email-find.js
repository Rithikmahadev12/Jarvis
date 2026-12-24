"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — EMAIL FINDER
//
// Pulls candidate addresses out of a business's site, throws away the
// things that merely look like an address, and returns the best one only
// if the domain actually takes mail.
//
// Rejected on sight (all of these were really found on a live build):
//   frame-B629…@mhtml.blink     Chrome's saved-page artifact, not a mailbox
//   sentry-abc123@…             error-reporting keys
//   info@site.com@2x.png        an <img> filename with an @ in it
//   name@2x.jpg, x@3x.webp
//   u003e@… / &#64; escapes     markup that survived a bad strip
//   wixpress.com, sentry.io, example.com, domain.com
//
// A domain with no MX record is rejected even when the shape is perfect,
// so info@made-up-thing.com never reaches an inbox that cannot exist.
// ═══════════════════════════════════════════════════════════════

const dns = require("dns").promises;

// Domains that appear all over the web but never receive a business's mail.
const JUNK_DOMAINS = new Set([
  "mhtml.blink", "sentry.io", "sentry-next.wixpress.com", "wixpress.com",
  "example.com", "example.org", "domain.com", "yourdomain.com", "email.com",
  "sentry.wixpress.com", "wix.com", "squarespace.com", "godaddy.com",
  "2x.png", "2x.jpg", "2x.webp", "3x.png",
  "schema.org", "w3.org", "googlemail.com.zz",
]);

const SHAPE = /^[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*@([A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,24}$/;

// Local parts that mean "this reaches a human who handles enquiries".
const GOOD_LOCAL = /^(info|contact|hello|hi|enquir(?:y|ies)|inquir(?:y|ies)|sales|service|services|office|admin|reception|bookings|help|support|team)$/i;
// Mailboxes that usually still work but are not the front door.
const OK_LOCAL = /^(manager|owner|accounts|billing|estimates|quotes|mail|email|general|shop|store|frontdesk)$/i;
// Hosted providers: fine, but lower ranked than the business's own domain.
const FREE = /^(gmail|yahoo|hotmail|outlook|live|aol|icloud|msn|protonmail|proton|gmx|mail)\./i;

/** Strip markup noise that creates fake addresses before we match anything. */
function prepare(html) {
  return String(html || "")
    .replace(/<\s*(script|style)[\s\S]*?<\s*\/\s*\1\s*>/gi, " ")
    .replace(/&#0?64;|&commat;/gi, "@")
    .replace(/&#0?46;/gi, ".")
    .replace(/\\u0040/gi, "@")
    .replace(/\bu003e/gi, "")
    .replace(/\s+/g, " ");
}

/** Every address-shaped string, cleaned of trailing punctuation. */
function candidates(html) {
  const text = prepare(html);
  const out = new Set();
  for (const m of text.matchAll(/[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]+@[A-Za-z0-9.-]+\.[A-Za-z0-9.]{2,}/g)) {
    let a = m[0].replace(/^[.'"(<]+|[.'"(>,:;\])]+$/g, "");
    a = a.replace(/\.(png|jpe?g|webp|gif|svg|css|js|ico|woff2?)$/i, "");
    if (a) out.add(a);
  }
  // %6Dailto:/%20 style encodings that survive a bad decode.
  for (const m of text.matchAll(/mailto:([^"'?&\s>]+)/gi)) {
    const a = decodeURIComponent(m[1]).trim().replace(/[>,;]+$/, "");
    if (a) out.add(a);
  }
  return [...out];
}

/** Shape and junk checks only. No network. */
function validateShape(address) {
  const a = String(address || "").trim();
  if (!a) return { ok: false, reason: "empty" };
  if (a.length > 254) return { ok: false, reason: "too long" };
  if (!SHAPE.test(a)) return { ok: false, reason: "not an address shape" };
  const [, domain] = a.split("@");
  const d = domain.toLowerCase();
  if (JUNK_DOMAINS.has(d)) return { ok: false, reason: "junk domain" };
  if (/(^|\.)(mhtml\.blink)$/i.test(d)) return { ok: false, reason: "saved-page artifact" };
  if (/(^|\.)(sentry|wixpress)\b/i.test(d)) return { ok: false, reason: "builder or error-reporting domain" };
  if (/^(?:SENTRY|[0-9a-f]{12,})/i.test(a.split("@")[0]) && !GOOD_LOCAL.test(a.split("@")[0])) {
    return { ok: false, reason: "machine local part" };
  }
  const local = a.split("@")[0];
  if (/(^|\+)[0-9a-f]{16,}$/i.test(local)) return { ok: false, reason: "hash local part" };
  return { ok: true, address: a };
}

/** Does the domain take mail at all? */
async function hasMail(domain, deps = {}) {
  const resolve = deps.resolveMx || ((d) => dns.resolveMx(d));
  try {
    const records = await resolve(domain);
    return Array.isArray(records) && records.some((r) => r && (r.exchange || r.priority !== undefined));
  } catch { return false; }
}

/** Higher is better. Root-domain info@ beats a gmail address beats nothing. */
function score(address, rootDomain) {
  const [local, domain] = address.split("@");
  const d = domain.toLowerCase();
  let n = 0;
  if (GOOD_LOCAL.test(local)) n += 60;
  else if (OK_LOCAL.test(local)) n += 40;
  else if (/^[a-z]+(?:[._][a-z]+){0,2}$/i.test(local)) n += 25;   // jane.smith
  else n += 10;
  if (FREE.test(d)) n += 5;
  if (rootDomain && d === rootDomain) n += 45;
  else if (rootDomain && d.endsWith("." + rootDomain)) n += 30;
  if (/^(no-?reply|noreply|donotreply|postmaster|abuse|privacy|legal)/i.test(local)) n -= 20;
  return n;
}

function rootOf(url) {
  try {
    const h = new URL(url).hostname.replace(/^www\./i, "").toLowerCase();
    const parts = h.split(".");
    return parts.length <= 2 ? h : parts.slice(-2).join(".");
  } catch { return ""; }
}

/**
 * findFor(html, pageUrl, deps) → { ok, address, checked, rejected }
 * deps.resolveMx lets a test stand in for DNS.
 */
async function findFor(html, pageUrl, deps = {}) {
  const root = rootOf(pageUrl);
  const rejected = [];
  const viable = [];
  for (const raw of candidates(html)) {
    const v = validateShape(raw);
    if (!v.ok) { rejected.push({ address: raw, reason: v.reason }); continue; }
    viable.push(v.address);
  }
  const ranked = viable
    .map((a) => ({ address: a, weight: score(a, root) }))
    .sort((x, y) => y.weight - x.weight);

  for (const cand of ranked.slice(0, 6)) {
    const domain = cand.address.split("@")[1].toLowerCase();
    if (JUNK_DOMAINS.has(domain)) { rejected.push({ address: cand.address, reason: "junk domain" }); continue; }
    if (!(await hasMail(domain, deps))) { rejected.push({ address: cand.address, reason: "no MX record" }); continue; }
    return { ok: true, address: cand.address, weight: cand.weight, checked: ranked.length, rejected };
  }
  return { ok: false, address: null, checked: ranked.length, rejected };
}

module.exports = { findFor, candidates, validateShape, hasMail, score, rootOf, JUNK_DOMAINS, SHAPE };
