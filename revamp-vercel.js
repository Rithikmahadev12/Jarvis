"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — WEBSITE REVAMP: Vercel deploys
//
// Talks to Vercel's REST API directly (no CLI, no login — just a
// token) so it runs identically on Render and in GitHub Actions.
//
//   upload each file   POST /v2/files          (sha1 digest header)
//   create deployment  POST /v13/deployments   (one project per site)
//   wait for READY     GET  /v13/deployments/:id
//   make it public     PATCH /v9/projects/:id  (ssoProtection: null)
//   count projects     GET  /v9/projects       (paged)
//
// ACCOUNT POOL: tokens VERCEL_TOKEN, VERCEL_TOKEN2 … are tried in
// order; an account is "full" at REVAMP_VERCEL_MAX_PROJECTS. When one
// gets within REVAMP_VERCEL_WARN_BUFFER of full you get ONE WhatsApp
// warning telling you which env var to add next.
// ═══════════════════════════════════════════════════════════════

const fs     = require("fs");
const path   = require("path");
const crypto = require("crypto");
const Config = require("./revamp-config");
const Site   = require("./revamp-site");

const API = "https://api.vercel.com";
let _fetch = (...a) => fetch(...a);
function setFetch(fn) { _fetch = fn; }            // tests inject a fake
const sleep = (ms) => new Promise(r => setTimeout(r, ms));

function url(acct, pathname, query = {}) {
  const u = new URL(API + pathname);
  if (acct.teamId) u.searchParams.set("teamId", acct.teamId);
  for (const [k, v] of Object.entries(query)) if (v != null) u.searchParams.set(k, String(v));
  return u.toString();
}

async function call(acct, method, pathname, { query, body, headers = {}, rawBody } = {}) {
  const init = { method, headers: { Authorization: `Bearer ${acct.token}`, ...headers } };
  if (rawBody !== undefined) init.body = rawBody;
  else if (body !== undefined) { init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json"; }
  const res = await _fetch(url(acct, pathname, query), init);
  let data = null;
  const text = await res.text();
  try { data = text ? JSON.parse(text) : null; } catch { data = { raw: text.slice(0, 300) }; }
  return { ok: res.ok, status: res.status, data };
}

function errText(r) {
  const e = r.data && (r.data.error || r.data);
  const msg = e && (e.message || e.code || e.raw) ? `${e.code || ""} ${e.message || e.raw || ""}`.trim() : JSON.stringify(r.data || {}).slice(0, 200);
  return `Vercel ${r.status}: ${msg}`;
}

// ── PROJECT COUNT ────────────────────────────────────────────────
async function countProjects(acct) {
  let total = 0, until = null;
  for (let page = 0; page < 30; page++) {
    const r = await call(acct, "GET", "/v9/projects", { query: { limit: 100, until } });
    if (!r.ok) throw new Error(errText(r));
    total += (r.data.projects || []).length;
    const next = r.data.pagination && r.data.pagination.next;
    if (!next) break;
    until = next;
  }
  return total;
}

/** First configured account that still has room. */
async function pickAccount() {
  const accounts = Config.vercelAccounts();
  if (!accounts.length) return { error: "none_configured", message: "No VERCEL_TOKEN is set." };
  const max = Config.cfg().vercelMaxProjects;
  const checked = [];
  for (const acct of accounts) {
    let count;
    try { count = await countProjects(acct); }
    catch (e) { checked.push({ index: acct.index, error: e.message }); continue; }
    checked.push({ index: acct.index, count });
    if (count < max) return { account: acct, count, checked };
  }
  return { error: "all_full", message: "Every Vercel account is full or unreachable.", checked };
}

// ── CAPACITY WARNING STATE (so you only get pinged once per account) ──
const ALERT_KEY = "revamp/alerts.json";
const ALERT_LOCAL = path.join(__dirname, "data", "revamp", "alerts.json");
function persistence() { try { const p = require("./persistence"); return p.isConfigured() ? p : null; } catch { return null; } }
async function loadAlerts() {
  const p = persistence();
  if (p) return (await p.getJSON(ALERT_KEY)) || {};
  try { return JSON.parse(fs.readFileSync(ALERT_LOCAL, "utf8")); } catch { return {}; }
}
async function saveAlerts(obj) {
  const p = persistence();
  if (p) { await p.putJSON(ALERT_KEY, obj); return; }
  fs.mkdirSync(path.dirname(ALERT_LOCAL), { recursive: true });
  fs.writeFileSync(ALERT_LOCAL, JSON.stringify(obj, null, 2));
}

/**
 * Call after each deploy with the new project count. Returns a message to WhatsApp
 * the owner, or null if nothing needs saying (or it was already said).
 */
async function capacityMessage(acct, countAfter) {
  const { vercelMaxProjects: max, vercelWarnBuffer: buffer } = Config.cfg();
  const alerts = await loadAlerts();
  const keyName = String(acct.index);
  const accounts = Config.vercelAccounts();
  const isLast = acct.index === Math.max(...accounts.map(a => a.index));
  if (countAfter < max - buffer) {
    if (alerts[keyName]) { delete alerts[keyName]; await saveAlerts(alerts); }
    return null;
  }
  if (alerts[keyName]) return null;
  alerts[keyName] = new Date().toISOString();
  await saveAlerts(alerts);
  const left = Math.max(0, max - countAfter);
  const nextVar = Config.nextVercelEnvName();
  return isLast
    ? `Heads up: Vercel account #${acct.index} is nearly full (${countAfter}/${max} projects, ${left} left) and there's no spare account after it. ` +
      `Create another Vercel account, make a token (vercel.com → Account Settings → Tokens), and add it as ${nextVar} in Render and in the GitHub repo secrets. Builds will pause when this one fills up.`
    : `Vercel account #${acct.index} is nearly full (${countAfter}/${max}). New sites will move to the next account automatically.`;
}

// ── DEPLOY ───────────────────────────────────────────────────────
function projectNameFor(businessName) {
  const slug = String(businessName || "site").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40) || "site";
  return `${slug}-${crypto.randomBytes(2).toString("hex")}`;
}

async function uploadAll(acct, files) {
  const queue = files.map(f => {
    const buf = fs.readFileSync(f.abs);
    return { rel: f.rel, size: buf.length, buf, sha: crypto.createHash("sha1").update(buf).digest("hex") };
  });
  const unique = new Map(queue.map(q => [q.sha, q]));
  const todo = [...unique.values()];
  let i = 0;
  async function worker() {
    while (i < todo.length) {
      const f = todo[i++];
      const r = await call(acct, "POST", "/v2/files", {
        rawBody: f.buf,
        headers: { "Content-Type": "application/octet-stream", "x-vercel-digest": f.sha },
      });
      if (!r.ok && r.status !== 409) throw new Error(`Upload of ${f.rel} failed — ${errText(r)}`);
    }
  }
  await Promise.all(Array.from({ length: Math.min(6, todo.length) }, worker));
  return queue.map(q => ({ file: q.rel, sha: q.sha, size: q.size }));
}

function pickAlias(aliases, projectName, fallbackHost) {
  const list = (aliases || []).filter(a => typeof a === "string");
  const exact = list.find(a => a === `${projectName}.vercel.app`);
  if (exact) return `https://${exact}`;
  const vercelApp = list.filter(a => a.endsWith(".vercel.app")).sort((a, b) => a.length - b.length)[0];
  return `https://${vercelApp || fallbackHost}`;
}

/**
 * Deploy siteDir as a brand-new production project on `acct`.
 * Returns { ok, url, projectName, projectId, deploymentId } or { ok:false, error }.
 */
async function deploySite(acct, siteDir, businessName, { pollMs = 2000, maxPolls = 60, projectName: existing } = {}) {
  const projectName = existing || projectNameFor(businessName); // existing = update that site in place
  try {
    const files = await uploadAll(acct, Site.listFiles(siteDir));
    const created = await call(acct, "POST", "/v13/deployments", {
      query: { skipAutoDetectionConfirmation: 1 },
      body: {
        name: projectName,
        files,
        target: "production",
        projectSettings: { framework: null, buildCommand: null, installCommand: null, outputDirectory: null, devCommand: null },
      },
    });
    if (!created.ok) return { ok: false, error: errText(created) };
    const dep = created.data;
    const projectId = dep.projectId || null;

    let state = dep.readyState || "QUEUED", last = dep;
    for (let n = 0; n < maxPolls && state !== "READY"; n++) {
      if (state === "ERROR" || state === "CANCELED") return { ok: false, error: `Deployment ${state.toLowerCase()}.` };
      await sleep(pollMs);
      const g = await call(acct, "GET", `/v13/deployments/${encodeURIComponent(dep.id)}`);
      if (g.ok) { last = g.data; state = g.data.readyState || g.data.status || state; }
    }
    if (state !== "READY") return { ok: false, error: `Deployment still "${state}" after waiting.` };

    // Make the project publicly viewable (no Vercel login wall). Best effort.
    const target = projectId || projectName;
    await call(acct, "PATCH", `/v9/projects/${encodeURIComponent(target)}`, { body: { ssoProtection: null } }).catch(() => null);

    return {
      ok: true,
      url: pickAlias(last.alias, projectName, last.url || dep.url),
      projectName,
      projectId,
      deploymentId: dep.id,
    };
  } catch (e) {
    return { ok: false, error: e.message };
  }
}

/** Open the URL with no credentials and check it really serves the site. */
async function verifyPublic(siteUrl, expectText, { tries = 4, waitMs = 3000 } = {}) {
  let lastErr = "no attempt";
  for (let t = 0; t < tries; t++) {
    try {
      const res = await _fetch(siteUrl, { redirect: "follow" });
      const body = await res.text();
      const finalUrl = res.url || siteUrl;
      if (/vercel\.com\/(login|sso)|Authentication Required/i.test(finalUrl + " " + body.slice(0, 2000))) {
        lastErr = "Preview is behind a Vercel login wall.";
      } else if (!res.ok) {
        lastErr = `HTTP ${res.status}`;
      } else if (!/<html|<!doctype/i.test(body.slice(0, 500))) {
        lastErr = "Response is not an HTML page.";
      } else {
        return { ok: true, status: res.status };
      }
    } catch (e) { lastErr = e.message; }
    await sleep(waitMs);
  }
  return { ok: false, error: lastErr };
}

async function deleteProject(acct, idOrName) {
  const r = await call(acct, "DELETE", `/v9/projects/${encodeURIComponent(idOrName)}`);
  return { ok: r.ok || r.status === 404, status: r.status };
}

function accountByIndex(index) {
  return Config.vercelAccounts().find(a => a.index === Number(index)) || null;
}

module.exports = {
  setFetch, countProjects, pickAccount, capacityMessage, deploySite, verifyPublic,
  deleteProject, accountByIndex, projectNameFor, pickAlias,
};
