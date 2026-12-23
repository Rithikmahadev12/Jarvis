"use strict";
// ═══════════════════════════════════════════════════════════════
// Inferway — tier 1 of the brain chain.
//
// OpenAI-compatible, one key, no per-request rate limit and no
// concurrency cap. Free quota is 1.5M token-equivalents per DAY, reset
// at 00:00 UTC, shared by every key on the account. That shape matters
// for how failures are handled here:
//
//   • 429 is NOT "slow down". There is no per-second cap to trip, so a
//     429 means the day's quota is gone. Sleeping a second and retrying
//     is pointless — the tier is dropped until midnight UTC and the
//     chain answers without it (same lesson the WhatsApp 409 storm
//     taught: let the chain do the waiting, not the request).
//   • 402 is a free-tier key refusing a request the account would be
//     charged for (key pinned to "Free tier only" in the console). Also
//     a skip, logged once, never a rate-limit message.
//   • 401 means the key is dead — disabled for the life of the process
//     and shouted about once, because everything else is guesswork.
//   • 5xx / network / timeout is a normal transient: short cool-down from
//     the caller, fall through.
//
// Nothing here retries. Nothing here sleeps.
//
// .env:
//   INFERWAY_API_KEY   required. Shown once on first console visit; set
//                      the key's Spend limit to "Free tier only" so a
//                      bug shows up as a 402 instead of a bill.
//   INFERWAY_BASE_URL  optional, defaults to https://api.inferway.ai/v1
//   INFERWAY_MODEL     optional, defaults to the free uncensored 35B.
//                      NOTE: qwen/qwen3.8-27b-uncensored went paid-only
//                      on 2026-12-22 — do not pin it if you want to stay
//                      inside the free allowance.
// ═══════════════════════════════════════════════════════════════

const DEFAULT_BASE_URL = "https://api.inferway.ai/v1";
const DEFAULT_MODEL    = "qwen/qwen4-35b-a3b-uncensored";
const DEFAULT_TIMEOUT  = 30_000;

function apiKey() { return String(process.env.INFERWAY_API_KEY || "").trim(); }
function baseUrl() { return String(process.env.INFERWAY_BASE_URL || DEFAULT_BASE_URL).replace(/\/+$/, ""); }
function model()   { return String(process.env.INFERWAY_MODEL || DEFAULT_MODEL); }

// Last four characters only — every log line that mentions the key uses this.
function maskKey() {
  const k = apiKey();
  return k ? k.slice(-4) : "";
}

// ── SKIP STATE ────────────────────────────────────────────────────
// Module-level so it survives across calls in the same process. Not
// persisted: a restart re-probes the tier, which is what you want after
// a deploy and harmless at any other time.
let quotaUntil    = 0;     // 429 — until the next UTC midnight
let cooldownUntil = 0;     // 5xx / network
let deadKey       = false; // 401
let chargeLogged  = false; // 402, so it prints once and not on every turn

// Test seam only — the real clock otherwise.
let _now = () => Date.now();
function __setNow(fn) { _now = fn || (() => Date.now()); }
function __reset() {
  quotaUntil = 0; cooldownUntil = 0; deadKey = false; chargeLogged = false;
  __setNow(null);
}

// Next 00:00 UTC strictly after `ms`.
function nextUtcMidnight(ms) {
  const d = new Date(ms);
  return Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate() + 1, 0, 0, 0, 0);
}

function isConfigured() { return !!apiKey(); }

function isAvailable() {
  if (!isConfigured() || deadKey) return false;
  const now = _now();
  return now >= quotaUntil && now >= cooldownUntil;
}

// Human-readable state for the boot banner and the runtime self-note.
function state() {
  if (!isConfigured()) return "not set up";
  if (deadKey) return "key rejected";
  const now = _now();
  if (now < quotaUntil) return "day quota spent, back at 00:00 UTC";
  if (now < cooldownUntil) return "resting after a failure";
  return "available";
}

// ── FAILURE / SUCCESS RECORDING ───────────────────────────────────
function fail(message, code) {
  const err = new Error(message);
  err.code = code;
  err.inferway = true;
  return err;
}

function noteFailure(e) {
  const code = (e && e.code) || "";
  const now = _now();
  if (code === "QUOTA") {
    quotaUntil = nextUtcMidnight(now);
    console.warn(`[INFERWAY] Day quota spent — tier 1 skipped until ${new Date(quotaUntil).toISOString()}.`);
    return;
  }
  if (code === "CHARGE") {
    // Free-only key refused something that would cost money. Skip for the
    // day: whatever tripped it will trip again on the next big request.
    quotaUntil = nextUtcMidnight(now);
    if (!chargeLogged) {
      chargeLogged = true;
      console.warn("[INFERWAY] 402 — key is pinned to the free tier and this request would be charged. Tier 1 skipped for the day. Not a rate limit.");
    }
    return;
  }
  if (code === "AUTH") {
    deadKey = true;
    console.error("[INFERWAY] 401 — key rejected. Tier 1 disabled until restart; check INFERWAY_API_KEY.");
    return;
  }
  cooldownUntil = now + 60_000;
}

function noteSuccess() { cooldownUntil = 0; }

// ── THE CALL ──────────────────────────────────────────────────────
// Plain OpenAI chat-completions shape. Non-streaming: WhatsApp replies
// are short and the callers all want the whole message anyway.
async function chat(messages, options = {}) {
  if (!isConfigured()) throw fail("Inferway has no INFERWAY_API_KEY", "AUTH");

  const body = {
    model: model(),
    messages,
    stream: false,
    max_tokens: options.maxTokens || 1024,
    temperature: typeof options.temperature === "number" ? options.temperature : 0.7,
  };
  if (options.tools && options.tools.length) {
    body.tools = options.tools;
    body.tool_choice = options.tool_choice || "auto";
  }

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), options.timeoutMs || DEFAULT_TIMEOUT);
  let res;
  try {
    res = await fetch(`${baseUrl()}/chat/completions`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${apiKey()}`,
      },
      body: JSON.stringify(body),
      signal: ctrl.signal,
    });
  } catch (e) {
    noteFailure(fail(`Inferway unreachable: ${e.message}`, "TRANSIENT"));
    throw fail(`Inferway unreachable: ${e.message}`, "TRANSIENT");
  } finally {
    clearTimeout(timer);
  }

  if (res.status === 429) throw fail("Inferway day quota spent (429)", "QUOTA");
  if (res.status === 402) throw fail("Inferway refused a charged request (402, key is free-only)", "CHARGE");
  if (res.status === 401 || res.status === 403) throw fail(`Inferway rejected the key (${res.status})`, "AUTH");

  if (!res.ok) {
    let detail = "";
    try { detail = String((await res.text()) || "").replace(/\s+/g, " ").slice(0, 160); } catch { /* ignore */ }
    throw fail(`Inferway HTTP ${res.status}${detail ? " — " + detail : ""}`, "TRANSIENT");
  }

  const data = await res.json().catch(() => null);
  const msg = data && data.choices && data.choices[0] && data.choices[0].message;
  if (!msg) throw fail("Inferway returned an empty completion", "TRANSIENT");
  return msg;
}

module.exports = {
  isConfigured,
  isAvailable,
  state,
  maskKey,
  model,
  baseUrl,
  chat,
  noteFailure,
  noteSuccess,
  nextUtcMidnight,
  __setNow,
  __reset,
};
