"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — Mute Registry
//
// "Hey Jarvis, don't text me about this anymore" used to make the chat
// brain say "okay" and change nothing, because every sender fires on its
// own timer and none of them asked the brain anything.
//
// A mute is state, not a feature: data/mutes.json holds a set of notice
// ids (inside data/, so persistence.js already syncs it across deploys),
// and every sender checks isMuted(id) before it sends.
//
// Notice ids are canonical and counted below, with the words a person
// actually says mapped onto them. An id we don't recognise is never
// guessed — the caller asks once.
// ═══════════════════════════════════════════════════════════════

const fs   = require("fs");
const path = require("path");

const DATA_DIR = path.join(__dirname, "data");
const FILE     = path.join(DATA_DIR, "mutes.json");

// id -> { label, aliases }. Senders pass the id; the parser matches aliases.
const NOTICES = {
  "reminders":       { label: "reminders",           aliases: ["reminder", "reminders", "alerts", "nudges"] },
  "timers":          { label: "timers",              aliases: ["timer", "timers", "countdown", "countdowns"] },
  "earn-weekly":     { label: "the weekly earn report", aliases: ["earn", "earnings", "earn report", "earn reports", "weekly report", "weekly reports", "weekly earn", "money report"] },
  "poller-errors":   { label: "WhatsApp connection errors", aliases: ["poller", "poller errors", "connection errors", "409", "duplicate request", "duplicates", "polling", "connect errors"] },
  "briefing":        { label: "briefings",           aliases: ["briefing", "briefings", "morning brief", "morning briefings", "night brief", "daily brief", "summary", "summaries"] },
  "bounty":          { label: "bounty alerts",       aliases: ["bounty", "bounties", "github bounty", "bounty alerts"] },
  "deploys":         { label: "deploy notices",      aliases: ["deploy", "deploys", "deploy notices", "deployment", "deployments", "self heal", "selfheal", "self-heal"] },
  "agentphone":      { label: "call summaries",      aliases: ["calls", "call", "phone", "call summaries", "missed calls", "inbound calls"] },
  "proactive":       { label: "proactive check-ins", aliases: ["proactive", "check ins", "check-ins", "checkins", "pokes", "nags"] },
  "feature-results": { label: "feature build results", aliases: ["feature", "features", "feature builds", "feature results", "vault"] },
};

const IDS = new Set(Object.keys(NOTICES));

// ── store ─────────────────────────────────────────────────────────
function _read() {
  try {
    const raw = JSON.parse(fs.readFileSync(FILE, "utf8"));
    const entries = raw && typeof raw.entries === "object" && raw.entries ? raw.entries : {};
    // drop expired entries on read so the file can't grow forever
    const now = Date.now();
    let changed = false;
    for (const [id, e] of Object.entries(entries)) {
      if (e && e.until && e.until <= now) { delete entries[id]; changed = true; }
    }
    if (changed) { try { fs.writeFileSync(FILE, JSON.stringify({ entries }, null, 2), "utf8"); } catch (_) {} }
    return { entries };
  } catch (_) {
    return { entries: {} };
  }
}

function _write(entries) {
  if (!fs.existsSync(DATA_DIR)) fs.mkdirSync(DATA_DIR, { recursive: true });
  fs.writeFileSync(FILE, JSON.stringify({ entries, updatedAt: new Date().toISOString() }, null, 2), "utf8");
}

// ── public ────────────────────────────────────────────────────────
/** True when notice `id` is currently muted (and not past its `until`). */
function isMuted(id) {
  if (!id) return false;
  const e = _read().entries[id];
  if (!e) return false;
  if (e.until && e.until <= Date.now()) return false;
  return true;
}

/** Mute a notice id. `until` is epoch ms, or null for "until I say stop". */
function mute(id, until = null) {
  if (!IDS.has(id)) throw new Error(`unknown notice id "${id}"`);
  const { entries } = _read();
  entries[id] = { label: NOTICES[id].label, at: Date.now(), until: until || null };
  _write(entries);
  return entries[id];
}

function unmute(id) {
  const { entries } = _read();
  if (!entries[id]) return false;
  delete entries[id];
  _write(entries);
  return true;
}

function unmuteAll() {
  _write({});
  return true;
}

function list() {
  const { entries } = _read();
  const now = Date.now();
  return Object.entries(entries)
    .filter(([, e]) => !e.until || e.until > now)
    .map(([id, e]) => ({ id, label: NOTICES[id]?.label || id, at: e.at || null, until: e.until || null }))
    .sort((a, b) => (a.label > b.label ? 1 : -1));
}

function labelOf(id) { return NOTICES[id]?.label || id; }

// ── phrase parsing ────────────────────────────────────────────────
// Everything returns null when the sentence isn't a mute command at all,
// so an ordinary message is never swallowed by the intercept.
const MUTE_VERBS = /\b(?:don'?t|do not|stop|quit|no more)\s+(?:text|texting|message|messaging|whatsapp(?:ping)?|ping|pinging|notify|notifying|bother|bothering|send me|sending me|tell me|telling me)\b/i;
const MUTE_IMP = /^\s*(?:hey\s+jarvis[,\s]*)?(?:please\s+)?(?:mute|silence|mute the|turn off|disable|kill)\b/i;
const UNMUTE_VERBS = /\b(?:start|resume|restart|resume|bring back|turn back on|re-?enable|un-?mute|unmute)\s+(?:text|texting|message|messaging|whatsapp|ping|pinging|notifying|sending me|telling me|the)\b/i;
const UNMUTE_IMP = /^\s*(?:hey\s+jarvis[,\s]*)?(?:please\s+)?(?:un-?mute|unsilence|resume|turn back on|re-?enable)\b/i;

function _cleanTarget(s) {
  let out = String(s || "");
  // "text me about X" leaves "me about X" behind the verb strip.
  for (let i = 0; i < 3; i++) {
    out = out.replace(/^\s*(?:me|us|about|with|on|for|the|all|any|my|your)\s+/i, "");
  }
  return out
    .replace(/\b(?:please|jarvis|for now|from now on|any ?more|again)\b/gi, "")
    .replace(/[.?!,;:]+$/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .toLowerCase();
}

function _resolve(target) {
  if (!target) return null;
  if (IDS.has(target)) return target;
  // exact alias
  for (const [id, n] of Object.entries(NOTICES)) {
    if (n.aliases.some(a => a === target)) return id;
    if (n.label.toLowerCase() === target) return id;
  }
  // longest alias contained in the phrase ("the weekly earn reports")
  let best = null, bestLen = 0;
  for (const [id, n] of Object.entries(NOTICES)) {
    for (const a of n.aliases) {
      if (a.length > bestLen && new RegExp(`\\b${a.replace(/[-/\\^$*+?.()|[\]{}]/g, "\\$&")}\\b`).test(target)) {
        best = id; bestLen = a.length;
      }
    }
  }
  return best;
}

function _duration(text) {
  const m = /\bfor\s+(?:the\s+)?(?:next\s+)?(\d+)\s*(minute|minutes|hour|hours|day|days|week|weeks)\b/i.exec(text || "");
  if (!m) {
    if (/\bfor\s+(?:an?\s+)?hour\b/i.test(text || "")) return 3600_000;
    if (/\bfor\s+(?:a\s+)?day\b/i.test(text || "")) return 86_400_000;
    if (/\btoday\b/i.test(text || "")) {
      const d = new Date(); d.setHours(23, 59, 59, 999);
      return Math.max(60_000, d.getTime() - Date.now());
    }
    if (/\buntil tomorrow\b/i.test(text || "")) {
      const d = new Date(); d.setDate(d.getDate() + 1); d.setHours(8, 0, 0, 0);
      return Math.max(60_000, d.getTime() - Date.now());
    }
    return null;
  }
  const n = Number(m[1]);
  const unit = m[2].toLowerCase();
  const mult = unit.startsWith("minute") ? 60_000
    : unit.startsWith("hour") ? 3600_000
    : unit.startsWith("day") ? 86_400_000
    : 604_800_000;
  return Math.max(60_000, n * mult);
}

/**
 * Interpret a message as a mute command.
 * @returns {null | { action:"mute"|"unmute", id?:string, target?:string, until:number|null, all?:boolean }}
 *   `target` is set without `id` when the words named something we don't know.
 */
function parse(text) {
  const s = String(text || "").trim();
  if (!s || s.length > 200) return null;

  const isUnmute = UNMUTE_IMP.test(s) || UNMUTE_VERBS.test(s);
  const isMute   = !isUnmute && (MUTE_IMP.test(s) || MUTE_VERBS.test(s));
  if (!isMute && !isUnmute) return null;

  let rest = s
    .replace(/^\s*(?:hey\s+jarvis[,\s]*)?(?:please\s+)?/i, "")
    .replace(MUTE_VERBS, " ")
    .replace(UNMUTE_VERBS, " ")
    .replace(MUTE_IMP, " ")
    .replace(UNMUTE_IMP, " ");

  const dur = _duration(rest);
  // _duration returns a length; the store wants an absolute deadline.
  const until = dur ? Date.now() + dur : null;
  rest = rest.replace(/\b(?:for|until)\s+(?:the\s+)?(?:next\s+)?(?:\d+\s*)?(?:minutes?|hours?|days?|weeks?|an?\s+hour|a\s+day|today|tomorrow)\b/gi, " ");
  rest = rest.replace(/\buntil (?:i|you) say\b/gi, " ");

  const target = _cleanTarget(rest);
  if (/^(?:everything|all|anything)$/.test(target)) {
    return { action: isUnmute ? "unmute" : "mute", all: true, until: null };
  }

  const id = _resolve(target);
  return id
    ? { action: isUnmute ? "unmute" : "mute", id, until: isUnmute ? null : until }
    : { action: isUnmute ? "unmute" : "mute", target, until: isUnmute ? null : until };
}

/** Human wording of what is muted, for "what are you not texting me about". */
function describe() {
  const items = list();
  if (!items.length) return "Nothing is muted — I'm texting you about everything.";
  const lines = items.map(i => `• ${i.label}${i.until ? ` (until ${new Date(i.until).toLocaleString()})` : ""}`);
  return `I'm not texting you about:\n${lines.join("\n")}`;
}

module.exports = {
  isMuted, mute, unmute, unmuteAll, list, describe, parse,
  labelOf, IDS: [...IDS], NOTICES,
};
