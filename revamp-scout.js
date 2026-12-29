"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — WEBSITE REVAMP: prospect scout
//
// industry + city → businesses whose current site looks weak AND who
// have a usable contact form. Uses Firecrawl (v2 API) for search and
// scraping. NO LLM is involved: contact details, theme colour and the
// "looks weak" verdict all come from deterministic checks on the
// page HTML, so scouting costs Firecrawl credits only, zero AI tokens.
//
// Qualification is by OBSERVED weakness only (never by dates):
//   no mobile viewport tag, legacy tags, table layouts, fixed-width
//   containers with no media queries, tiny text, plain HTTP.
// Findings are kept as internal evidence and never put in the message.
// ═══════════════════════════════════════════════════════════════

const Config = require("./revamp-config");
const Store  = require("./revamp-store");

let _fetch = (...a) => fetch(...a);
function setFetch(fn) { _fetch = fn; }

const FIRECRAWL = "https://api.firecrawl.dev/v2";

async function firecrawl(pathname, body) {
  const key = Config.str("FIRECRAWL_API_KEY");
  if (!key) throw new Error("FIRECRAWL_API_KEY is not set.");
  const res = await _fetch(FIRECRAWL + pathname, {
    method: "POST",
    headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const text = await res.text();
  let json = null;
  try { json = JSON.parse(text); } catch { /* handled below */ }
  if (!res.ok || !json || json.success === false) {
    throw new Error(`Firecrawl ${pathname} ${res.status}: ${(json && (json.error || json.message)) || text.slice(0, 160)}`);
  }
  return json;
}

// ── DIRECTORIES / NON-BUSINESS SITES WE NEVER PITCH ──────────────
// Matched on the registrable name (the label before the TLD) so
// "governorselectric.com" is NOT mistaken for a .gov site.
const DIRECTORY_SLDS = new Set([
  "yelp", "yellowpages", "angi", "angieslist", "thumbtack", "houzz", "homeadvisor", "bbb", "facebook", "instagram",
  "linkedin", "twitter", "x", "nextdoor", "mapquest", "manta", "porch", "networx", "fixr", "expertise", "chamberofcommerce",
  "superpages", "citysearch", "youtube", "reddit", "wikipedia", "indeed", "glassdoor", "pinterest", "tiktok", "google",
  "bing", "yahoo", "tripadvisor", "birdeye", "clutch", "buildzoom", "proreferral", "bark", "taskrabbit", "trustpilot",
]);
const DIRECTORY_TLDS = new Set(["gov", "edu", "mil"]);
function isDirectory(u) {
  const host = Store.hostOf(u);
  if (!host) return true;
  const labels = host.split(".");
  const tld = labels[labels.length - 1];
  const sld = labels.length >= 2 ? labels[labels.length - 2] : labels[0];
  if (DIRECTORY_TLDS.has(tld) || DIRECTORY_TLDS.has(sld)) return true;
  return DIRECTORY_SLDS.has(sld);
}
function originOf(u) { try { return new URL(u).origin; } catch { return null; } }

// ── PURE HELPERS (exported for tests) ────────────────────────────
function weaknessFindings(html, pageUrl = "") {
  const findings = [];
  let score = 0;
  const h = String(html || "");
  if (!/<meta[^>]+name=["']viewport["']/i.test(h)) { findings.push("No mobile viewport tag, so phones get a shrunken desktop layout."); score += 3; }
  const legacy = ["font", "center", "marquee", "blink", "frameset", "big"].filter(t => new RegExp(`<${t}[\\s>]`, "i").test(h));
  if (legacy.length) { findings.push(`Uses legacy HTML tags (${legacy.join(", ")}).`); score += Math.min(3, legacy.length + 1); }
  const tables = (h.match(/<table[\s>]/gi) || []).length;
  const divs = (h.match(/<div[\s>]/gi) || []).length;
  if (tables >= 4 && tables > divs) { findings.push("Page is laid out with nested tables."); score += 2; }
  const fixed = /(width\s*[:=]\s*["']?(?:9\d\d|1[0-2]\d\d)\s*(?:px)?)/i.test(h);
  const hasMedia = /@media/i.test(h);
  if (fixed && !hasMedia) { findings.push("Fixed-width layout with no responsive (@media) rules."); score += 2; }
  const tiny = (h.match(/font-size\s*:\s*(?:[6-9]|10)px/gi) || []).length;
  if (tiny >= 3) { findings.push("Several very small text sizes (10px or less)."); score += 1; }
  if (/^http:\/\//i.test(pageUrl)) { findings.push("Served over plain HTTP (browsers flag it as not secure)."); score += 1; }
  if (/<(embed|object)[^>]+(\.swf|shockwave)/i.test(h)) { findings.push("Relies on Flash content."); score += 2; }
  return { findings, score };
}

const EMAIL_RE = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g;
const PHONE_RE = /(?:\+?1[\s.-]?)?\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b/g;
const BAD_EMAIL = /\.(png|jpe?g|gif|webp|svg|css|js)$|sentry|wixpress|example\.com|domain\.com|yourname|@2x/i;

function parseJsonLd(html) {
  const out = [];
  const re = /<script[^>]+type=["']application\/ld\+json["'][^>]*>([\s\S]*?)<\/script>/gi;
  let m;
  while ((m = re.exec(html))) {
    try {
      const parsed = JSON.parse(m[1].trim());
      const stack = Array.isArray(parsed) ? [...parsed] : [parsed];
      while (stack.length) {
        const n = stack.pop();
        if (!n || typeof n !== "object") continue;
        out.push(n);
        if (Array.isArray(n["@graph"])) stack.push(...n["@graph"]);
      }
    } catch { /* malformed block, skip */ }
  }
  return out;
}

// Widget titles and error pages that must never be treated as a business name.
const JUNK_NAME = /^(chat|live chat|re ?captcha|captcha|home|home ?page|welcome|contact( us)?|menu|search|log ?in|sign ?in|just a moment.*|attention required.*|access denied|forbidden|page not found|404.*|untitled|loading.*)$/i;
// SEO headlines ("Best Electrician in Austin, TX") are built only from words like these.
const GENERIC = new Set("electrician electricians electrical electric services service contractor contractors company best top local licensed residential commercial emergency expert experts trusted affordable your the in near me and of for austin tx texas".split(" "));
const squash = s => String(s).toLowerCase().replace(/&/g, "and").replace(/[^a-z0-9]/g, "");
const tidy = s => decodeEntities(s).replace(/\s+/g, " ").replace(/\s+(logo|home ?page)$/i, "").replace(/^(welcome to|home of)\s+/i, "").replace(/[\s,|.–—-]+$/, "").trim();

/** candidates: [text, sourceWeight]. The name that agrees with the web address wins; a guess returns "". */
function pickName(candidates, host = "") {
  const domain = squash(String(host).replace(/^www\./, "").split(".")[0]);
  let best = "", bestScore = 0;
  for (const [raw, weight] of candidates) {
    const name = tidy(raw || "");
    if (!name || name.length > 80 || JUNK_NAME.test(name) || /\.(png|jpe?g|svg|gif|webp)$|_|\blogo\b/i.test(name)) continue;
    const flat = squash(name);
    const words = name.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
    const exact = domain && (flat === domain || (flat.length > 5 && (domain.includes(flat) || flat.includes(domain))));
    const shared = domain ? words.filter(w => w.length > 2 && !GENERIC.has(w) && domain.includes(w)).length : 0;
    if (!exact && words.every(w => GENERIC.has(w) || /^\d+$/.test(w))) continue;
    const score = weight + (exact ? 10 : 0) + shared * 4;
    // A bare page title with nothing tying it to the address is not trustworthy.
    if (domain && weight < 2 && !exact && !shared) continue;
    if (score > bestScore) { best = name; bestScore = score; }
  }
  return best.slice(0, 120);
}

function extractContact(html, host = "") {
  const h = String(html || "");
  const ld = parseJsonLd(h).find(n => /LocalBusiness|Electrician|HomeAndConstructionBusiness|Organization|Store|ProfessionalService/i.test(JSON.stringify(n["@type"] || "")));
  const og = h.match(/<meta[^>]+property=["']og:site_name["'][^>]+content=["']([^"']+)["']/i) || h.match(/<meta[^>]+content=["']([^"']+)["'][^>]+property=["']og:site_name["']/i);
  const title = h.match(/<title[^>]*>([^<]+)<\/title>/i);
  const logo = [...h.matchAll(/<img\b[^>]*>/gi)].map(m => m[0]).filter(t => /logo/i.test(t))
    .map(t => (t.match(/\balt=(?:"([^"]*)"|'([^']*)')/i) || []).slice(1).find(Boolean)).filter(Boolean);
  const text = h.replace(/<(script|style)[\s\S]*?<\/\1>/gi, " ").replace(/<[^>]+>/g, " ");
  const owner = text.match(/(?:©|&copy;|copyright)\s*(?:\(c\)\s*)?(?:\d{4}\s*[-–]?\s*(?:\d{4})?\s*)?(?:by\s+)?([A-Z][A-Za-z0-9&'’ .-]{2,60}?)(?=\s*(?:\.|\||,|All [Rr]ights|$|\n))/i);
  const name = pickName([
    [ld && typeof ld.name === "string" ? ld.name : "", 4],
    [og ? og[1] : "", 3],
    [owner ? owner[1] : "", 3],
    ...logo.slice(0, 3).map(n => [n, 2]),
    ...(title ? title[1].split(/\s[|–—-]\s|\||:\s/).map(n => [n, 1]) : []),
  ], host);
  let phone = "";
  const tel = h.match(/href=["']tel:([^"']+)["']/i);
  if (tel) phone = decodeURIComponent(tel[1]).replace(/[^+0-9 ().-]/g, "").trim();
  if (!phone && ld && typeof ld.telephone === "string") phone = ld.telephone.replace(/[^+0-9 ().-]/g, "").trim();
  if (!phone) { const m = h.replace(/<script[\s\S]*?<\/script>/gi, "").match(PHONE_RE); if (m) phone = m[0].trim(); }

  let email = "";
  const mail = h.match(/href=["']mailto:([^"'?]+)/i);
  // email-find rejects look-alikes such as Chrome's frame-…@mhtml.blink
  const usable = e => !BAD_EMAIL.test(e) && require("./email-find").validateShape(e).ok;
  if (mail && usable(mail[1].trim())) email = mail[1].trim();
  if (!email) email = (h.match(EMAIL_RE) || []).find(usable) || "";

  let street = "", city = "", zip = "";
  const addr = ld && ld.address;
  if (addr && typeof addr === "object") { street = String(addr.streetAddress || ""); city = String(addr.addressLocality || ""); zip = String(addr.postalCode || ""); }
  return { name, phone, email, street: street.slice(0, 120), city: city.slice(0, 80), zip: zip.slice(0, 20) };
}

function decodeEntities(s) {
  return String(s || "").replace(/&amp;/g, "&").replace(/&quot;/g, '"').replace(/&#0?39;|&apos;/g, "'").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&nbsp;/g, " ");
}

function hexToHsl(hex) {
  const r = parseInt(hex.slice(1, 3), 16) / 255, g = parseInt(hex.slice(3, 5), 16) / 255, b = parseInt(hex.slice(5, 7), 16) / 255;
  const max = Math.max(r, g, b), min = Math.min(r, g, b), l = (max + min) / 2;
  const d = max - min;
  const s = d === 0 ? 0 : d / (1 - Math.abs(2 * l - 1));
  return { s, l };
}
function pickThemeColor(html) {
  const h = String(html || "");
  const meta = h.match(/<meta[^>]+name=["']theme-color["'][^>]+content=["'](#[0-9a-fA-F]{6})["']/i);
  if (meta) { const { s, l } = hexToHsl(meta[1]); if (s > 0.2 && l > 0.1 && l < 0.85) return meta[1].toLowerCase(); }
  const counts = new Map();
  for (const m of h.matchAll(/#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b/g)) {
    let hex = m[1].toLowerCase();
    if (hex.length === 3) hex = hex.split("").map(c => c + c).join("");
    hex = "#" + hex;
    const { s, l } = hexToHsl(hex);
    if (s < 0.35 || l < 0.2 || l > 0.7) continue;
    counts.set(hex, (counts.get(hex) || 0) + 1);
  }
  const best = [...counts.entries()].sort((a, b) => b[1] - a[1])[0];
  return best ? best[0] : "#2563eb";
}

const CAPTCHA_RE = /g-recaptcha|recaptcha\/api|hcaptcha|cf-turnstile|turnstile\/v0|captcha/i;
const OPTOUT_RE = /no[\s-]+(soliciting|solicitation|solicitors)|do\s+not\s+solicit|no\s+unsolicited/i;

/** Finds a contact form (one with a textarea and a submit control) in raw HTML. */
function analyzeContactForm(html) {
  const h = String(html || "");
  const optOut = OPTOUT_RE.test(h);
  const forms = [...h.matchAll(/<form\b[\s\S]*?<\/form>/gi)].map(m => m[0]);
  for (const f of forms) {
    if (!/<textarea\b/i.test(f)) continue;
    const hasSubmit = /<input[^>]+type=["']?submit/i.test(f) || /<button\b(?![^>]*type=["']?(?:button|reset))[^>]*>/i.test(f);
    if (!hasSubmit) continue;
    const fields = [...f.matchAll(/<(input|textarea|select)\b([^>]*)>/gi)].map(m => {
      const attrs = m[2];
      const get = (a) => { const x = attrs.match(new RegExp(`${a}=["']([^"']*)["']`, "i")); return x ? x[1] : ""; };
      return { tag: m[1].toLowerCase(), type: get("type") || (m[1].toLowerCase() === "textarea" ? "textarea" : "text"), name: get("name"), required: /\brequired\b/i.test(attrs) };
    }).filter(x => !["hidden", "submit", "button", "image", "reset"].includes(x.type));
    return { found: true, fields, hasCaptcha: CAPTCHA_RE.test(f) || CAPTCHA_RE.test(h), optOut };
  }
  return { found: false, fields: [], hasCaptcha: CAPTCHA_RE.test(h), optOut };
}

function contactLinks(html, baseUrl) {
  const out = [];
  for (const m of String(html || "").matchAll(/<a\b[^>]*href=["']([^"'#]+)["'][^>]*>([\s\S]*?)<\/a>/gi)) {
    const text = m[2].replace(/<[^>]+>/g, " ");
    if (!/contact|get\s+in\s+touch|quote|estimate/i.test(m[1] + " " + text)) continue;
    try {
      const abs = new URL(m[1], baseUrl);
      if (abs.origin !== new URL(baseUrl).origin) continue;
      if (/^(tel|mailto):/i.test(abs.href)) continue;
      out.push(abs.href.split("#")[0]);
    } catch { /* skip */ }
  }
  return [...new Set(out)];
}

// ── FIRECRAWL STEPS ──────────────────────────────────────────────
async function searchBusinesses(query, limit) {
  const r = await firecrawl("/search", { query, limit, sources: ["web"] });
  const web = (r.data && r.data.web) || (Array.isArray(r.data) ? r.data : []);
  return web.map(x => ({ url: x.url, title: x.title || "" })).filter(x => x.url);
}
async function scrapeHtml(u) {
  const r = await firecrawl("/scrape", { url: u, formats: ["html"], onlyMainContent: false, timeout: 30000 });
  return (r.data && r.data.html) || "";
}

/**
 * Find up to `limit` qualified prospects. `known(business)` → true to skip (already contacted/opted out).
 * Returns { prospects, scanned, skipped:[{url,reason}] }.
 */
async function findProspects({ industry, city, limit, known, log = () => {} } = {}) {
  const c = Config.cfg();
  const q = `${industry} ${city}`.trim();
  const candidates = await searchBusinesses(q, Math.min(c.maxCandidates, 40));
  const prospects = [], skipped = [];
  const seenHosts = new Set();
  const existing = (await Store.listJobs().catch(() => [])).map(j => Store.hostOf(j.business && j.business.website));
  existing.forEach(h => h && seenHosts.add(h));
  let scanned = 0;

  for (const cand of candidates) {
    if (prospects.length >= limit) break;
    const origin = originOf(cand.url);
    const host = Store.hostOf(cand.url);
    if (!origin || isDirectory(cand.url)) { skipped.push({ url: cand.url, reason: "directory/non-business" }); continue; }
    if (seenHosts.has(host)) { skipped.push({ url: cand.url, reason: "already handled" }); continue; }
    seenHosts.add(host);
    scanned++;
    try {
      log(`Checking ${origin}`);
      const html = await scrapeHtml(origin);
      if (!html) { skipped.push({ url: origin, reason: "empty page" }); continue; }

      const weak = weaknessFindings(html, origin);
      if (weak.score < c.minWeakness || weak.findings.length < 2) { skipped.push({ url: origin, reason: `looks fine (score ${weak.score})` }); continue; }

      const info = extractContact(html, host);
      if (!info.name || (!info.phone && !info.email)) { skipped.push({ url: origin, reason: "no usable name/contact details" }); continue; }
      const business = { ...info, industry, facts: require("./revamp-copy").pageFacts(html), website: origin, theme_color: pickThemeColor(html), images: require("./revamp-assets").ownImageUrls(html, origin) };
      if (known && known(business)) { skipped.push({ url: origin, reason: "already contacted/opted out" }); continue; }

      // Contact form: homepage first, then likely contact pages.
      let form = analyzeContactForm(html), contactUrl = form.found ? origin : null, optOut = form.optOut;
      if (!form.found) {
        const tries = [...contactLinks(html, origin), `${origin}/contact`, `${origin}/contact-us`].slice(0, 3);
        for (const t of [...new Set(tries)]) {
          try {
            const page = await scrapeHtml(t);
            const f = analyzeContactForm(page);
            optOut = optOut || f.optOut;
            if (f.found) { form = f; contactUrl = t; break; }
          } catch { /* next */ }
        }
      }
      if (optOut) { skipped.push({ url: origin, reason: "no-solicitation notice" }); continue; }

      prospects.push({
        business: { ...business, contact_url: contactUrl },
        form: { found: !!contactUrl, fields: form.fields, hasCaptcha: form.hasCaptcha },
        findings: weak.findings,
        weakness: weak.score,
      });
    } catch (e) {
      skipped.push({ url: origin, reason: e.message.slice(0, 120) });
    }
  }
  return { prospects, scanned, skipped };
}

module.exports = {
  setFetch, findProspects, weaknessFindings, extractContact, pickThemeColor,
  analyzeContactForm, contactLinks, isDirectory,
};
