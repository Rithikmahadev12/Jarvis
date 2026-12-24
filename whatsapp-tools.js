"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — WhatsApp Tool Bridge
//
// Before this file, the WhatsApp poller answered every tool call with
// null, so "set a timer" / "check the weather" / etc. did nothing and
// the user just got "…" back.
//
// What this does:
//   1. Runs the SAME tool executor the web app uses
//      (server.js → executeAssistantTool, registered via setExecutor()).
//   2. Handles timers / reminders itself, delivering them as WhatsApp
//      messages. The web app's reminders only alert inside the web UI,
//      so WhatsApp gets its own store: data/wa-reminders.json
//      (inside data/, so persistence.js syncs it to B2 across deploys).
//   3. Blocks tools that only make sense on a screen (open a tab, show
//      the camera, play YouTube…) with a clear message instead of
//      pretending they worked.
//   4. Safety: the wallet private key is never sent over WhatsApp, and
//      non-owner users only get a small allowlist of tools.
// ═══════════════════════════════════════════════════════════════

const fs      = require("fs");
const path    = require("path");
const Manager = require("./whatsapp-manager");
const Sender  = require("./whatsapp-send");
const Mutes   = require("./mutes");

// Capability registry (tools/registry.js). Optional so the app still boots
// if the folder is missing, but it is the source of truth for tool policy
// now — manifest flags replace the hand-maintained sets below.
let _cap; // undefined = not tried, null = unavailable
function capReg() {
  if (_cap === undefined) { try { _cap = require("./tools/registry"); } catch (_) { _cap = null; } }
  return _cap;
}

const DATA_DIR   = path.join(__dirname, "data");
const STORE_FILE = path.join(DATA_DIR, "wa-reminders.json");

// IANA timezone used for "remind me at 5pm" style requests.
// Set WA_TIMEZONE in the environment to change it.
const TIMEZONE = process.env.WA_TIMEZONE || "America/Los_Angeles";

// ── tool policy ───────────────────────────────────────────────────
// Tools that act on a screen / the user's desktop UI. They can't work
// from a text chat.
const WEB_ONLY = new Set([
  "show_pc", "close_pc", "close_all_pcs",
  "show_camera", "hide_camera",
  "start_recording", "stop_recording", "clip_recording",
  "read_screen", "mute_jarvis", "unmute_jarvis",
  "open_build_mode", "open_research", "open_url",
  "open_on_computer", "control_app", "type_text",
  "play_music",
  "make_board", "show_board", "list_boards", "forget_board",
]);

// Never over WhatsApp, for anyone — these return a private key that
// would be left sitting in chat history.
const NEVER_ON_WHATSAPP = new Set([
  "get_wallet_private_key", "get_wallet_address",
]);

// Non-owner users (registered by the owner) may only use these.
// To give users more, add tool names here.
const NON_OWNER_TOOLS = new Set([
  "set_timer", "set_reminder", "cancel_reminder", "get_agenda",
  "get_weather", "get_news",
  "earn_status", "find_ways_to_earn", "check_wallet_balance",
]);

// ── tool selection: does this message need tools at all? ─────────
// Sending all ~80 tool definitions with every message is ~12k tokens
// (over Groq's 8k/min cap) and confuses small models. Instead we pick the
// few tools that match what the user wrote. No match => plain chat with no
// tools, which the engine answers on the hosted sandbox Ollama; any match
// => the few tools go to the cloud AI.
const STOP = new Set(["the","and","for","you","your","can","could","would","please","what","whats","how","are","this","that","with","about","have","does","just","me","my","get","set","check","show","tell","make","let","hey","hello","hi","thanks","thank","ok","okay"]);

// everyday words -> the tool-name words they point at
const SYNONYMS = {
  alarm: ["timer"], countdown: ["timer"], stopwatch: ["timer"],
  remind: ["reminder"], remember: ["reminder"], schedule: ["reminder", "agenda"], agenda: ["agenda"],
  forecast: ["weather"], rain: ["weather"], temperature: ["weather"], hot: ["weather"], cold: ["weather"], snow: ["weather"],
  headlines: ["news"], headline: ["news"],
  mail: ["email"], inbox: ["email"], gmail: ["email"],
  money: ["wallet", "earn", "balance"], balance: ["wallet"], solana: ["wallet"], crypto: ["wallet"], sol: ["wallet"],
  earning: ["earn"], earnings: ["earn"], income: ["earn"],
  bounty: ["bounty"], bounties: ["bounty"], github: ["bounty"],
  calendar: ["calendar"], meeting: ["calendar", "teams"], appointment: ["calendar", "appointment"],
  call: ["call"], phone: ["phone", "call"], text: ["message"],
  outreach: ["outreach", "revamp"], website: ["website"], leads: ["businesses"],
  // feature vault (private-features.js)
  features: ["feature"], private: ["feature"], vault: ["feature"], implement: ["feature"],
  build: ["feature"], tool: ["feature"], delete: ["feature"], remove: ["feature"],
};

function stemMatch(word, part) {
  if (word.length < 4 || part.length < 4) return word === part;
  return part.startsWith(word) || word.startsWith(part);
}

function allowedFor(account) {
  const isOwner = account.role === "owner";
  return (name) => {
    if (NEVER_ON_WHATSAPP.has(name) || WEB_ONLY.has(name)) return false;
    // Registry tools carry their policy in the manifest instead of a table.
    if (capReg() && capReg().has(name)) {
      const f = capReg().flagsOf(name);
      if (f.has("never") || f.has("screen")) return false;
      return isOwner || !f.has("ownerOnly");
    }
    return isOwner || NON_OWNER_TOOLS.has(name);
  };
}

/**
 * @param {object} account
 * @param {string} message
 * @param {object[]} allTools  hermes-engine TOOLS (OpenAI function schema)
 * @param {number} [max=6]
 * @returns {object[]} 0..max tools. Empty array = plain chat.
 */
function selectTools(account, message, allTools, max = 6) {
  const ok = allowedFor(account);
  // Registry modules join the pool, so a new capability is selectable with
  // no edit here. Descriptions are scored too (a manifest carries no keyword
  // table) when the message matches no tool name.
  const pool = (allTools || []).concat(capReg() ? capReg().list(ok) : []);
  const words = String(message || "").toLowerCase().match(/[a-z]{3,}/g) || [];
  const wanted = new Set();
  for (const w of words) {
    if (STOP.has(w)) continue;
    wanted.add(w);
    for (const syn of (SYNONYMS[w] || [])) wanted.add(syn);
  }
  if (!wanted.size) return [];

  const scored = [];
  for (const t of pool) {
    const name = t?.function?.name;
    if (!name || !ok(name)) continue;
    const parts = name.split("_").filter(x => x.length >= 3 && x !== "get" && x !== "set");
    let score = 0;
    for (const w of wanted) for (const part of parts) if (stemMatch(w, part)) score += 3;
    if (!score && capReg() && capReg().has(name)) {
      const desc = String(t?.function?.description || "").toLowerCase();
      for (const w of wanted) if (w.length >= 4 && desc.includes(w)) score += 1;
    }
    if (score) scored.push({ t, score });
  }
  scored.sort((a, b) => b.score - a.score);
  return scored.slice(0, max).map(x => x.t);
}

// ── stock mute commands the brain can call directly ─────────────
function applyMute(action, target, until) {
  if (action === "unmute" && (!target || target === "all")) {
    Mutes.unmuteAll();
    return { reply: "Right — I'll text you about everything again." };
  }
  const parsed = Mutes.parse(`${action === "unmute" ? "start texting me about" : "don't text me about"} ${target || ""}`);
  const id = parsed?.id;
  if (!id) {
    return {
      reply: `Which one? I can mute: ${Mutes.IDS.join(", ")}.`,
      pendingMute: { action, target },
    };
  }
  if (action === "unmute") { Mutes.unmute(id); return { reply: `Back on — ${Mutes.labelOf(id)}.`, intent: "mute" }; }
  Mutes.mute(id, until || null);
  return {
    reply: `Muted ${Mutes.labelOf(id)}${until ? ` until ${formatWhen(until)}` : " from now on"}. Say "start" and the name to bring it back.`,
    intent: "mute",
  };
}

/**
 * Handle a plain-language mute command before the brain sees it.
 * @returns {null|object} null when the message isn't a mute command.
 */
function handleCommand(text, account) {
  const cmd = Mutes.parse(text);
  if (!cmd) return null;
  if (account && account.role !== "owner") {
    return { reply: "Mute settings are the owner's, I'm afraid." };
  }
  if (cmd.action === "unmute" && cmd.all) return applyMute("unmute", "all");
  if (cmd.id) {
    if (cmd.action === "unmute") { Mutes.unmute(cmd.id); return { reply: `Back on — ${Mutes.labelOf(cmd.id)}.`, intent: "mute" }; }
    Mutes.mute(cmd.id, cmd.until);
    return {
      reply: `Muted ${Mutes.labelOf(cmd.id)}${cmd.until ? ` until ${formatWhen(cmd.until)}` : " from now on"}. Say "start" and the name to bring it back.`,
      intent: "mute",
    };
  }
  if (cmd.target) {
    const near = Object.entries(Mutes.NOTICES)
      .filter(([, n]) => n.aliases.some(a => a.includes(cmd.target) || cmd.target.includes(a)))
      .map(([id]) => id);
    if (near.length === 1) return applyMute(cmd.action, near[0], cmd.until);
    return {
      reply: `Not sure which one you mean, ${account?.name || "Sir"}. I can mute: ${Mutes.IDS.join(", ")}.`,
      intent: "mute",
    };
  }
  return { reply: `Which one? I can mute: ${Mutes.IDS.join(", ")}.`, intent: "mute" };
}

// ── executor registered by server.js ─────────────────────────────
let _executor = null;
function setExecutor(fn) { _executor = fn; }

// ── reminder store ───────────────────────────────────────────────
function loadStore() {
  try { return JSON.parse(fs.readFileSync(STORE_FILE, "utf8")) || []; }
  catch { return []; }
}
function saveStore(items) {
  if (!fs.existsSync(DATA_DIR)) fs.mkdirSync(DATA_DIR, { recursive: true });
  fs.writeFileSync(STORE_FILE, JSON.stringify(items, null, 2), "utf8");
}

function formatDuration(ms) {
  const s = Math.max(1, Math.round(ms / 1000));
  if (s < 60)    return `${s} second${s === 1 ? "" : "s"}`;
  if (s < 120 && s % 60) return `${Math.floor(s / 60)}m ${s % 60}s`;
  const m = Math.round(s / 60);
  if (m < 60)    return `${m} minute${m === 1 ? "" : "s"}`;
  const h = Math.floor(m / 60), rem = m % 60;
  if (h < 24)    return rem ? `${h}h ${rem}m` : `${h} hour${h === 1 ? "" : "s"}`;
  const d = Math.round(h / 24);
  return `${d} day${d === 1 ? "" : "s"}`;
}

function formatWhen(dueAt) {
  try {
    return new Intl.DateTimeFormat("en-US", {
      timeZone: TIMEZONE, weekday: "short", month: "short", day: "numeric",
      hour: "numeric", minute: "2-digit",
    }).format(new Date(dueAt));
  } catch { return new Date(dueAt).toString(); }
}

function addItem({ userKey, type, label, dueAt, replyTo = null }) {
  const items = loadStore();
  const item = {
    id: `${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
    userKey, type, replyTo,
    label: label || (type === "timer" ? "Timer" : "Reminder"),
    createdAt: Date.now(), dueAt, fired: false, attempts: 0,
  };
  items.push(item);
  saveStore(items);
  return item;
}

// ── WhatsApp-native tools ────────────────────────────────────────
function handleNative(name, args, { account, T, replyTo }) {
  const { userKey } = account;

  if (name === "set_timer") {
    const secs = Number(args.duration_seconds) || 0;
    if (secs <= 0) return { reply: `How long should the timer be, ${T}?` };
    const dueAt = Date.now() + secs * 1000;
    const item = addItem({ userKey, type: "timer", label: args.label || `${formatDuration(secs * 1000)} timer`, dueAt, replyTo });
    return { reply: `Timer set for ${formatDuration(secs * 1000)}, ${T}. I'll text you when it's up.`, action: "TIMER_SET", intent: "timer", meta: { id: item.id, dueAt } };
  }

  if (name === "set_reminder") {
    let dueAt = null;
    if (args.datetime_iso) {
      const parsed = Date.parse(args.datetime_iso);
      if (!Number.isNaN(parsed)) dueAt = parsed;
    }
    if (dueAt == null && args.duration_seconds) dueAt = Date.now() + Number(args.duration_seconds) * 1000;
    if (dueAt == null) return { reply: `When should I remind you, ${T}?` };
    if (dueAt <= Date.now()) return { reply: `That time has already passed, ${T}. When should I remind you?` };
    const item = addItem({ userKey, type: "reminder", label: args.label || "your reminder", dueAt, replyTo });
    return { reply: `Got it, ${T}. I'll text you about "${item.label}" on ${formatWhen(dueAt)}.`, action: "REMINDER_SET", intent: "reminder", meta: { id: item.id, dueAt } };
  }

  if (name === "cancel_reminder") {
    const items = loadStore();
    let cands = items.map((it, i) => ({ it, i })).filter(x => x.it.userKey === userKey && !x.it.fired);
    if (args.type === "timer") cands = cands.filter(x => x.it.type === "timer");
    else if (args.type === "reminder") cands = cands.filter(x => x.it.type !== "timer");
    const top = cands.sort((a, b) => b.it.createdAt - a.it.createdAt)[0];
    if (!top) return { reply: `Nothing active to cancel, ${T}.` };
    const [removed] = items.splice(top.i, 1);
    saveStore(items);
    return { reply: `Cancelled — "${removed.label}", ${T}.`, action: "REMINDER_CANCEL", intent: "reminder" };
  }

  if (name === "get_agenda") {
    const mine = loadStore()
      .filter(it => it.userKey === userKey && !it.fired)
      .sort((a, b) => a.dueAt - b.dueAt)
      .slice(0, 10);
    if (!mine.length) return { reply: `Nothing scheduled on WhatsApp, ${T}.` };
    const lines = mine.map(it => `• ${it.type === "timer" ? "⏱" : "🔔"} ${it.label} — ${formatWhen(it.dueAt)}`);
    return { reply: `Here's what's coming up, ${T}:\n${lines.join("\n")}`, intent: "agenda" };
  }

  return null;
}

// ── public: run one tool for a WhatsApp user ─────────────────────
async function executeTool(name, args, { account, replyTo = null, rawMessage = "" }) {
  const T = account.name || "Sir";
  const isOwner = account.role === "owner";
  args = args && typeof args === "object" ? args : {};
  args._userKey = account.userKey;

  if (NEVER_ON_WHATSAPP.has(name)) {
    return { reply: `I won't send wallet keys over WhatsApp, ${T} — they'd sit in your chat history. Open the Jarvis web app for that.` };
  }
  if (!isOwner && !NON_OWNER_TOOLS.has(name)) {
    return { reply: `That one's owner-only over WhatsApp, ${T}.` };
  }

  // Feature vault: add / run / list / delete features. Building happens in the
  // background and the result is texted back, so a slow model never hits the
  // poller's 60s limit.
  if (name === "add_feature" || name === "run_feature" || name === "list_features" || name === "delete_feature") {
    const Features = require("./private-features");
    return Features.handleTool(name, args, {
      T,
      rawMessage,
      notify: (text) => Sender.sendText(account.whatsappApiKey, text, replyTo || null),
    });
  }

  if (name === "mute_notice" || name === "unmute_notice") {
    return applyMute(name === "unmute_notice" ? "unmute" : "mute", args.target, args.until ? Date.parse(args.until) : null);
  }

  if (capReg() && capReg().has(name)) {
    try {
      const res = await capReg().run(name, args, { userKey: account.userKey, T, replyTo });
      if (res && res.reply) return res;
      return { reply: res ? String(res) : `${name} ran, ${T}.` };
    } catch (e) {
      return { reply: `"${name}" failed, ${T}: ${e.message}` };
    }
  }

  const native = handleNative(name, args, { account, T, replyTo });
  if (native) return native;

  if (WEB_ONLY.has(name) || (capReg() && capReg().flagsOf(name).has("screen"))) {
    return { reply: `That one acts on a screen, ${T}, so it only works in the Jarvis web app — I can't do it from WhatsApp.` };
  }

  if (!_executor) {
    return { reply: `My tools aren't connected yet, ${T} — give it a moment after a restart and try again.` };
  }

  const result = await _executor(name, args, {
    T,
    userTimezone: TIMEZONE,
    userName:     account.name,
    moodContext:  "",
    sessionId:    `wa:${account.userKey}`,
    fromPhone:    false,
  });
  return result;
}

// ── scheduler: deliver due timers/reminders over WhatsApp ────────
let _timer = null;
let _running = false;
const MAX_ATTEMPTS = 5;

async function deliverDue() {
  if (_running) return;
  _running = true;
  try {
    const items = loadStore();
    const now = Date.now();
    let changed = false;

    for (const it of items) {
      if (it.fired || it.dueAt > now) continue;

      const account = Manager.getAccount(it.userKey);
      if (!account || !account.whatsappApiKey) { it.fired = true; changed = true; continue; }

      // A muted notice stays queued — timers and reminders are separate ids.
      const noticeId = it.type === "timer" ? "timers" : "reminders";
      if (Mutes.isMuted(noticeId)) continue;

      const lateMs = now - it.dueAt;
      const lateNote = lateMs > 90_000 ? ` (sent ${formatDuration(lateMs)} late — Jarvis was restarting)` : "";
      const text = it.type === "timer"
        ? `⏰ Time's up, ${account.name} — "${it.label}".${lateNote}`
        : `🔔 Reminder, ${account.name}: ${it.label}.${lateNote}`;

      try {
        await Sender.sendText(account.whatsappApiKey, text, it.replyTo || null);
        it.fired = true;
      } catch (e) {
        it.attempts = (it.attempts || 0) + 1;
        console.warn(`[WA-TOOLS] Couldn't deliver "${it.label}" (try ${it.attempts}/${MAX_ATTEMPTS}): ${e.message}`);
        if (it.attempts >= MAX_ATTEMPTS) it.fired = true;
      }
      changed = true;
    }

    if (changed) {
      // keep the file small: drop items fired more than a day ago
      const cutoff = now - 24 * 3600_000;
      saveStore(items.filter(it => !it.fired || it.dueAt > cutoff));
    }
  } catch (e) {
    console.warn("[WA-TOOLS] scheduler error:", e.message);
  } finally {
    _running = false;
  }
}

function startScheduler() {
  if (_timer) return;
  _timer = setInterval(deliverDue, 15_000);
  if (_timer.unref) _timer.unref();
  console.log("[WA-TOOLS] Reminder scheduler started (WhatsApp timers/reminders).");
  setTimeout(deliverDue, 20_000); // catch anything that came due while we were down
}

module.exports = { executeTool, setExecutor, startScheduler, selectTools, handleCommand, TIMEZONE };
