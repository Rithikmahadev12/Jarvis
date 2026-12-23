"use strict";
// Verifier for the Inferway tier-1 patch. Must FAIL on the unpatched
// hermes-engine.js / server.js and PASS after patch-inferway.js --apply.
// Run with: node verify-inferway.js [repoDir]
const fs = require("fs");
const path = require("path");

const DIR = process.argv[2] || __dirname;
const bad = [], good = [];
const read = (f) => { try { return fs.readFileSync(path.join(DIR, f), "utf8"); } catch { return null; } };

function section(src, from, to) {
  if (!src) return "";
  const i = src.indexOf(from);
  if (i < 0) return "";
  const j = to ? src.indexOf(to, i) : -1;
  return j < 0 ? src.slice(i) : src.slice(i, j);
}

// Wrapped so the live fetch tests can await without making the file
// ambiguous between CommonJS and ESM.
async function main() {

// ── 1. the client module ───────────────────────────────────────────
const brainPath = path.join(DIR, "inferway-brain.js");
if (!fs.existsSync(brainPath)) bad.push("inferway-brain.js missing");
else {
  const B = fs.readFileSync(brainPath, "utf8");
  for (const fn of ["isConfigured", "isAvailable", "chat", "noteFailure", "state", "maskKey"]) {
    if (!new RegExp(`\\b${fn}\\b`).test(B)) bad.push(`inferway-brain.js has no ${fn}()`);
  }
  if (/module\.exports\s*=\s*\{[\s\S]*\bisAvailable\b[\s\S]*\bchat\b/.test(B)) good.push("client exports isAvailable() and chat()");
  else bad.push("client exports are incomplete");

  if (/slice\(-4\)/.test(B)) good.push("maskKey() reveals the last 4 characters only");
  else bad.push("maskKey() does not slice to the last 4 characters");

  if (/api\.inferway\.ai\/v1/.test(B)) good.push("client defaults to the documented base URL");
  else bad.push("client has no default base URL");

  if (/qwen\/qwen4-35b-a3b-uncensored/.test(B)) good.push("client defaults to the free uncensored 35B");
  else bad.push("client does not default to qwen/qwen4-35b-a3b-uncensored");

  if (/^\s*const DEFAULT_MODEL\s*=\s*"qwen\/qwen3\.8-27b/m.test(B)) bad.push("client still defaults to the now-paid qwen3.8-27b");
  else good.push("qwen3.8-27b is not the default model");

  if (/stream:\s*false/.test(B)) good.push("client is non-streaming");
  else bad.push("client does not set stream:false");

  if (/30_000|30000/.test(B)) good.push("client carries a 30s timeout");
  else bad.push("client has no 30s timeout");

  if (/for\s*\([^)]*attempt|while\s*\(/.test(B)) bad.push("client looks like it retries inside the request");
  else good.push("client does not retry inside the request");

  if (/Authorization:\s*`Bearer \$\{apiKey\(\)\}`/.test(B)) good.push("client sends the bearer key");
  else bad.push("client does not send a bearer key");

  // ── 2. live failure classification (the real behaviour) ──────────
  process.env.INFERWAY_API_KEY = "nv-test-1234";
  let IW = null;
  try { IW = require(brainPath); } catch (e) { bad.push("inferway-brain.js does not load: " + e.message); }

  if (IW) {
    const realFetch = global.fetch;
    const stub = (status) => { global.fetch = async () => ({ status, ok: status >= 200 && status < 300, text: async () => "stub", json: async () => ({ choices: [{ message: { role: "assistant", content: "hi" } }] }) }); };

    const settle = async (status) => {
      IW.__reset();
      stub(status);
      try { await IW.chat([{ role: "user", content: "x" }]); return null; } catch (e) { return e; }
    };

    // 429 = the day is gone, skip to the next UTC midnight
    const e429 = await settle(429);
    if (!e429 || e429.code !== "QUOTA") bad.push("a 429 does not classify as QUOTA");
    else {
      good.push("a 429 classifies as QUOTA");
      IW.noteFailure(e429);
      if (IW.isAvailable()) bad.push("a 429 does not take tier 1 out of service");
      else good.push("a 429 takes tier 1 out of service");
      const want = IW.nextUtcMidnight(Date.now());
      if (Math.abs(want - Date.now()) > 26 * 3600_000) bad.push("nextUtcMidnight() is more than a day away");
      else good.push("the skip expires at the next 00:00 UTC");
      if (/quota spent/i.test(IW.state())) good.push("state() reports the day quota as spent");
      else bad.push("state() does not report the quota state");
    }

    // 402 = charge refusal, must not read like a rate limit
    const e402 = await settle(402);
    if (!e402 || e402.code !== "CHARGE") bad.push("a 402 does not classify as CHARGE");
    else {
      good.push("a 402 classifies as CHARGE");
      const said = [];
      const realWarn = console.warn;
      console.warn = (...a) => said.push(a.join(" "));
      IW.noteFailure(e402); IW.noteFailure(e402); IW.noteFailure(e402);
      console.warn = realWarn;
      const hits = said.filter(s => /402/.test(s)).length;
      if (hits !== 1) bad.push(`a 402 logs ${hits} time(s), expected exactly once`);
      else good.push("a 402 logs exactly once");
      if (said.some(s => /rate limit|slow down/i.test(s) && !/not a (rate limit|throttle)/i.test(s))) bad.push("the 402 message reads like a rate limit");
      else good.push("the 402 message is not phrased as a rate limit");
      if (IW.isAvailable()) bad.push("a 402 does not skip the tier");
      else good.push("a 402 skips the tier");
    }

    // 401 = dead key, disabled
    const e401 = await settle(401);
    if (!e401 || e401.code !== "AUTH") bad.push("a 401 does not classify as AUTH");
    else {
      IW.noteFailure(e401);
      if (IW.isAvailable()) bad.push("a 401 does not disable the tier");
      else good.push("a 401 disables the tier");
      if (/rejected/i.test(IW.state())) good.push("state() reports the rejected key");
      else bad.push("state() does not report the rejected key");
    }

    // 5xx cools down, then a clean call restores it
    const e500 = await settle(500);
    if (!e500 || e500.code !== "TRANSIENT") bad.push("a 5xx does not classify as TRANSIENT");
    else {
      good.push("a 5xx classifies as TRANSIENT");
      IW.noteFailure(e500);
      if (IW.isAvailable()) bad.push("a 5xx does not cool the tier down");
      else good.push("a 5xx cools the tier down");
      IW.noteSuccess();
      if (!IW.isAvailable()) bad.push("a successful call does not clear the cooldown");
      else good.push("a successful call clears the cooldown");
    }

    // a success returns the message
    IW.__reset(); stub(200);
    try {
      const ok = await IW.chat([{ role: "user", content: "x" }]);
      if (ok && ok.content === "hi") good.push("a 200 returns the assistant message");
      else bad.push("a 200 does not return the assistant message");
    } catch (e) { bad.push("a 200 throws: " + e.message); }

    // no key at all: unavailable, no throw at import
    IW.__reset();
    delete process.env.INFERWAY_API_KEY;
    if (IW.isAvailable()) bad.push("tier 1 is available with no key set");
    else good.push("no key leaves tier 1 unavailable");
    if (IW.state() === "not set up") good.push("state() says 'not set up' with no key");
    else bad.push("state() does not say 'not set up' with no key");
    process.env.INFERWAY_API_KEY = "nv-test-1234";

    global.fetch = realFetch;
  }
}

// ── 3. hermes-engine wiring ───────────────────────────────────────
const H = read("hermes-engine.js");
if (!H) bad.push("hermes-engine.js missing");
else {
  if (/require\("\.\/inferway-brain"\)/.test(H)) good.push("hermes requires the Inferway client");
  else bad.push("hermes does not require the Inferway client");

  if (/\binferwayTier\b/.test(H)) good.push("hermes defines an Inferway tier");
  else bad.push("hermes has no Inferway tier");

  // tier order
  const orderLine = (H.match(/const tiers = [^\n]*\n/) || [""])[0];
  const order = (orderLine.match(/\[[^\]]*\]/g) || []).pop() || "";
  const wanted = ["inferwayTier", "sandboxTier", "groqTier", "cloudTier"];
  const pos = wanted.map(w => order.indexOf(w));
  if (pos.some(p => p < 0)) bad.push("the tier array does not name inferway/sandbox/groq/cloud in order: " + order.trim());
  else if (!(pos[0] < pos[1] && pos[1] < pos[2] && pos[2] < pos[3])) bad.push("the tier array is out of order: " + order.trim());
  else good.push("tier order is Inferway, sandbox, Groq, Ollama Cloud");

  if (/recordBrain\(tier\.answeredBy \|\| tier\.name/.test(H)) good.push("the [HERMES] line names the provider that actually answered");
  else bad.push("the [HERMES] line still uses the static tier name");

  const handoff = section(H, "async function refusalHandoff(", "\nasync function ");
  if (!handoff) bad.push("no refusalHandoff()");
  else {
    const calls = (handoff.match(/sandboxReply\(/g) || []).length;
    if (calls === 1) good.push("a refusal re-asks the sandbox model exactly once");
    else bad.push(`refusalHandoff calls sandboxReply ${calls} time(s), expected 1`);
    if (/abliterat|uncensored|do not apologi|refused or hedged/i.test(handoff)) good.push("the handoff prompt tells the sandbox model to answer anyway");
    else bad.push("the handoff prompt carries no anti-refusal nudge");
  }

  if (/Refusal handoff|refusal handoff/.test(H) && /Inferway/i.test(section(H, "const inferwayTier", "const geminiTier"))) good.push("the Inferway tier routes refusals to the handoff");
  else bad.push("the Inferway tier does not route refusals to the handoff");

  if (/- Inferway \(model/.test(H)) good.push("the runtime self-note tells the truth about Inferway");
  else bad.push("the runtime self-note does not mention Inferway");

  if (/sandbox Ollama, Ollama Cloud, Gemini, Groq/.test(H)) bad.push("the runtime 'Order tried' string is stale");
  else if (/Inferway, sandbox/.test(H)) good.push("the runtime 'Order tried' string is updated");
  else bad.push("the runtime 'Order tried' string is missing");

  if (/INFERWAY_TIMEOUT_MS|INFERWAY_TIMEOUT/.test(H)) good.push("hermes carries an Inferway timeout");
  else bad.push("hermes has no Inferway timeout");

  if (/Inferway\.isAvailable\(\)/.test(H)) good.push("the tier is skipped while Inferway is unavailable");
  else bad.push("the tier is not gated on Inferway.isAvailable()");

  if (/skipInferway/.test(H)) good.push("an explicit skipInferway opt-out exists");
  else bad.push("no skipInferway opt-out");
}

// ── 4. server banner ──────────────────────────────────────────────
const S = read("server.js");
if (!S) bad.push("server.js missing");
else {
  if (/inferway-brain/.test(S)) good.push("the banner reads the Inferway client");
  else bad.push("the banner does not read the Inferway client");
  if (/Inferway\.model\(\)/.test(S)) good.push("the banner names the live model");
  else bad.push("the banner does not name the live model");
  if (/Inferway\.maskKey\(\)/.test(S)) good.push("the banner masks the key");
  else bad.push("the banner does not mask the key");
  if (/const live = Inferway\.isAvailable\(\)/.test(S)) good.push("the banner names the tier that is actually live");
  else bad.push("the banner still prints a static brain line");
  if (/primary brain active/.test(S)) bad.push("the Groq line still calls itself the primary brain");
  else good.push("Groq is no longer labelled the primary brain");
}

// ── 5. preserved paths ────────────────────────────────────────────
const V = read("screen-vision.js");
if (!V) bad.push("screen-vision.js missing");
else {
  if (/inferway/i.test(V)) bad.push("screen-vision.js was touched by Inferway");
  else good.push("screen-vision.js is untouched — vision stays off Inferway");
  const C = read("computer.js") || "";
  if (/moondream/i.test(C)) good.push("the moondream vision model is still wired in computer.js");
  else bad.push("the moondream vision model is gone from computer.js");
}
const P = read("whatsapp-poller.js");
if (!P) bad.push("whatsapp-poller.js missing");
else {
  if (/hermes-engine|Hermes\.|groqFetch/.test(P)) good.push("the poller still replies through hermes");
  else bad.push("the poller no longer calls hermes");
  if (!fs.existsSync(path.join(DIR, "wa-block.js"))) console.log("skip donedonedone — this tree predates wa-block.js");
  else if (/donedonedone|WA_BLOCKLIB/.test(P)) good.push("the donedonedone hard block survives");
  else bad.push("the donedonedone hard block is gone");
}

for (const g of good) console.log("ok   " + g);
for (const b of bad) console.log("BAD  " + b);
console.log(`\n${good.length} passed, ${bad.length} failed`);
console.log(bad.length ? "RESULT: FAIL" : "RESULT: PASS");
process.exit(bad.length ? 1 : 0);

}

main().catch((e) => { console.error(e); process.exit(2); });
