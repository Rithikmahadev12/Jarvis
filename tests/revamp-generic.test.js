"use strict";
// Offline tests for the generic (non-electrician) website template.
//   node tests/revamp-generic.test.js
const assert = require("assert");
const fs = require("fs");
const os = require("os");
const path = require("path");

let passed = 0, failed = 0;
const pending = [];
const test = (name, fn) => pending.push({ name, fn });
async function runAll() {
  for (const { name, fn } of pending) {
    try { await fn(); passed++; console.log(`  ok   ${name}`); }
    catch (e) { failed++; console.log(`  FAIL ${name}\n       ${e.stack.split("\n").slice(0, 4).join("\n       ")}`); }
  }
  console.log(`\n${passed} passed, ${failed} failed`);
  process.exit(failed ? 1 : 0);
}

process.env.B2_ENDPOINT = ""; process.env.B2_BUCKET = ""; process.env.B2_KEY_ID = ""; process.env.B2_APP_KEY = "";
const ROOT = path.join(__dirname, "..");
const Site = require(path.join(ROOT, "revamp-site"));
const Copy = require(path.join(ROOT, "revamp-copy"));
const Gen = require(path.join(ROOT, "revamp-generic"));
const Assets = require(path.join(ROOT, "revamp-assets"));
const Brain = require(path.join(ROOT, "revamp-brain"));
const tmp = () => fs.mkdtempSync(path.join(os.tmpdir(), "gen-test-"));

const cafe = { name: "Ember & Oat", industry: "cafe", city: "Leeds", phone: "0113 496 0182", email: "hi@ember.co.uk", theme_color: "#9a4b1f" };
const goodAI = () => ({
  mode: "light",
  hero: { headline: "Coffee and breakfast in Leeds", sub: "A cafe on Mill Lane. Come in for coffee or something to eat." },
  services: [{ title: "Coffee", text: "Espresso and filter." }, { title: "Breakfast", text: "Served in the morning." }, { title: "Lunch", text: "Sandwiches and soup." }],
  about: { heading: "A cafe on Mill Lane", paragraphs: ["Ember & Oat is a cafe in Leeds."] },
  contact: { heading: "Get in touch", note: "Call or email." },
  meta: { title: "Ember & Oat | Cafe in Leeds", description: "A cafe in Leeds." },
});

test("templateFor: electricians get electrician, everything else generic", () => {
  assert.strictEqual(Site.templateFor("electrician"), "electrician");
  assert.strictEqual(Site.templateFor("Electrical contractor"), "electrician");
  assert.strictEqual(Site.templateFor("cafe"), "generic");
  assert.strictEqual(Site.templateFor(""), "generic");
});

test("a cafe never gets electrical copy, a title, or electrician images", async () => {
  const content = await Copy.writeCopy(cafe, { askJSON: async () => goodAI() });
  const made = Site.createSite({ ...cafe, content, template: "auto" }, tmp());
  assert.strictEqual(made.template, "generic");
  const html = fs.readFileSync(path.join(made.siteDir, "index.html"), "utf8");
  assert.ok(!/electric/i.test(html), "no electrical wording");
  assert.ok(html.includes("Ember &amp; Oat"), "name is escaped and present");
  assert.ok(html.includes('href="tel:01134960182"'));
  assert.ok(!fs.existsSync(path.join(made.siteDir, "images")), "no electrician stock photos copied");
  assert.ok(/noindex/.test(html) && /Disallow: \//.test(fs.readFileSync(path.join(made.siteDir, "robots.txt"), "utf8")));
});

test("electrician industry still uses the prepared electrician template", () => {
  const made = Site.createSite({ name: "Spark Pros", industry: "electrician", phone: "512 555 0111", template: "auto" }, tmp());
  assert.strictEqual(made.template, "electrician");
  assert.ok(fs.existsSync(path.join(made.siteDir, "business.js")));
});

test("model down or junk output falls back to plain, never blank", async () => {
  for (const ask of [async () => { throw new Error("down"); }, async () => ({}), async () => "nope", async () => ({ hero: 5, services: "x" })]) {
    const c = await Copy.writeCopy(cafe, { askJSON: ask });
    assert.strictEqual(c.source, "fallback");
    assert.ok(c.hero.headline && c.services.length >= 1 && c.about.paragraphs.length >= 1);
  }
});

test("AI-sounding words and em dashes are removed from model output", async () => {
  const ai = goodAI();
  ai.hero.headline = "Elevate your mornings in Leeds";            // banned word -> that field falls back
  ai.hero.sub = "Fresh coffee — made well. Come in!";            // dash removed
  const c = await Copy.writeCopy(cafe, { askJSON: async () => ai });
  assert.ok(!/elevate/i.test(c.hero.headline));
  assert.ok(!/[—–]/.test(JSON.stringify(c)));
  assert.strictEqual(c.hero.sub, "Fresh coffee, made well. Come in!");
});

test("model that ignores the brief is rejected whole", async () => {
  const ai = goodAI();
  ai.hero = { headline: "Unlock seamless journeys", sub: "A passionate, world-class team" };
  ai.about = { heading: "Welcome to our vibrant world", paragraphs: ["We are innovative."] };
  ai.contact = { heading: "Look no further", note: "Your trusted partner" };
  const c = await Copy.writeCopy(cafe, { askJSON: async () => ai });
  assert.strictEqual(c.source, "fallback");
});

test("copy is stored on the job: rebuild with stored content gives identical text, no model call", async () => {
  const content = await Copy.writeCopy(cafe, { askJSON: async () => goodAI() });
  const a = Site.createSite({ ...cafe, content, template: "generic" }, tmp());
  const b = Site.createSite({ ...cafe, content: a.business.content, template: "generic" }, tmp());
  assert.strictEqual(fs.readFileSync(path.join(a.siteDir, "index.html"), "utf8"), fs.readFileSync(path.join(b.siteDir, "index.html"), "utf8"));
});

test("hostile content cannot inject markup or script", async () => {
  const ai = goodAI();
  ai.hero.headline = '<script>alert(1)</script>Coffee "shop" in Leeds';
  ai.services[0].title = "<img src=x onerror=alert(1)>Coffee";
  const content = await Copy.writeCopy({ ...cafe, name: "A<b>&\"'" }, { askJSON: async () => ai });
  const made = Site.createSite({ ...cafe, name: "Bad <i>Name</i>", content, template: "generic" }, tmp());
  const html = fs.readFileSync(path.join(made.siteDir, "index.html"), "utf8");
  assert.ok(!/<script>alert|<img src=x|<i>Name/.test(html));
});

test("accent colour is made readable on both themes (very light and very dark brand colours)", () => {
  assert.ok(Gen.contrast(Gen.accentForText("#f2d16b", Gen.THEMES.light.bg, false), Gen.THEMES.light.bg) >= 4.5);
  assert.ok(Gen.contrast(Gen.accentForText("#0a1a40", Gen.THEMES.dark.bg, true), Gen.THEMES.dark.bg) >= 4.5);
  assert.strictEqual(Gen.textOn("#f2d16b"), "#111111");
  assert.strictEqual(Gen.textOn("#1d3a8a"), "#ffffff");
});

const jpeg = (n) => { const b = Buffer.alloc(40 * 1024, n); b[0] = 0xff; b[1] = 0xd8; return b; };
const fakeFetch = (log) => async (url, opts) => {
  log.push(url);
  if (url.startsWith("https://api.pexels.com/")) return { ok: true, json: async () => ({ photos: [1, 2, 3].map((i) => ({ src: { large: `https://images.pexels.com/p${i}.jpg` } })) }) };
  const n = Number((url.match(/(\d)\.jpg/) || [0, 9])[1]);
  return { ok: true, headers: { get: () => "0" }, arrayBuffer: async () => jpeg(n) };
};

test("photos: own first, stock tops up, page is re-rendered with them, stock URLs are returned for the job", async () => {
  process.env.PEXELS_API_KEY = "k";
  const content = await Copy.writeCopy(cafe, { askJSON: async () => goodAI() });
  const business = { ...cafe, content, images: ["https://ember.co.uk/a7.jpg"] };
  const made = Site.createSite({ ...business, template: "generic" }, tmp());
  const log = [];
  const r = await Assets.personalize(made.siteDir, business, { fetchImpl: fakeFetch(log) });
  assert.strictEqual(r.own, 1); assert.strictEqual(r.stock, 2); assert.strictEqual(r.stockUrls.length, 2);
  const html = fs.readFileSync(path.join(made.siteDir, "index.html"), "utf8");
  assert.ok(/images\/photo-1\.jpg/.test(html) && /Stock photos from Pexels/.test(html));
  assert.ok(fs.existsSync(path.join(made.siteDir, "images", "photo-3.jpg")));
  // rebuild (edit/delivery on another machine without the key): saved URLs are reused, Pexels search not called
  delete process.env.PEXELS_API_KEY;
  const again = Site.createSite({ ...business, template: "generic" }, tmp());
  const log2 = [];
  const r2 = await Assets.personalize(again.siteDir, { ...business, stock: r.stockUrls }, { fetchImpl: fakeFetch(log2) });
  assert.strictEqual(r2.stock, 2);
  assert.ok(!log2.some((u) => u.includes("api.pexels.com")));
});

test("no key and no own photos: still a good page with no images", async () => {
  delete process.env.PEXELS_API_KEY;
  const content = await Copy.writeCopy(cafe, { askJSON: async () => goodAI() });
  const made = Site.createSite({ ...cafe, content, template: "generic" }, tmp());
  const r = await Assets.personalize(made.siteDir, { ...cafe, content, images: [] }, { fetchImpl: fakeFetch([]) });
  assert.deepStrictEqual([r.own, r.stock], [0, 0]);
  assert.ok(!/<img /.test(fs.readFileSync(path.join(made.siteDir, "index.html"), "utf8")));
});

test("only pexels hosts are accepted for saved stock urls", async () => {
  const content = await Copy.writeCopy(cafe, { askJSON: async () => goodAI() });
  const made = Site.createSite({ ...cafe, content, template: "generic" }, tmp());
  const log = [];
  await Assets.personalize(made.siteDir, { ...cafe, content, stock: ["http://169.254.169.254/x.jpg", "https://evil.example/x.jpg"] }, { fetchImpl: fakeFetch(log) });
  assert.ok(!log.some((u) => /169\.254|evil\.example/.test(u)));
});

test("edit brain offers generic-site sentences that exist on the page", async () => {
  const content = await Copy.writeCopy(cafe, { askJSON: async () => goodAI() });
  const phrases = Brain.templatePhrases ? Brain.templatePhrases("generic", { content }) : null;
  if (phrases === null) return;   // not exported in this build
  assert.ok(phrases.length > 0);
  const made = Site.createSite({ ...cafe, content, template: "generic" }, tmp());
  const html = fs.readFileSync(path.join(made.siteDir, "index.html"), "utf8");
  for (const p of phrases) assert.ok(html.includes(p), `missing on page: ${p}`);
});

test("pageFacts pulls description and headings, not nav or scripts", () => {
  const f = Copy.pageFacts('<meta name="description" content="Family bakery making bread daily."><nav><h2>Menu</h2></nav><h1>Fresh bread</h1><script><h2>x</h2></script><h2>Cakes to order</h2>');
  assert.ok(/Family bakery/.test(f) && /Fresh bread/.test(f) && /Cakes to order/.test(f) && !/Menu/.test(f));
});

runAll();
