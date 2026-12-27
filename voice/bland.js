"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — BLAND ADAPTER
//
// Wraps the parts of Bland the dialer needs and nothing else.
//
// Two rules this file exists to enforce:
//   1. BALANCE IS CHECKED BEFORE THE PHONE IS PICKED UP. preflight() runs
//      before a batch and before every single dial, so a batch cannot die
//      halfway with half the leads dialled and half parked.
//   2. A 402 STOPS EVERYTHING AND ALERTS ONCE. Not once per lead.
//      The batch stops, the queue parks, and the owner gets one message
//      offering the three ways out: recharge, new key, or carry on by email.
//
// The key is hot-swappable: setKey() writes the override to disk and the
// next dial picks it up with no restart and no redeploy.
//
// Existing bland-call.js still owns the conversation prompt; this file owns
// the money and the queue.
// ═══════════════════════════════════════════════════════════════

const fs   = require("fs");
const path = require("path");

const DATA_DIR = path.join(__dirname, "..", "data");
const KEY_FILE = path.join(DATA_DIR, "bland-key.json");
const STATE    = path.join(DATA_DIR, "bland-state.json");
const API_BASE = "https://api.bland.ai";

// Credits are undoc umented units, not dollars. Deliberately high: one real batch
// calibrates it. Below this the dialer refuses to dial at all.
const DEFAULT_FLOOR = Number(process.env.BLAND_BALANCE_FLOOR || 50);

function readJson(file, fallback) {
  try { return JSON.parse(fs.readFileSync(file, "utf8")); } catch { return fallback; }
}
function writeJson(file, value) {
  fs.mkdirSync(DATA_DIR, { recursive: true });
  try { fs.writeFileSync(file, JSON.stringify(value, null, 2)); } catch { /* non-fatal */ }
}

/** env key, unless an override has been pasted in WhatsApp. */
function key() {
  const override = String(readJson(KEY_FILE, {}).key || "").trim();
  if (override) return override;
  return String(process.env.BLAND_API_KEY || "").trim();
}
function setKey(newKey, source = "owner") {
  const k = String(newKey || "").trim();
  if (!k) return { ok: false, error: "empty key" };
  writeJson(KEY_FILE, { key: k, at: new Date().toISOString(), source });
  return { ok: true };
}
function clearKey() { try { fs.unlinkSync(KEY_FILE); } catch { /* gone */ } return true; }

function headers() {
  return { Authorization: key(), "Content-Type": "application/json" };
}

// ── BALANCE ─────────────────────────────────────────────────────
/** GET /v1/me → { ok, balance } or { ok:false, error } */
async function balance(deps = {}) {
  const f = deps.fetch || fetch;
  if (!key()) return { ok: false, error: "no key" };
  try {
    const res = await f(`${API_BASE}/v1/me`, { method: "GET", headers: headers() });
    if (res.status === 401) return { ok: false, error: "key rejected", status: 401 };
    if (!res.ok) return { ok: false, error: `HTTP ${res.status}`, status: res.status };
    const data = await res.json();
    const b = data && (data.billing || {});
    const n = Number(b.current_balance != null ? b.current_balance : data.current_balance);
    return Number.isFinite(n) ? { ok: true, balance: n } : { ok: false, error: "balance not in response" };
  } catch (e) { return { ok: false, error: e.message }; }
}

/**
 * preflight() → { ok, balance, floor, reason }
 * ok:false means DO NOT DIAL. Reason is short so it fits a log line.
 */
async function preflight(deps = {}) {
  const floor = Number(deps.floor != null ? deps.floor : readJson(STATE, {}).floor || DEFAULT_FLOOR);
  const b = await balance(deps);
  if (!b.ok) return { ok: false, balance: null, floor, reason: b.error };
  if (b.balance < floor) return { ok: false, balance: b.balance, floor, reason: `balance ${b.balance} under floor ${floor}` };
  return { ok: true, balance: b.balance, floor, reason: "" };
}

// ── BATCH STATE ──────────────────────────────────────────────────
function state() { return { paused: false, pausedReason: "", pausedAt: "", alerted: false, floor: DEFAULT_FLOOR, ...readJson(STATE, {}) }; }
function saveState(patch) { writeJson(STATE, { ...state(), ...patch }); return state(); }

/** Park the queue. Called on 402, on key rejection and on a preflight refusal. */
function park(reason) { return saveState({ paused: true, pausedAt: new Date().toISOString(), pausedReason: String(reason || "paused") }); }
function resume() { return saveState({ paused: false, pausedAt: "", pausedReason: "", alerted: false }); }
function isPaused() { return state().paused; }

/**
 * The single alert. alertOnce() returns false when one has already gone out for
 * this pause, so a batch of forty leads sends exactly one message.
 */
function alertOnce(notify, reason) {
  const s = state();
  if (s.alerted) return Promise.resolve({ sent: false, reason: "already alerted" });
  saveState({ alerted: true });
  const text = [
    `Bland is out of credit, so I have stopped dialling.`, "",
    `(${reason})`, "",
    "Three ways on:",
    "1. Recharge the Bland account and reply \"bland resume\" - billing: https://app.bland.ai/billing",
    "2. Make a new account, copy its API key, and paste it here - I will use it on the next dial with no redeploy.",
    "3. Reply \"call all email\" and I will keep this batch going by email instead.",
    "",
    "Nothing dials until you pick one.",
  ].join("\n");
  return Promise.resolve(notify(text)).then(() => ({ sent: true })).catch((e) => ({ sent: false, reason: e.message }));
}

// ── DIAL ─────────────────────────────────────────────────────────
async function placeCall({ phone, prompt, webhookUrl, leadId, maxDuration = 90, deps = {} } = {}) {
  const f = deps.fetch || fetch;
  if (!phone) return { ok: false, error: "no number" };
  const res = await f(`${API_BASE}/v1/calls`, {
    method: "POST",
    headers: headers(),
    body: JSON.stringify({
      phone_number: String(phone).replace(/[^+0-9]/g, ""),
      task: prompt,
      voice: process.env.BLAND_VOICE || "maya",
      first_sentence: process.env.BLAND_FIRST_SENTENCE || undefined,
      max_duration: Math.min(Number(maxDuration) || 90, 300),
      wait_for_greeting: true,
      record: true,
      answered_by_enabled: true,
      webhook: webhookUrl || undefined,
      metadata: { leadId: leadId || "" },
      from: process.env.BLAND_FROM_NUMBER || undefined,
    }),
  });
  const body = await res.text().catch(() => "");
  if (res.status === 402) {
    // Key is dry: try to mint a new one before the owner is told anything.
    // Hot key means the caller's NEXT dial already uses it.
    try {
      const ks = require('../keysupply');
      const r = await ks.handleExhaustion('bland', { status: 402, body });
      if (r && r.ok) return { ok: false, credit: false, refilled: true, status: 200, error: 'refilled key' };
    } catch { /* fall through to the normal 402 path */ }
  }
  if (res.status === 402) return { ok: false, credit: true, status: 402, error: body.slice(0, 200) };
  if (res.status === 401) return { ok: false, auth: true, status: 401, error: body.slice(0, 200) };
  if (!res.ok) return { ok: false, status: res.status, error: body.slice(0, 200) };
  let data = {};
  try { data = JSON.parse(body); } catch { /* ignore */ }
  return { ok: true, callId: data.call_id || data.id || "" };
}

/**
 * dial({ phone, prompt, ... , notify }) — preflight, then call, then handle failure.
 * Returns { ok, callId } or { ok:false, parked, reason }.
 */
async function dial(opts = {}) {
  if (isPaused()) return { ok: false, parked: true, reason: `paused: ${state().pausedReason}` };
  const pre = await preflight(opts.deps);
  if (!pre.ok) {
    park(pre.reason);
    if (opts.notify) await alertOnce(opts.notify, pre.reason);
    return { ok: false, parked: true, reason: pre.reason };
  }
  const r = await placeCall(opts);
  if (r.ok) return r;
  const reason = r.credit ? "credit exhausted (402)" : r.auth ? "key rejected (401)" : r.error;
  park(reason);
  if (opts.notify) await alertOnce(opts.notify, reason);
  return { ok: false, parked: true, reason };
}

module.exports = {
  balance, preflight, dial, placeCall, key, setKey, clearKey,
  park, resume, isPaused, state, alertOnce, DEFAULT_FLOOR,
};
