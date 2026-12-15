"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — WEBSITE REVAMP: site generator
//
// Node port of the websitegenerator repo's tools/quick_site.py.
// No AI call, no npm build per business: it copies the prebuilt
// template (templates/<name>/dist) and writes ONE small data file,
// business.js, that the template reads at runtime. Only name, phone,
// email, address and one theme colour ever change per business.
//
// Template layout shipped with Jarvis:
//   templates/electrician/dist/          prebuilt static site
//   templates/electrician/vercel.json
//   templates/electrician/stock-images.json   (image licence info)
//
// To refresh the template, rebuild it in the original repo
// (python3 tools/quick_site.py prepare) and copy its dist/ over.
// ═══════════════════════════════════════════════════════════════

const fs     = require("fs");
const os     = require("os");
const path   = require("path");
const crypto = require("crypto");

const TEMPLATES_DIR = path.join(__dirname, "templates");
const GENERIC = "generic";

function listTemplates() {
  const prepared = fs.existsSync(TEMPLATES_DIR)
    ? fs.readdirSync(TEMPLATES_DIR).filter(n => fs.existsSync(path.join(TEMPLATES_DIR, n, "dist", "index.html")))
    : [];
  // "generic" is rendered in code (revamp-generic.js) from AI-written copy, so it has no dist folder.
  return [...prepared, GENERIC];
}

/**
 * Which template fits a trade. Only electricians get the electrician template;
 * everything else gets the generic one (never electrical copy on a cafe).
 */
function templateFor(industry) {
  return /electric/i.test(String(industry || "")) ? "electrician" : GENERIC;
}

const HEX6 = /^#[0-9a-fA-F]{6}$/;
const PHONE_OK = /^\+?[0-9 ().-]{5,40}$/;
const EMAIL_OK = /^[^\s@<>"\\]+@[^\s@<>"\\]+\.[^\s@<>"\\]+$/;

function validate(data) {
  if (!data || typeof data !== "object") throw new Error("Business details must be an object.");
  // No template and no industry = a legacy caller/job from before the generic template existed: keep electrician.
  const requested = data.template && data.template !== "auto" ? data.template : (data.industry ? templateFor(data.industry) : "electrician");
  const template = requested;
  if (!listTemplates().includes(template)) {
    throw new Error(`Template "${template}" is not available. Available: ${listTemplates().join(", ") || "none"}.`);
  }
  const color = data.theme_color || "#7cc0f7";
  if (typeof color !== "string" || !HEX6.test(color)) throw new Error("Theme colour must be a six-digit hex colour, e.g. #2563eb.");
  const business = { theme_color: color.toLowerCase() };
  for (const key of ["name", "phone", "email", "street", "city", "zip"]) {
    const value = data[key] == null ? "" : data[key];
    if (typeof value !== "string" || value.length > 180 || /[\u0000-\u001f]/.test(value)) throw new Error(`Invalid ${key}.`);
    const v = value.trim();
    if (v) business[key] = v;
  }
  if (typeof data.industry === "string" && data.industry.trim() && data.industry.length <= 80 && !/[\u0000-\u001f]/.test(data.industry)) business.industry = data.industry.trim();
  if (template === GENERIC && data.content && typeof data.content === "object") business.content = data.content;
  if (!business.name) throw new Error("Business name is required.");
  if (!business.phone && !business.email) throw new Error("Provide a phone number or an email address.");
  if (business.phone && !PHONE_OK.test(business.phone)) throw new Error("Use a phone number with digits, spaces, +, brackets or dashes.");
  if (business.email && !EMAIL_OK.test(business.email)) throw new Error("Enter a valid email address.");
  return { template, business };
}

function escapeHtml(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#x27;");
}

// JSON.stringify with every non-ASCII char escaped — mirrors Python's ensure_ascii=True,
// and neutralises "</script>" style injection since "<" can't appear inside a JSON string here.
function safeJson(obj) {
  return JSON.stringify(obj).replace(/[\u007f-\uffff]/g, c => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"))
    .replace(/</g, "\\u003c").replace(/>/g, "\\u003e").replace(/&/g, "\\u0026");
}

function copyDir(src, dest, skip = new Set()) {
  fs.mkdirSync(dest, { recursive: true });
  for (const entry of fs.readdirSync(src, { withFileTypes: true })) {
    if (skip.has(entry.name)) continue;
    const from = path.join(src, entry.name);
    const to = path.join(dest, entry.name);
    if (entry.isDirectory()) copyDir(from, to, skip);
    else fs.copyFileSync(from, to);
  }
}

/**
 * Generate one site. Returns { id, template, business, dir, siteDir, seconds }.
 * outputRoot defaults to a fresh temp dir; the caller deploys siteDir.
 */
function createSite(data, outputRoot) {
  const started = Date.now();
  const { template, business } = validate(data);
  const source = path.join(TEMPLATES_DIR, template);
  const root = outputRoot || fs.mkdtempSync(path.join(os.tmpdir(), "revamp-"));
  fs.mkdirSync(root, { recursive: true });

  const slug = business.name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 48) || "business";
  const id = `${slug}-${crypto.randomBytes(4).toString("hex")}`;
  const dir = path.join(root, id);
  const siteDir = path.join(dir, "site");

  if (template === GENERIC) {
    const Copy = require("./revamp-copy"), Generic = require("./revamp-generic");
    // Content normally arrives stored on the job; the plain fallback keeps a rebuild from ever failing.
    const base = Copy.fallbackCopy({ name: business.name, industry: business.industry, city: business.city, hasPhone: !!business.phone, hasEmail: !!business.email });
    business.content = Copy.validateContent(business.content, base) || base;
    fs.mkdirSync(siteDir, { recursive: true });
    fs.writeFileSync(path.join(siteDir, "index.html"), Generic.render({ business, content: business.content }));
    fs.writeFileSync(path.join(siteDir, "robots.txt"), "User-agent: *\nDisallow: /\n");
    fs.writeFileSync(path.join(siteDir, "vercel.json"), JSON.stringify({ headers: [{ source: "/(.*)", headers: [{ key: "X-Robots-Tag", value: "noindex, nofollow" }] }] }, null, 2));
    const generic = { id, template, business, dir, siteDir, seconds: (Date.now() - started) / 1000 };
    fs.writeFileSync(path.join(dir, "website.json"), JSON.stringify({ ...generic, dir: undefined, siteDir: undefined }, null, 2));
    return generic;
  }

  copyDir(path.join(source, "dist"), siteDir, new Set([".prepared.json"]));
  fs.writeFileSync(path.join(siteDir, "business.js"), "window.WEBSITE_BUSINESS = " + safeJson(business) + ";\n");

  const indexPath = path.join(siteDir, "index.html");
  let page = fs.readFileSync(indexPath, "utf8").split("Your Company").join(escapeHtml(business.name));
  page = page.split("in your area").join("for your home").split("in your local area").join("for your home");
  fs.writeFileSync(indexPath, page);

  const vercelJson = path.join(source, "vercel.json");
  if (fs.existsSync(vercelJson)) fs.copyFileSync(vercelJson, path.join(siteDir, "vercel.json"));
  const stock = path.join(source, "stock-images.json");
  if (fs.existsSync(stock)) fs.copyFileSync(stock, path.join(dir, "stock-images.json"));

  const result = { id, template, business, dir, siteDir, seconds: (Date.now() - started) / 1000 };
  fs.writeFileSync(path.join(dir, "website.json"), JSON.stringify({ ...result, dir: undefined, siteDir: undefined }, null, 2));
  return result;
}

/** Every file in a directory as [{ rel, abs, size }] with forward-slash relative paths. */
function listFiles(dir) {
  const out = [];
  (function walk(d) {
    for (const entry of fs.readdirSync(d, { withFileTypes: true })) {
      const abs = path.join(d, entry.name);
      if (entry.isDirectory()) walk(abs);
      else out.push({ rel: path.relative(dir, abs).split(path.sep).join("/"), abs, size: fs.statSync(abs).size });
    }
  })(dir);
  return out;
}

module.exports = { createSite, validate, listTemplates, templateFor, listFiles, escapeHtml, safeJson };
