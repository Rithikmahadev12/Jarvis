"use strict";
// Offline tests for the website-revamp feature. No network, no real keys.
//   node tests/revamp.test.js
// The form tests need Playwright + Chromium (the revamp-send workflow installs them;
// locally: npm i --no-save playwright && npx playwright install chromium).
// They are skipped with a notice if Playwright isn't available.

const assert = require("assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const http = require("http");

let passed = 0, failed = 0;
const pending = [];
function test(name, fn) { pending.push({ name, fn }); }
async function runAll() {
  for (const { name, fn } of pending) {
    try { await fn(); passed++; console.log(`  ok   ${name}`); }
    catch (e) { failed++; console.log(`  FAIL ${name}\n       ${e.stack.split("\n").slice(0, 4).join("\n       ")}`); }
  }
  console.log(`\n${passed} passed, ${failed} failed`);
  process.exit(failed ? 1 : 0);
}

// Keep tests away from any real state.
process.env.B2_ENDPOINT = ""; process.env.B2_BUCKET = ""; process.env.B2_KEY_ID = ""; process.env.B2_APP_KEY = "";
const ROOT = path.join(__dirname, "..");
const Config = require(path.join(ROOT, "revamp-config"));
const Site   = require(path.join(ROOT, "revamp-site"));
const Scout  = require(path.join(ROOT, "revamp-scout"));
const Form   = require(path.join(ROOT, "revamp-form"));
const Store  = require(path.join(ROOT, "revamp-store"));
const Vercel = require(path.join(ROOT, "revamp-vercel"));
const Revamp = require(path.join(ROOT, "revamp"));

// ── CONFIG ───────────────────────────────────────────────────────
test("config: empty strings count as unset (GitHub passes unset secrets as '')", () => {
  process.env.REVAMP_BATCH_SIZE = ""; process.env.SENDER_NAME = "  ";
  const c = Config.cfg();
  assert.strictEqual(c.batchSize, 5); assert.strictEqual(c.senderName, "Jarvis");
  assert.strictEqual(c.priceHosted, 25); assert.strictEqual(c.priceTransfer, 20);
});
test("config: vercel token pool reads VERCEL_TOKEN, VERCEL_TOKEN2… in order", () => {
  process.env.VERCEL_TOKEN = "t1"; process.env.VERCEL_TOKEN2 = ""; process.env.VERCEL_TOKEN3 = "t3"; process.env.VERCEL_TEAM_ID3 = "team_3";
  const a = Config.vercelAccounts();
  assert.deepStrictEqual(a.map(x => x.index), [1, 3]);
  assert.strictEqual(a[1].teamId, "team_3");
  assert.strictEqual(Config.nextVercelEnvName(), "VERCEL_TOKEN2");
});
test("config: github token falls back across the three .env names", () => {
  delete process.env.GITHUB_DISPATCH_TOKEN; delete process.env.GITHUB_TOKEN; process.env.GITHUB_BOUNTY_TOKEN = "bounty";
  assert.strictEqual(Config.githubToken(), "bounty");
  process.env.GITHUB_TOKEN = "gh"; assert.strictEqual(Config.githubToken(), "gh");
});
test("config: message mentions both prices, email, the callback offer and the AI disclosure", () => {
  const m = Config.buildMessage({ businessName: "Bright Electric", previewUrl: "https://x.vercel.app", sender: { name: "Jarvis", email: "j@agentmail.to", phone: "+1 555 010 0199" } });
  assert.match(m.text, /\$25/); assert.match(m.text, /\$20/); assert.match(m.text, /j@agentmail\.to/);
  assert.match(m.text, /reply with your number/); assert.match(m.text, /Jarvis, my AI assistant, will call you/);
  assert.match(m.text, /https:\/\/x\.vercel\.app/);
  assert.match(m.text, /just say stop/);
  assert.doesNotMatch(m.text, /555 010 0199/);   // the sender's own number is never advertised
  const noEmail = Config.buildMessage({ businessName: "B", previewUrl: "u", sender: { name: "Jarvis", email: "", phone: "+1 555 010 0199" } });
  assert.doesNotMatch(noEmail.text, /call/);     // no way to reply, so no callback offer either
});

// ── SITE GENERATOR ───────────────────────────────────────────────
test("site: generates files, writes business.js, replaces the placeholder name", () => {
  const out = fs.mkdtempSync(path.join(os.tmpdir(), "rv-"));
  const r = Site.createSite({ name: "Bright & Co Electric", phone: "(512) 555-0100", email: "hi@bright.com", city: "Austin", theme_color: "#d97706" }, out);
  const biz = fs.readFileSync(path.join(r.siteDir, "business.js"), "utf8");
  assert.match(biz, /^window\.WEBSITE_BUSINESS = \{/);
  assert.match(biz, /"theme_color":"#d97706"/);
  const html = fs.readFileSync(path.join(r.siteDir, "index.html"), "utf8");
  assert.ok(!html.includes("Your Company")); assert.ok(html.includes("Bright &amp; Co Electric"));
  assert.ok(fs.existsSync(path.join(r.siteDir, "vercel.json"))); assert.ok(!fs.existsSync(path.join(r.siteDir, ".prepared.json")));
  assert.ok(r.seconds < 5);
});
test("site: hostile names can't break out of the script or the HTML", () => {
  const out = fs.mkdtempSync(path.join(os.tmpdir(), "rv-"));
  const r = Site.createSite({ name: "</script><script>alert(1)</script>", phone: "555 123 4567" }, out);
  const biz = fs.readFileSync(path.join(r.siteDir, "business.js"), "utf8");
  assert.ok(!biz.includes("</script>")); assert.ok(!/<script>alert/.test(fs.readFileSync(path.join(r.siteDir, "index.html"), "utf8")));
  const sandbox = { window: {} }; new Function("window", biz)(sandbox.window);
  assert.strictEqual(sandbox.window.WEBSITE_BUSINESS.name, "</script><script>alert(1)</script>");   // data survives, intact
});
test("site: validation rejects bad input", () => {
  assert.throws(() => Site.validate({ name: "", phone: "555 123 4567" }), /name is required/);
  assert.throws(() => Site.validate({ name: "A" }), /phone number or an email/);
  assert.throws(() => Site.validate({ name: "A", phone: "abc" }), /phone number/);
  assert.throws(() => Site.validate({ name: "A", email: "nope" }), /valid email/);
  assert.throws(() => Site.validate({ name: "A", email: "a@b.co", theme_color: "red" }), /hex colour/);
  assert.throws(() => Site.validate({ name: "A", email: "a@b.co", template: "plumber" }), /not available/);
});

// ── SCOUT HELPERS ────────────────────────────────────────────────
const WEAK_HTML = `<html><head><title>Joe's Electric | Home</title></head><body>
<table width="960"><tr><td><font size=2>Welcome</font></td></tr></table><center>x</center><table><tr><td></td></tr></table><table><tr><td></td></tr></table><table><tr><td></td></tr></table>
<a href="tel:+15125550100">Call</a> <a href="mailto:joe@joeselectric.com">email</a> <a href="/contact-us">Contact Us</a>
<div style="color:#d97706">a</div><div style="color:#d97706">b</div><div style="color:#cccccc">c</div></body></html>`;
const MODERN_HTML = `<html><head><meta name="viewport" content="width=device-width"><title>Modern</title><style>@media(max-width:600px){}</style></head><body><div>hi</div></body></html>`;
test("scout: weak page is flagged with concrete findings; modern page is not", () => {
  const w = Scout.weaknessFindings(WEAK_HTML, "http://joes.com");
  assert.ok(w.score >= 3 && w.findings.length >= 3, JSON.stringify(w));
  const m = Scout.weaknessFindings(MODERN_HTML, "https://modern.com");
  assert.strictEqual(m.score, 0);
});
test("scout: contact + colour extraction", () => {
  const c = Scout.extractContact(WEAK_HTML);
  assert.strictEqual(c.name, "Joe's Electric"); assert.match(c.phone, /5125550100/); assert.strictEqual(c.email, "joe@joeselectric.com");
  assert.strictEqual(Scout.pickThemeColor(WEAK_HTML), "#d97706");
  assert.strictEqual(Scout.pickThemeColor("<p>no colours</p>"), "#2563eb");
});
test("scout: json-ld address is parsed", () => {
  const ld = `<script type="application/ld+json">{"@graph":[{"@type":"Electrician","name":"Spark Pros","telephone":"512-555-0111","address":{"streetAddress":"1 Main St","addressLocality":"Austin","postalCode":"78701"}}]}</script>`;
  const c = Scout.extractContact(`<html>${ld}</html>`);
  assert.deepStrictEqual([c.name, c.phone, c.street, c.city, c.zip], ["Spark Pros", "512-555-0111", "1 Main St", "Austin", "78701"]);
});
test("scout: contact-form detection, captcha, and no-solicit notice", () => {
  const good = Scout.analyzeContactForm(`<form><input name="email" type="email" required><textarea name="msg"></textarea><button type="submit">Send</button></form>`);
  assert.ok(good.found && !good.hasCaptcha && good.fields.length === 2);
  assert.ok(Scout.analyzeContactForm(`<form><input name="q"><button>Search</button></form>`).found === false);
  assert.ok(Scout.analyzeContactForm(`<form><textarea></textarea><div class="g-recaptcha"></div><button>Go</button></form>`).hasCaptcha);
  assert.ok(Scout.analyzeContactForm(`<p>No soliciting please.</p>`).optOut);
});
test("scout: directories are never pitched, and 'governors' isn't mistaken for .gov", () => {
  assert.ok(Scout.isDirectory("https://www.yelp.com/biz/x")); assert.ok(Scout.isDirectory("https://austin.gov/x"));
  assert.ok(Scout.isDirectory("https://sites.google.com/x"));
  assert.ok(!Scout.isDirectory("https://governorselectric.com")); assert.ok(!Scout.isDirectory("https://pinex.com"));
});
test("scout: findProspects end-to-end with a fake Firecrawl", async () => {
  process.env.FIRECRAWL_API_KEY = "fc-test";
  const pages = {
    "https://joeselectric.com": WEAK_HTML,
    "https://joeselectric.com/contact-us": `<form><input name="email" type="email" required><textarea></textarea><button type="submit">Send</button></form>`,
    "https://modernsparks.com": MODERN_HTML,
    "https://nosolicit.com": WEAK_HTML.replace("<title>Joe's Electric | Home", "<title>NoSolicit Electric") + "<p>No soliciting.</p>",
  };
  const calls = [];
  Scout.setFetch(async (url, init) => {
    const body = JSON.parse(init.body); calls.push(url.replace("https://api.firecrawl.dev/v2", ""));
    assert.match(init.headers.Authorization, /Bearer fc-test/);
    if (url.endsWith("/search")) return resp({ success: true, data: { web: [
      { url: "https://www.yelp.com/biz/joes" }, { url: "https://joeselectric.com/about" }, { url: "https://modernsparks.com" }, { url: "https://nosolicit.com" }] } });
    return resp({ success: true, data: { html: pages[body.url] || "" } });
  });
  const known = (b) => false;
  const r = await Scout.findProspects({ industry: "electrician", city: "Austin", limit: 5, known });
  assert.strictEqual(r.prospects.length, 1, JSON.stringify(r.skipped));
  const p = r.prospects[0];
  assert.strictEqual(p.business.name, "Joe's Electric"); assert.strictEqual(p.business.contact_url, "https://joeselectric.com/contact-us");
  assert.ok(r.skipped.some(s => /directory/.test(s.reason))); assert.ok(r.skipped.some(s => /no-solicitation/.test(s.reason))); assert.ok(r.skipped.some(s => /looks fine/.test(s.reason)));
  // known() filter
  const r2 = await Scout.findProspects({ industry: "electrician", city: "Austin", limit: 5, known: () => true });
  assert.strictEqual(r2.prospects.length, 0);
});
function resp(json, status = 200) { return { ok: status < 400, status, text: async () => JSON.stringify(json), json: async () => json }; }

// ── STORE (local fallback) ───────────────────────────────────────
test("store: put/get/list/find by id or name, status filter", async () => {
  const dir = path.join(ROOT, "data", "revamp", "jobs"); fs.rmSync(dir, { recursive: true, force: true });
  const id1 = await Store.newJobId(); await Store.putJob({ id: id1, status: "awaiting_approval", business: { name: "Bright Electric" }, createdAt: "2026-01-01" });
  const id2 = await Store.newJobId(); await Store.putJob({ id: id2, status: "submitted", business: { name: "Volt Brothers" }, createdAt: "2026-01-02" });
  assert.strictEqual((await Store.listJobs()).length, 2);
  assert.strictEqual((await Store.listJobs({ status: "submitted" })).length, 1);
  assert.strictEqual((await Store.findByNameOrId("bright"))?.id, id1);
  assert.strictEqual((await Store.findByNameOrId(id2))?.business.name, "Volt Brothers");
  assert.strictEqual(await Store.findByNameOrId("nobody"), null);
  fs.rmSync(path.join(ROOT, "data", "revamp"), { recursive: true, force: true });
});

// ── VERCEL (fake API) ────────────────────────────────────────────
function fakeVercel({ projects = 3, failUpload = false, ssoLogin = false } = {}) {
  const log = []; let uploaded = new Set();
  const fn = async (url, init = {}) => {
    const u = new URL(url); const method = init.method || "GET"; log.push(`${method} ${u.pathname}${u.searchParams.get("teamId") ? "?team" : ""}`);
    if (u.hostname !== "api.vercel.com") {                       // public verification fetch
      return { ok: !ssoLogin, status: ssoLogin ? 401 : 200, url: ssoLogin ? "https://vercel.com/login?next=x" : url, text: async () => "<!doctype html><html></html>" };
    }
    assert.match(init.headers.Authorization, /^Bearer tok/);
    if (u.pathname === "/v9/projects" && method === "GET") return resp({ projects: Array.from({ length: projects }, (_, i) => ({ id: "p" + i })), pagination: { count: projects, next: null } });
    if (u.pathname === "/v2/files") { if (failUpload) return resp({ error: { message: "boom" } }, 500); uploaded.add(init.headers["x-vercel-digest"]); assert.ok(Buffer.isBuffer(init.body)); return resp({}); }
    if (u.pathname === "/v13/deployments" && method === "POST") {
      const b = JSON.parse(init.body);
      assert.ok(b.files.length > 5); assert.ok(b.files.every(f => uploaded.has(f.sha)), "deployment references only uploaded files");
      assert.strictEqual(b.target, "production"); assert.strictEqual(b.projectSettings.framework, null);
      return resp({ id: "dpl_1", url: "x-abc.vercel.app", projectId: "prj_1", readyState: "QUEUED" });
    }
    if (u.pathname === "/v13/deployments/dpl_1") return resp({ id: "dpl_1", readyState: "READY", alias: ["other-team.vercel.app", log.projectAlias || "joes-electric-aaaa.vercel.app"] });
    if (u.pathname.startsWith("/v9/projects/") && method === "PATCH") { assert.deepStrictEqual(JSON.parse(init.body), { ssoProtection: null }); return resp({}); }
    if (u.pathname.startsWith("/v9/projects/") && method === "DELETE") return resp({}, 204);
    throw new Error("unexpected " + method + " " + url);
  };
  fn.log = log; return fn;
}
test("vercel: deploy uploads files, creates a production deployment, waits, un-protects, returns a public alias", async () => {
  const f = fakeVercel(); Vercel.setFetch(f);
  const out = fs.mkdtempSync(path.join(os.tmpdir(), "rv-")); const site = Site.createSite({ name: "Joe's Electric", phone: "555 123 4567" }, out);
  const acct = { index: 1, token: "tok1", teamId: "" };
  const r = await Vercel.deploySite(acct, site.siteDir, "Joe's Electric", { pollMs: 1 });
  assert.ok(r.ok, r.error); assert.match(r.url, /^https:\/\/.+\.vercel\.app$/); assert.strictEqual(r.projectId, "prj_1");
  assert.ok(f.log.some(l => l.startsWith("PATCH /v9/projects/prj_1")));
});
test("vercel: upload failure is reported, not thrown", async () => {
  Vercel.setFetch(fakeVercel({ failUpload: true }));
  const out = fs.mkdtempSync(path.join(os.tmpdir(), "rv-")); const site = Site.createSite({ name: "X", phone: "555 123 4567" }, out);
  const r = await Vercel.deploySite({ index: 1, token: "tok1", teamId: "" }, site.siteDir, "X");
  assert.strictEqual(r.ok, false); assert.match(r.error, /Upload of .* failed/);
});
test("vercel: verifyPublic catches a login wall", async () => {
  Vercel.setFetch(fakeVercel({ ssoLogin: true }));
  const r = await Vercel.verifyPublic("https://x.vercel.app", "", { tries: 1, waitMs: 1 });
  assert.strictEqual(r.ok, false); assert.match(r.error, /login wall/);
  Vercel.setFetch(fakeVercel()); assert.ok((await Vercel.verifyPublic("https://x.vercel.app", "", { tries: 1, waitMs: 1 })).ok);
});
test("vercel: account pool skips full accounts, warns once near the limit, says which env var to add", async () => {
  process.env.VERCEL_TOKEN = "tok1"; process.env.VERCEL_TOKEN2 = ""; process.env.VERCEL_TOKEN3 = ""; process.env.REVAMP_VERCEL_MAX_PROJECTS = "10"; process.env.REVAMP_VERCEL_WARN_BUFFER = "3";
  fs.rmSync(path.join(ROOT, "data", "revamp"), { recursive: true, force: true });
  Vercel.setFetch(fakeVercel({ projects: 4 }));
  const p = await Vercel.pickAccount(); assert.strictEqual(p.account.index, 1); assert.strictEqual(p.count, 4);
  assert.strictEqual(await Vercel.capacityMessage(p.account, 5), null);                       // plenty of room
  const warn = await Vercel.capacityMessage(p.account, 8);                                    // 8 >= 10-3
  assert.match(warn, /nearly full \(8\/10/); assert.match(warn, /VERCEL_TOKEN2/);
  assert.strictEqual(await Vercel.capacityMessage(p.account, 9), null);                       // only once
  Vercel.setFetch(fakeVercel({ projects: 10 }));
  const full = await Vercel.pickAccount(); assert.strictEqual(full.error, "all_full");
  process.env.VERCEL_TOKEN2 = "tok2";                                                         // add a second account → used next
  Vercel.setFetch(fakeVercel({ projects: 10 }));
  assert.strictEqual((await Vercel.pickAccount()).error, "all_full");                          // (fake reports 10 for both)
  fs.rmSync(path.join(ROOT, "data", "revamp"), { recursive: true, force: true });
  delete process.env.VERCEL_TOKEN2; delete process.env.REVAMP_VERCEL_MAX_PROJECTS; delete process.env.REVAMP_VERCEL_WARN_BUFFER;
});

// ── GITHUB DISPATCH + APPROVALS ──────────────────────────────────
test("revamp: dispatch hits the right GitHub endpoint with the right body; maps errors", async () => {
  process.env.GITHUB_REPO = "me/jarvis"; process.env.GITHUB_TOKEN = "ghp_x"; process.env.GITHUB_BRANCH = "";
  let seen;
  Revamp.setFetch(async (url, init) => { seen = { url, init }; return { status: 204, json: async () => ({}) }; });
  const r = await Revamp.dispatchBuild({ industry: "electrician", city: "Austin, TX", count: 99 });
  assert.ok(r.ok); assert.strictEqual(seen.url, "https://api.github.com/repos/me/jarvis/actions/workflows/revamp-build.yml/dispatches");
  const body = JSON.parse(seen.init.body); assert.deepStrictEqual(body, { ref: "main", inputs: { industry: "electrician", city: "Austin, TX", count: "10" } });   // capped at REVAMP_MAX_PER_RUN
  assert.match(seen.init.headers.Authorization, /Bearer ghp_x/);
  Revamp.setFetch(async () => ({ status: 403, json: async () => ({ message: "Resource not accessible" }) }));
  const bad = await Revamp.dispatchSend(); assert.strictEqual(bad.ok, false); assert.match(bad.error, /Actions: read and write/);
  const noCity = await Revamp.dispatchBuild({}); assert.ok(noCity.needCity);
});
test("approvals: strict parsing — only 'yes/no <code>' or 'yes/no all'", () => {
  const P = Revamp.parseApproval;
  assert.deepStrictEqual(P("yes a3f9"), { decision: "yes", all: false, codes: ["a3f9"] });
  assert.deepStrictEqual(P("No a3f9"), { decision: "no", all: false, codes: ["a3f9"] });
  assert.deepStrictEqual(P("yes all please"), { decision: "yes", all: true, codes: [] });
  for (const bad of ["yes", "no", "go all out on the budget", "yes and remind me at 4", "no thanks", "ok", "send me the weather"]) assert.strictEqual(P(bad), null, bad);
});
test("approvals: yes flips to approved + starts send job; no declines; unknown code / no pending is ignored", async () => {
  fs.rmSync(path.join(ROOT, "data", "revamp"), { recursive: true, force: true });
  await Store.putJob({ id: "a3f9", status: "awaiting_approval", business: { name: "Bright Electric" }, createdAt: "2026-01-01", notifiedAt: new Date().toISOString() });
  await Store.putJob({ id: "b2c1", status: "awaiting_approval", business: { name: "Volt Brothers" }, createdAt: "2026-01-02", notifiedAt: new Date().toISOString() });
  const dispatched = []; Revamp.setFetch(async (url) => { dispatched.push(url); return { status: 204, json: async () => ({}) }; });
  assert.strictEqual(await Revamp.processOwnerApproval("yes face"), null);           // code not waiting → ignored
  assert.strictEqual(await Revamp.processOwnerApproval("yes"), null);                // bare yes never sends
  const yes = await Revamp.processOwnerApproval("yes a3f9");
  assert.match(yes, /Approved Bright Electric/); assert.strictEqual((await Store.getJob("a3f9")).status, "approved"); assert.strictEqual(dispatched.length, 1);
  assert.match(dispatched[0], /revamp-send\.yml/);
  const no = await Revamp.processOwnerApproval("no b2c1");
  assert.match(no, /Skipped Volt Brothers/); assert.strictEqual((await Store.getJob("b2c1")).status, "declined");
  assert.strictEqual(await Revamp.processOwnerApproval("yes a3f9"), null);          // already handled → nothing waiting
  fs.rmSync(path.join(ROOT, "data", "revamp"), { recursive: true, force: true });
});
test("delivery: transfer instructions are complete", () => {
  const t = Revamp.transferInstructions({ business: { name: "Bright Electric" } });
  for (const k of ["METHOD A", "METHOD B", "vercel --prod", "business.js", "Domains"]) assert.ok(t.includes(k), k);
});

// ── FORM FILLER (real Chromium against local pages) ─────────────
function formServer() {
  const posts = [];
  const page = (inner) => `<!doctype html><html><body>${inner}</body></html>`;
  const goodForm = (extra = "") => `<form method="post" action="/submit"><label for="n">Your name</label><input id="n" name="name" required>
    <label for="e">Email</label><input id="e" name="email" type="email" required><input name="phone" type="tel" placeholder="Phone">
    <input name="website_url" style="display:none" tabindex="-1"><textarea name="message" required></textarea>
    <label><input type="checkbox" name="newsletter"> Subscribe to our newsletter</label>${extra}<button type="submit">Send</button></form>`;
  const routes = {
    "/good": () => page(goodForm()),
    "/captcha": () => page(goodForm(`<div class="g-recaptcha" style="width:304px;height:78px;border:1px solid #000"></div>`)),
    "/checkbox": () => page(goodForm(`<label><input type="checkbox" name="agree" required> I agree to be contacted by phone</label>`)),
    "/unknown": () => page(goodForm(`<input name="xyz_77" required>`)),
    "/noreach": () => page(`<form method="post" action="/submit"><input name="name" placeholder="Name"><textarea name="message"></textarea><button>Send</button></form>`),
    "/errors": () => page(goodForm()).replace('action="/submit"', 'action="/error"'),
  };
  const server = http.createServer((req, res) => {
    if (req.method === "POST") {
      let body = ""; req.on("data", d => body += d); req.on("end", () => {
        const fields = Object.fromEntries(new URLSearchParams(body)); posts.push({ path: req.url, fields });
        res.setHeader("Content-Type", "text/html");
        res.end(req.url === "/error" ? page(`<p>Error: please correct the highlighted fields</p>` + goodForm()) : page("<h1>Thank you!</h1><p>We received your message.</p>"));
      }); return;
    }
    const r = routes[req.url]; if (!r) { res.statusCode = 404; return res.end("nope"); }
    res.setHeader("Content-Type", "text/html"); res.end(r());
  });
  return { server, posts };
}
const SENDER = { name: "Jarvis Assistant", email: "jarvis@agentmail.test", phone: "+1 555 010 0199" };
const MSG = { subject: "I made a website preview for Joe's Electric", text: "Hi there,\n\nPreview: https://x.vercel.app\n\nBest, Jarvis" };
let playwrightOk = true;
try { require("playwright"); } catch { playwrightOk = false; }

if (!playwrightOk) {
  console.log("  skip form tests: playwright not installed");
} else {
  const fs_ = formServer(); let base;
  test("form: setup local server", async () => { await new Promise(r => fs_.server.listen(0, "127.0.0.1", r)); base = `http://127.0.0.1:${fs_.server.address().port}`; });
  const run = (p) => Form.submitContactForm({ url: base + p, sender: SENDER, message: MSG.text, subject: MSG.subject, business: { name: "Joe's Electric", city: "Austin" }, screenshotDir: path.join(os.tmpdir(), "rv-shots") });

  test("form: classifyField covers the usual fields", () => {
    const c = Form.classifyField;
    assert.strictEqual(c({ tag: "input", type: "email" }), "email"); assert.strictEqual(c({ tag: "input", type: "text", placeholder: "Phone number" }), "phone");
    assert.strictEqual(c({ tag: "input", type: "text", name: "first_name" }), "firstName"); assert.strictEqual(c({ tag: "textarea" }), "message");
    assert.strictEqual(c({ tag: "input", type: "checkbox", label: "Subscribe to newsletter" }), "marketingCheckbox");
    assert.strictEqual(c({ tag: "input", type: "text", name: "zzz" }), "unknown");
  });
  test("form: good form is filled correctly and submitted exactly once; honeypot + newsletter untouched", async () => {
    fs_.posts.length = 0;
    const r = await run("/good");
    assert.strictEqual(r.status, "submitted", JSON.stringify(r)); assert.strictEqual(r.outcome, "confirmation-message");
    assert.strictEqual(fs_.posts.length, 1, "exactly one POST");
    const f = fs_.posts[0].fields;
    assert.strictEqual(f.email, SENDER.email); assert.strictEqual(f.phone, SENDER.phone); assert.strictEqual(f.name, SENDER.name);
    assert.strictEqual(f.message, MSG.text.replace(/\n/g, "\r\n").replace(/\r\r/g, "\r")); // browsers normalise newlines
    assert.ok(!("website_url" in f) || f.website_url === "", "honeypot left empty"); assert.ok(!("newsletter" in f), "newsletter not ticked");
    assert.ok(r.screenshot && fs.existsSync(r.screenshot));
  });
  for (const [route, why] of [["/captcha", /CAPTCHA/], ["/checkbox", /checkbox/], ["/unknown", /can't identify/], ["/noreach", /no email\/phone/i]]) {
    test(`form: ${route} → manual, nothing submitted`, async () => {
      fs_.posts.length = 0; const r = await run(route);
      assert.strictEqual(r.status, "manual", JSON.stringify(r)); assert.match(r.reason, why); assert.strictEqual(fs_.posts.length, 0);
    });
  }
  test("form: validation error after submit → 'uncertain', and still only one POST (never retried)", async () => {
    fs_.posts.length = 0; const r = await run("/errors");
    assert.strictEqual(r.status, "uncertain", JSON.stringify(r)); assert.strictEqual(fs_.posts.length, 1);
  });
  test("form: unreachable page → failed (not submitted)", async () => {
    const r = await Form.submitContactForm({ url: "http://127.0.0.1:9/none", sender: SENDER, message: "m", subject: "s", business: { name: "X" } });
    assert.strictEqual(r.status, "failed");
  });
  test("form: teardown", async () => { fs_.server.close(); });
}

runAll();
