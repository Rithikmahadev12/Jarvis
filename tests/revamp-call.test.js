"use strict";
const assert = require("assert");
const C = require("../revamp-call");

let passed = 0, failed = 0;
async function test(name, fn) { try { await fn(); passed++; console.log("  ok  ", name); } catch (e) { failed++; console.log("  FAIL", name, "\n      ", e.message); } }

const job = (extra = {}) => ({ id: "a3f9", previewUrl: "https://bright.vercel.app", business: { name: "Bright Electric", phone: "512-555-9999" }, ...extra });
function deps(over = {}) {
  const calls = { placed: [], notified: [], puts: [], watchers: [] };
  const d = {
    calls,
    Store: { getJob: async (id) => (id === "a3f9" ? (d._job || (d._job = job())) : null), putJob: async (j) => { calls.puts.push(JSON.parse(JSON.stringify(j))); } },
    Bland: { isConfigured: () => true,
      placeOutboundCall: async (o) => { calls.placed.push(o); return { id: "call-1", status: "queued" }; },
      waitForCallCompletion: async () => ({ status: "completed", transcript: "Owner: hi\nThem: what does it cost?" }) },
    isOptedOut: () => false,
    watch: (fn) => calls.watchers.push(fn),
    notifyOwner: async (t) => calls.notified.push(t),
    now: () => Date.parse("2026-12-12T15:00:00Z"),
    ...over,
  };
  return d;
}

(async () => {
  await test("parse: only 'call <4hex>' is a command", () => {
    assert.deepStrictEqual(C.parseCallCommand("call a3f9 +1 512 555 0100"), { code: "a3f9", numberText: "+1 512 555 0100" });
    assert.strictEqual(C.parseCallCommand("call mom"), null);
    assert.strictEqual(C.parseCallCommand("please call a3f9"), null);
    assert.strictEqual(C.parseCallCommand("recall a3f9"), null);
  });
  await test("numbers: US forms normalize, junk is rejected", () => {
    for (const s of ["+15125550100", "512-555-0100", "(512) 555 0100", "1 512 555 0100", "+1 (512) 555-0100"]) assert.strictEqual(C.normalizeNumber(s), "+15125550100", s);
    assert.strictEqual(C.normalizeNumber("+442071838750"), "+442071838750");
    for (const s of ["", "555-0100", "123", "+1 012 555 0100", "0125550100", "abc", "+123"]) assert.strictEqual(C.normalizeNumber(s), null, s);
  });
  await test("not a call command / unknown code -> null (normal chat untouched)", async () => {
    assert.strictEqual(await C.processOwnerCall("hello there", deps()), null);
    assert.strictEqual(await C.processOwnerCall("call face +15125550100", deps()), null);
  });
  await test("no number typed -> asks for it, NEVER uses the scraped business phone", async () => {
    const d = deps(); const r = await C.processOwnerCall("call a3f9", d);
    assert.match(r, /What number should I call/); assert.strictEqual(d.calls.placed.length, 0);
  });
  await test("bad number -> asks again, no call", async () => {
    const d = deps(); const r = await C.processOwnerCall("call a3f9 12345", d);
    assert.match(r, /couldn't read/); assert.strictEqual(d.calls.placed.length, 0);
  });
  await test("Bland not configured -> clear message, no call", async () => {
    const d = deps({ Bland: { isConfigured: () => false } });
    assert.match(await C.processOwnerCall("call a3f9 +15125550100", d), /BLAND_API_KEY/);
  });
  await test("opted-out business -> refused", async () => {
    const d = deps({ isOptedOut: () => true });
    assert.match(await C.processOwnerCall("call a3f9 +15125550100", d), /do-not-contact/); assert.strictEqual(d.calls.placed.length, 0);
  });
  await test("happy path: calls the TYPED number, AI disclosure up front, prices in prompt, call recorded", async () => {
    const d = deps(); const r = await C.processOwnerCall("call a3f9 (512) 555-0100", d);
    assert.match(r, /Calling Bright Electric at \+15125550100/);
    const o = d.calls.placed[0];
    assert.strictEqual(o.toNumber, "+15125550100"); assert.notStrictEqual(o.toNumber, "+15125559999");
    assert.match(o.initialGreeting, /AI assistant/); assert.match(o.systemPrompt, /never claim to be human/);
    assert.match(o.systemPrompt, /\$25/); assert.match(o.systemPrompt, /\$20/); assert.match(o.systemPrompt, /bright\.vercel\.app/);
    assert.match(o.systemPrompt, /Never take card or payment details/);
    assert.strictEqual(d.calls.puts[0].callbacks[0].callId, "call-1");
  });
  await test("watcher WhatsApps the owner the transcript when the call ends", async () => {
    const d = deps(); await C.processOwnerCall("call a3f9 +15125550100", d);
    await d.calls.watchers[0]();
    assert.match(d.calls.notified[0], /Call with Bright Electric finished/); assert.match(d.calls.notified[0], /what does it cost/);
  });
  await test("watcher reports a failed call", async () => {
    const d = deps(); d.Bland.waitForCallCompletion = async () => ({ status: "failed", errorMessage: "no answer" });
    await C.processOwnerCall("call a3f9 +15125550100", d); await d.calls.watchers[0]();
    assert.match(d.calls.notified[0], /failed: no answer/);
  });
  await test("second command within 5 min is blocked (no double dial)", async () => {
    const d = deps(); await C.processOwnerCall("call a3f9 +15125550100", d);
    const r = await C.processOwnerCall("call a3f9 +15125550100", d);
    assert.match(r, /already called/); assert.strictEqual(d.calls.placed.length, 1);
    d.now = () => Date.parse("2026-12-12T15:06:00Z");
    await C.processOwnerCall("call a3f9 +15125550100", d); assert.strictEqual(d.calls.placed.length, 2);
  });
  await test("Bland error is reported, nothing recorded", async () => {
    const d = deps(); d.Bland.placeOutboundCall = async () => { throw new Error("402 out of credits"); };
    const r = await C.processOwnerCall("call a3f9 +15125550100", d);
    assert.match(r, /Couldn't place the call.*402/); assert.strictEqual(d.calls.puts.length, 0);
  });
  console.log(`\n${passed} passed, ${failed} failed`);
  process.exit(failed ? 1 : 0);
})();
