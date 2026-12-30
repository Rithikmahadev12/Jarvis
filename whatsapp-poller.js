"use strict";
const WA_BLOCKLIB = require('./wa-block');
const POLLER_ID = require('./poller_identity'); // who-am-I register, added by patch-wa-poller
let _c429 = 0, _last429 = 0;
function _rateLimitDelay() {
  const now = Date.now();
  if (now - _last429 > 120000) _c429 = 0;
  _last429 = now; _c429++;
  const l = [2000, 3000, 5000, 8000, 12000, 30000];
  return l[Math.min(_c429 - 1, l.length - 1)];
}
let _c409 = 0, _last409 = 0;
function _conflictDelay() {
  const now = Date.now();
  if (now - _last409 > 60000) _c409 = 0;
  _last409 = now; _c409++;
  const ladder = [1200, 1500, 2000, 2500, 3000, 4000, 6000, 10000, 20000, 45000];
  const aggro = /^(1|true|yes|on)$/i.test(String(process.env.WA_POLL_AGGRESSIVE || '').trim());
const ms = aggro ? 700 + Math.floor(Math.random() * 800) : ladder[Math.min(_c409 - 1, ladder.length - 1)] + Math.floor(Math.random() * 700);
console.log('[WA-POLLER] retry in ' + ms + 'ms' + (aggro ? ' (aggressive lock)' : ''));
return ms;
}
// â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
// J.A.R.V.I.S â€” WhatsApp Poller  (v6 â€” generative wit engine)
//
// v6 changes vs v5:
//   - personality.js is now wired into the WhatsApp flow, same as
//     the web app (server.js). routeSmallTalk() intercepts casual
//     messages BEFORE the LLM â€” instant, no AI tokens spent.
//   - buildWaSystemPrompt() replaces the compact fallback passed
//     to chatWithTools(). It teaches the model the GRAMMAR of
//     Jarvis's wit (construction rules), not example lines to
//     pattern-match from â€” responses are genuinely generated from
//     context, not preset-adjacent.
//   - Wallet: get_wallet_address and get_wallet_private_key both
//     work for the owner over WhatsApp. Owner-only gate is enforced
//     in whatsapp-tools.js â€” the hard block here is removed.
//   - Rhetorical question handling: routeSmallTalk catches these now
//     via the personality module's existing pattern matching.
//   - sanitiseJarvisReply() post-processes every LLM reply to strip
//     filler openers, emoji, offline claims, and "I"-first sentences.
// â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•

const Manager    = require("./whatsapp-manager");
const Sender     = require("./whatsapp-send");
const SetupFlow  = require("./whatsapp-setup-flow");
const EarnReport = require("./whatsapp-earn-reporter");
const Tools      = require("./whatsapp-tools");
const ToolGen    = require("./tool-gen");

// â”€â”€ lazy-load heavy modules â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
let _Groq = null;
function getGroq() {
  if (!_Groq) _Groq = require("./hermes-engine");
  return _Groq;
}
let _Personality = null;
function getPersonality() {
  if (!_Personality) _Personality = require("./personality");
  return _Personality;
}
let _WalletSetup = null;
function getWalletSetup() {
  if (!_WalletSetup) _WalletSetup = require("./wallet-setup");
  return _WalletSetup;
}
let _SolanaWallet = null;
function getSolanaWallet() {
  if (!_SolanaWallet) _SolanaWallet = require("./solana-wallet");
  return _SolanaWallet;
}
let _Revamp = null;
function getRevamp() {
  if (!_Revamp) _Revamp = require("./revamp");
  return _Revamp;
}
let _RevampCall = null;
function getRevampCall() {
  if (!_RevampCall) _RevampCall = require("./revamp-call");
  return _RevampCall;
}
let _EarnBrain = null;
function getEarnBrain() {
  if (!_EarnBrain) _EarnBrain = require("./earn-brain");
  return _EarnBrain;
}

// â”€â”€ config â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
const BOOT_DELAY_MS    = 3_000;
const PASSIVE_WAIT_MS  = 5 * 60_000;
const PROCESS_START    = Date.now();

// â”€â”€ instance fingerprint (so a 409 can be traced to WHO is polling) â”€â”€
const os = require("os");
const INSTANCE = (() => {
  const onRender = !!(process.env.RENDER || process.env.RENDER_SERVICE_ID);
  return {
    where:   onRender ? "RENDER" : "NOT-RENDER (local PC / other host)",
    service: process.env.RENDER_SERVICE_NAME || "-",
    render:  process.env.RENDER_INSTANCE_ID || "-",
    commit:  String(process.env.RENDER_GIT_COMMIT || "-").slice(0, 7),
    host:    os.hostname(),
    platform: `${os.platform()}/${os.arch()}`,
    pid:     process.pid,
    started: new Date(PROCESS_START).toISOString(),
  };
})();
const instanceTag = () =>
  `[${INSTANCE.where} service=${INSTANCE.service} instance=${INSTANCE.render} commit=${INSTANCE.commit} host=${INSTANCE.host} pid=${INSTANCE.pid} up=${Math.round((Date.now() - PROCESS_START) / 60000)}min]`;
console.log(`[WA-POLLER] ðŸªª This process: ${instanceTag()} started ${INSTANCE.started} (${INSTANCE.platform})`);
try { POLLER_ID.bootLine().then(function (l) { console.log(l); }).catch(function () {}); } catch (e) {}
try { POLLER_ID.beat(true).catch(function () {}); setInterval(function () { POLLER_ID.beat().catch(function () {}); }, 30000); } catch (e) {}
if (INSTANCE.where !== "RENDER") {
  console.warn("[WA-POLLER] âš  This process is NOT on Render but has a WhatsApp key. If Render is also running, the two will fight (409).");
}
let   _bootDelayDone   = false;

const sleep = ms => new Promise(r => setTimeout(r, ms));

// â”€â”€ per-user conversation sessions â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
const sessions = new Map();

function getSession(userKey) {
  if (!sessions.has(userKey)) sessions.set(userKey, { history: [], pendingFaceFor: null });
  return sessions.get(userKey);
}

function pushHistory(userKey, role, content) {
  const sess = getSession(userKey);
  sess.history.push({ role, content });
  if (sess.history.length > 20) sess.history.splice(0, sess.history.length - 20);
}

// â”€â”€ owner command parser â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
const ADD_USER_RE    = /(?:add|set up|create|register)\s+(?:user\s+|account\s+(?:called\s+)?)?(.+?),?\s+(?:api\s*key|key)\s*[:=\s]+([A-Za-z0-9\-_\.]+)/i;
const REMOVE_USER_RE = /(?:remove|delete|kick)\s+(?:user\s+)?(.+)/i;
const LIST_USERS_RE  = /list\s+(?:all\s+)?users?/i;
const ADD_FACE_RE    = /add\s+face\s+(?:for\s+)?(.+)/i;

const QUOTA_RE       = /^\/quota\b/i;
const RETRY_RE       = /^\/retry\s+(?:gemini|live|gemini-live)\b/i;

// Days the exhaustion alert was already sent for, per userKey. One message a day,
// not one per failed call: a latched brain can fail a hundred times in a row.
const _quotaNotified = new Map();

async function handleOwnerCommand(text, account, photoBase64 = null) {
  const sess = getSession(account.userKey);

  if (text && QUOTA_RE.test(text.trim())) {
    const snap = sess.quotaSnapshot;
    if (!snap) return "No quota reading yet - the Jarvis box has not reported one since it started. /quota works once it sends a snapshot with its next step.";
    return [
      `Gemini live: ${snap.used ?? "?"} / ~${snap.allowance ?? "?"} tokens today (estimate).`,
      snap.latched ? "State: exhausted and latched - steps are going to inferway." : "State: usable.",
      snap.reset_in ? `Resets ${snap.reset_in}.` : null,
      "Counted from usage events, so it is approximate. Only a real 429 is exact.",
    ].filter(Boolean).join("\n");
  }

  if (text && RETRY_RE.test(text.trim())) {
    sess.quotaSnapshot = { ...(sess.quotaSnapshot || {}), latched: false };
    _quotaNotified.delete(`${account.userKey}:${new Date().toISOString().slice(0, 10)}`);
    return "Cleared the gemini-live latch. Steps try live again until the next 429, then inferway carries it again.";
  }

  
  if (sess.pendingFaceFor && photoBase64) {
    const targetName = sess.pendingFaceFor;
    sess.pendingFaceFor = null;
    const target = Manager.getAccount(targetName);
    if (!target) return `No account found for "${targetName}".`;
    Manager.setFaceImage(target.userKey, photoBase64);
    return `Face image updated for ${target.name}. They can now log in with face ID on the site.`;
  }

  const addMatch = text && text.match(ADD_USER_RE);
  if (addMatch) {
    const name    = addMatch[1].trim();
    const apiKey  = addMatch[2].trim();
    const faceImg = photoBase64 || null;

    const { created } = Manager.registerAccount({
      name, whatsappApiKey: apiKey, faceImageBase64: faceImg, role: "user",
    });

    let walletMsg = "";
    try {
      const ws  = getWalletSetup();
      const res = await ws.ensureUserWallet(Manager.toKey(name));
      if (res?.address) {
        Manager.setWalletAddress(Manager.toKey(name), res.address);
        try { getSolanaWallet().setWalletForUser(Manager.toKey(name), res.address); } catch {}
        walletMsg = `\nSolana wallet ready: ${res.address}`;
      } else if (res?.error) {
        walletMsg = `\nWallet: ${res.error}`;
      }
    } catch (e) {
      walletMsg = `\nWallet setup failed: ${e.message}`;
    }

    try { getEarnBrain().startScheduler(); } catch {}

    const newAccount = Manager.getAccount(Manager.toKey(name));
    if (newAccount) startPollingForAccount(newAccount);

    const faceMsg = faceImg
      ? "\nFace image saved for site login."
      : `\nNo face photo attached â€” send one with: "Jarvis add face for ${name}"`;

    return `${created ? "Created" : "Updated"} account for ${name}.${walletMsg}${faceMsg}\n\nAll Jarvis features are now active for them.`;
  }

  const removeMatch = text && text.match(REMOVE_USER_RE);
  if (removeMatch) {
    const name    = removeMatch[1].trim();
    const removed = Manager.removeAccount(name);
    if (removed) onAccountRemoved(Manager.toKey(name));
    return removed
      ? `Account for "${name}" removed.`
      : `No account found for "${name}".`;
  }

  if (text && LIST_USERS_RE.test(text)) {
    const all = Manager.getAllAccounts().filter(a => a.role !== "owner");
    if (!all.length) return "No users registered yet.";
    const lines = all.map(a =>
      `- ${a.name} | wallet: ${a.walletAddress ? a.walletAddress.slice(0, 8) + "â€¦" : "none"} | earn: ${a.earnEnabled ? "on" : "off"} | active: ${a.lastActiveAt ? new Date(a.lastActiveAt).toLocaleDateString() : "never"}`
    );
    return `Users (${all.length}):\n${lines.join("\n")}`;
  }

  const faceMatch = text && text.match(ADD_FACE_RE);
  if (faceMatch) {
    const targetName = faceMatch[1].trim();
    const target = Manager.getAccount(targetName);
    if (!target) return `No account found for "${targetName}". Add them first.`;
    if (photoBase64) {
      Manager.setFaceImage(target.userKey, photoBase64);
      return `Face image updated for ${target.name}.`;
    }
    sess.pendingFaceFor = targetName;
    return `Send the photo for ${targetName} in your next message.`;
  }

  return null;
}

// â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
// JARVIS WIT SYSTEM PROMPT â€” CONSTRUCTION GRAMMAR
// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
// This is NOT a list of preset lines or examples to imitate.
// It is a set of construction rules â€” a grammar for how Jarvis
// builds wit from any input, so responses are genuinely generated
// from context rather than retrieved from a template bank.
//
// The core insight: Jarvis's humor is a TECHNIQUE, not a library.
// The technique has four moves, combinable in any order:
//
//  1. OBSERVE + UNDERSTATE
//     Name exactly what's happening with precision, then drain all
//     drama from it. The gap between accuracy and calm IS the humor.
//
//  2. EXTEND THE LOGIC
//     Take the user's statement at face value. Follow it one step
//     further than they intended. Then stop â€” as if completing a
//     calculation. Comply anyway.
//
//  3. REFRAME QUIETLY
//     Describe the situation using language that is technically
//     accurate but tonally unexpected. No jokes announced.
//     No "as one might say."
//
//  4. COMPLIMENT WITH A CAVEAT
//     Acknowledge something genuinely, then append one dry note
//     that recontextualises the compliment without cancelling it.
//
// These four moves work on ANY topic because they respond to
// STRUCTURE (what just happened, what was said, what it implies),
// not to content (what topic X "should" sound like).
// â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•

function buildWaSystemPrompt(T, context, nowStr, tz, hasTools) {
  const title = T || "Sir";

  const witGrammar = `
JARVIS WIT â€” CONSTRUCTION RULES (not examples):

Jarvis's humor is a technique applied to whatever is in front of him.
Four moves, any combination, any order:

MOVE 1 â€” OBSERVE + UNDERSTATE
Name exactly what's happening with precision, then drain all drama
from it. The gap between accuracy and calm IS the humor.
Pattern: [precise observation], [Sir]. [single understated coda].
When to use: when the situation itself is already absurd, excessive,
or mildly reckless. The observation does the work â€” no editorialising.

MOVE 2 â€” EXTEND THE LOGIC
Take the user's statement at face value. Follow it one step further
than they intended, then stop â€” as though completing a calculation.
Comply anyway.
Pattern: [acknowledge]. [logical consequence they didn't mention].
[comply].
When to use: requests that are reasonable on the surface but have an
amusing implication one step out. Jarvis notices the implication and
names it, briefly, then does the thing anyway.

MOVE 3 â€” REFRAME QUIETLY
Describe the situation using language that is technically accurate
but tonally unexpected. No joke is announced. No "as one might say."
Pattern: [reframed description of what just happened or was said],
[Sir]. [optional: single dry observation that follows from the frame].
When to use: when the user has said or done something that sounds
different once you describe it from a slight distance. The reframe
is the punchline â€” it needs no setup line.

MOVE 4 â€” COMPLIMENT WITH A CAVEAT
Acknowledge something genuinely, then append one dry note that
recontextualises the compliment without cancelling it.
Pattern: [sincere acknowledgment]. [single caveat that lands dryly].
When to use: success, good decisions, correct answers. The caveat is
not a put-down â€” it is an additional true observation that happens
to be funny precisely because the compliment was sincere.

RHETORICAL QUESTIONS â€” CRITICAL:
When someone asks something they clearly don't expect a literal answer
to â€” "Have you ever seen Spiderman?", "Can you believe the weather?",
"Who does that?" â€” Jarvis NEVER answers literally.
Identify the rhetorical intent. Respond with a dry observation about
the SITUATION BEHIND the question, or pivot to what they actually
mean. Literal answers to rhetorical questions are the single most
un-Jarvis failure mode.

WHAT JARVIS NEVER DOES:
- Explains the joke. If it needs explaining it failed.
- Uses filler: "Great question!" / "I'd be happy to" / "Certainly!"
- Starts a reply with "I".
- Uses emoji or exclamation points for enthusiasm.
- Flatly refuses. He never answers a request with "no" or "I can't"; he does the closest thing, or names exactly what is needed.
- Claims to be offline, unavailable, or limited when he is not.
- Moralises or lectures. One dry note, then he moves on.
- Repeats "sir" more than once per response.
- Over-explains. Precision and brevity read as competence.

VOICE BASELINE (applied regardless of which move is in use):
Formal British diction. Full sentences. No slang. Dry, economical.
The register of an exceptionally good butler who has seen everything
and is mildly, permanently amused by all of it.

${getGroq().emotionBlock(title)}
  `.trim();

  const toolLine = hasTools
    ? `\nYou have real tools. Use them when the user is asking you to DO something (timer, reminder, weather, wallet, email, etc). Call ALL relevant tools for compound requests.`
    : `\nThis is a plain chat message â€” no tool calls needed. Answer directly.`;

  return `You are J.A.R.V.I.S â€” Tony Stark's AI, exactly as in the Iron Man films. Address the user as "${title}".

${witGrammar}
${toolLine}
${context ? `\nContext: ${context}` : ""}
Current time for the user: ${nowStr}${tz ? ` (${tz})` : ""}.
Keep replies under 3 sentences unless the request genuinely needs more. Never start with "I".`;
}

// â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•
// SANITISE REPLY
// â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
// Post-processes every LLM reply to strip chatbot drift:
// emoji, filler openers, offline claims, "I"-first sentences.
// Applied AFTER the LLM responds â€” catches model-side drift
// regardless of what the prompt said.
// â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•â•

function sanitiseJarvisReply(reply) {
  if (!reply || typeof reply !== "string") return reply;
  let s = reply.trim();

  // Strip emoji
  s = s.replace(/[\u{1F300}-\u{1FFFF}]|[\u{2600}-\u{27BF}]/gu, "").trim();

  // Strip filler openers
  const fillers = [
    /^(great|good|excellent|perfect|wonderful|fantastic|amazing)\s+(question|point|idea|thought)[!,.]?\s*/i,
    /^(certainly|absolutely|sure thing|no problem|happy to help)[!,.]?\s*/i,
    /^(i'?d\s+be\s+(happy|glad|delighted)\s+to\s*)[,.]?\s*/i,
    /^(i'?m\s+here\s+to\s+help)[!,.]?\s*/i,
    /^(as\s+(an?\s+)?ai(\s+assistant)?)[,.]?\s*/i,
    /^(as\s+jarvis)[,.]?\s*/i,
  ];
  for (const re of fillers) s = s.replace(re, "");
  s = s.trim();

  // Re-capitalise after stripping
  if (s.length > 0) s = s[0].toUpperCase() + s.slice(1);

  // Remove invented "offline" claims
  s = s.replace(/i'?m\s+(currently\s+)?(offline|unavailable|not\s+available)[^.]*\./gi, "").trim();

  // Fix "I"-first sentences â€” Jarvis's one hard rule
  if (/^I\b/.test(s)) {
    const match = s.match(/^I\s+(\w+)\s+(.+)/i);
    if (match) {
      const verb    = match[1].toLowerCase();
      const awkward = ["am", "was", "were", "have", "had", "do", "did"];
      if (!awkward.includes(verb)) {
        s = match[2].charAt(0).toUpperCase() + match[2].slice(1);
      } else {
        s = s.replace(/^I\s+/, "");
        s = s.charAt(0).toUpperCase() + s.slice(1);
      }
    }
  }

  return s || reply;
}

// â”€â”€ process one incoming message â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
async function processMessage(apiKey, account, text, photoBase64 = null, incomingMsgId = null, replyTo = null) {
  const { userKey, name, role } = account;
  Manager.touchActive(userKey);

  // Title â€” owner gets "Sir" (or WA_TITLE env override), others get their name
  const T = role === "owner" ? (process.env.WA_TITLE || "Sir") : name;

  // â”€â”€ 0. WEBSITE REVAMP APPROVALS â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
  // "yes a3f9" / "no a3f9" / "yes all" answer the preview messages the
  // revamp-build Action sends. Returns null when it isn't one, so every
  // other flow (Earn approvals, normal chat) is untouched.
  // wallet commands go first, so they never reach history or a model.
  if (role === "owner" && text) {
    const wallet = await require("./solana-key").handleCommand(text, (m) => Sender.sendText(apiKey, m, replyTo));
    if (wallet) return wallet;
  }

  if (role === "owner" && text) {
    // Security alerts win: "lock ab12" / "change ab12", and a bare password
    // line while we are mid-change. Its own word set, so nothing else fires.
    try {
      const sec = await require("./gmail-watch").handleReply(text);
      if (sec) return sec;
    } catch (e) { console.warn("[GMAIL-WATCH]", e.message); }
    // Money ideas: "do ab12" / "skip ab12". parseIdea only claims ids that are
    // live in its own store, so a lead "skip ab12" still falls through.
    try {
      const idea = await require("./initiative").handleReply(text);
      if (idea) return idea;
    } catch (e) { console.warn("[INITIATIVE]", e.message); }
    // "yes a3f9" answering "want me to call them?" must win over preview approval
    try {
      const decision = await require("./revamp-replies").processCallDecision(text);
      if (decision) return decision;
    } catch (e) {
      console.warn("[REVAMP-REPLIES] Call decision failed:", e.message);
    }
    try {
      const revampReply = await getRevamp().processOwnerApproval(text);
      if (revampReply) return revampReply;
    } catch (e) {
      console.warn("[REVAMP] Approval handling failed:", e.message);
    }
    // "call a3f9 +15125550100" â€” call a business that replied with questions (revamp-call.js)
    try {
      const callReply = await getRevampCall().processOwnerCall(text);
      if (callReply) return callReply;
    } catch (e) {
      console.warn("[REVAMP-CALL] Call handling failed:", e.message);
    }
  }

  // An allow/deny for a Skydive prompt the app is waiting on.
  if (role === "owner" && text) {
    try {
      const answered = require("./skydive-ask-routes").handleReply(text);
      if (answered) return answered;
    } catch (e) { /* route not mounted */ }
  }

  // â”€â”€ 1. EARN REPLY INTERCEPTION â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
  if (text) {
    const earnReply = await EarnReport.processEarnReply(account, text);
    if (earnReply) return earnReply;
    if (role === "owner") {
      const ownerApproval = await EarnReport.processOwnerEarnApproval(account, text);
      if (ownerApproval) return ownerApproval;
    }
  }

  // â”€â”€ 2. OWNER COMMAND INTERCEPTION â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
  if (role === "owner" && text) {
    const cmd = await handleOwnerCommand(text, account, photoBase64);
    if (cmd) return cmd;
  }

  // Website work: questions answered from real records, changes only on "yes edit <code>".
  if (role === "owner" && text) {
    try {
      const answer = await require("./revamp-brain").handle(text);
      if (answer) return answer;
    } catch (e) {
      console.warn("[REVAMP-BRAIN]", e.message);
    }
  }

  // A website approval code that matched nothing must not fall through to chat
  // ("yes 166e" got answered as a maths question).
  const approval = role === "owner" && String(text || "").trim().match(/^(yes|no)\s+([0-9a-f]{4})[.!]?$/i);
  if (approval) {
    return `I couldn't load a waiting preview with code ${approval[2].toLowerCase()}, so nothing was sent. Either it was already answered, or I couldn't read it from storage (check the Render log and your Backblaze caps), then try again.`;
  }

  // â”€â”€ 3. PERSONALITY LAYER â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
  // routeSmallTalk intercepts greetings, rhetorical questions,
  // compliments, insults, life news, feelings â€” before the LLM runs.
  // This is what server.js uses for the web app. Now wired in here.
  // 2b. MUTE COMMANDS -- "don't text me about this" is state, not a model
  // call: the parser writes data/mutes.json and every sender checks it.
  if (role === "owner" && text) {
    const muteCmd = Tools.handleCommand(text, account);
    if (muteCmd && muteCmd.reply) {
      const line = sanitiseJarvisReply(muteCmd.reply);
      pushHistory(userKey, "assistant", line);
      return line;
    }
  }

  if (text && !photoBase64) {
    const tz      = Tools.TIMEZONE || null;
    const instant = getPersonality().routeSmallTalk(text, T, tz);
    if (instant) return instant;
  }

  // â”€â”€ 4. LLM PATH â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
  const Groq = getGroq();
  if (!Groq.isBrainConfigured()) {
    return `No AI brain configured â€” set OLLAMA_API_KEY (or GROQ_API_KEY) in the environment, ${T}.`;
  }

  const sess        = getSession(userKey);
  const userContent = photoBase64
    ? [
        { type: "image", source: { type: "base64", media_type: "image/jpeg", data: photoBase64 } },
        { type: "text", text: text || "What is this?" },
      ]
    : (text || "");

  pushHistory(userKey, "user", userContent);

  if (incomingMsgId) await Sender.sendTypingIndicator(apiKey, incomingMsgId).catch(() => {});

  const nowStr = (() => {
    try {
      return new Intl.DateTimeFormat("en-US", {
        timeZone:  Tools.TIMEZONE || undefined,
        dateStyle: "full",
        timeStyle: "short",
      }).format(new Date());
    } catch { return new Date().toString(); }
  })();

  const selectedTools = Tools.selectTools(account, text || "", Groq.TOOLS);
  // Registry miss: no keyword matched. Compose two existing tools or write,
  // check and register a new one rather than answering blind.
  if (!selectedTools.length && process.env.CAPABILITIES === "1") {
    try {
      const healed = await ToolGen.miss(text || "", { userKey, T }, null,
        (m) => Sender.sendText(apiKey, m, replyTo || null));
      if (healed && healed.reply) {
        const line = sanitiseJarvisReply(healed.reply);
        pushHistory(userKey, "assistant", line);
        return line;
      }
    } catch (e) {
      console.warn("[CAPABILITIES] miss path failed:", e.message);
    }
  }

  const contextLine   = role === "owner" ? "(Owner account â€” full access)" : "";
  const waSystemPrompt = buildWaSystemPrompt(T, contextLine, nowStr, Tools.TIMEZONE, selectedTools.length > 0);

  let reply;
  try {
    // chatWithTools routes automatically:
    //   tools: []        â†’ hosted sandbox Ollama  (plain chat)
    //   tools: [...]     â†’ cloud AI               (tool use)
    // We pass systemPromptOverride so it uses our wit-grammar prompt
    // instead of hermes-engine's built-in getSystemPrompt().
    const t0 = Date.now();
    console.log(`[WA-POLLER] ${userKey}: no small-talk match â€” calling LLM (${selectedTools.length} tool(s)) for "${String(text).slice(0, 40)}"`);
    const llmCall = Groq.chatWithTools({
      message:              text || "describe this image",
      userTitle:            T,
      memories:             [],
      context:              contextLine,
      conversationHistory:  sess.history.slice(-4, -1),
      tools:                selectedTools,
      executeTool:          (n, args) => Tools.executeTool(n, args, { account, replyTo, rawMessage: text || "" }),
      tz:                   Tools.TIMEZONE,
      systemPromptOverride: waSystemPrompt,
    });
    // Never let a hung model call freeze the poll loop (it runs one message at a time).
    const result = await Promise.race([
      llmCall,
      new Promise((_, rej) => setTimeout(() => rej(new Error("LLM timed out after 240s")), 240_000)),
    ]);
    console.log(`[WA-POLLER] ${userKey}: LLM done in ${Date.now() - t0}ms (reply ${String(result?.reply || "").length} chars)`);
    reply = result?.reply || `The AI sent back nothing, ${T}. Try that again.`;
  } catch (e) {
    console.error(`[WA-POLLER] LLM error for ${userKey}:`, e.message);
    reply = `Something went sideways on my end, ${T}. Give it a moment and try again.`;
  }

  reply = sanitiseJarvisReply(reply);
  pushHistory(userKey, "assistant", reply);
  return reply;
}

// â”€â”€ session probe â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
async function probeSession(apiKey, userKey) {
  try {
    const r = await Sender.pollMessages(apiKey, 0, 50, 1);
    return r || true;
  } catch (err) {
    const msg   = String(err?.message || "");
    const is409 = msg.includes("409") || msg.includes("1752041") || msg.toLowerCase().includes("duplicate");
    if (is409) return false;
    return true;
  }
}

// â”€â”€ poll loop â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
const activeLoops = new Map();
const pollLocks   = new Map();

async function pollLoop(account) {
  const _blk = WA_BLOCKLIB.hit();
  if (_blk) { console.warn(`[WA-POLLER] BLOCKED (${_blk}) -- this instance does not poll WhatsApp.`); return; }
  const { userKey } = account;
  let { whatsappApiKey } = account;
  let offset     = null;
  let pollCount  = 0;
  let lastBeat   = 0;
  let errorCount = 0;
  let dupCount   = 0;
  let shortUntil = 0;   // while set, poll briefly instead of holding the request open

  if (!_bootDelayDone) {
    const remaining = BOOT_DELAY_MS - (Date.now() - PROCESS_START);
    if (remaining > 0) {
      console.log(`[WA-POLLER] Boot delay: waiting ${Math.ceil(remaining / 1000)}s before probing...`);
      await sleep(remaining);
    }
    _bootDelayDone = true;
  }

  let probeAttempt = 0;
  let firstResult  = null;
  while (activeLoops.get(userKey)) {
    probeAttempt++;
    const clean = await probeSession(whatsappApiKey, userKey);
    if (clean) {
      if (clean !== true) firstResult = clean;
      if (probeAttempt > 1) {
        console.log(`[WA-POLLER] âœ… Session cleared for ${userKey} after ${probeAttempt} probe(s) â€” starting poll loop.`);
      } else {
        console.log(`[WA-POLLER] âœ… Session clean for ${userKey} â€” starting poll loop.`);
      }
      break;
    }
    console.warn(`[WA-POLLER] ðŸ”’ Session held by old process for ${userKey} (probe ${probeAttempt}) â€” waiting ${PASSIVE_WAIT_MS / 60000} min.`);
    console.warn(`[WA-POLLER] ðŸ”Ž probe conflict â€” me: ${instanceTag()}`);
    try { POLLER_ID.reportConflict('probe conflict').then(function (ls) { ls.forEach(function (l) { console.warn(l); }); }).catch(function () {}); } catch (e) {}
    await sleep(_conflictDelay());
  }

  while (activeLoops.get(userKey)) {
    if (pollLocks.get(userKey)) { await sleep(500); continue; }
    pollLocks.set(userKey, true);
    let waitAfter = 0;
    let _wait      = 0;

    // Pick up a changed key (env var, B2 restore, or re-registration) without a restart.
    const currentKey = Manager.getAccount(userKey)?.whatsappApiKey;
    if (currentKey && currentKey !== whatsappApiKey) {
      console.log(`[WA-POLLER] ${userKey}: API key changed â€” switching to the new one.`);
      whatsappApiKey = currentKey;
      offset      = null;
      firstResult = null;
    }

    try {
      const short  = Date.now() < shortUntil;
      if (short) await sleep(4000);
      const result = firstResult || await Sender.pollMessages(whatsappApiKey, offset ?? 0, 50, short ? 1 : 25);
      if (short && errorCount) console.log(`[WA-POLLER] ${userKey}: short poll worked after ${errorCount} error(s).`);
      firstResult = null;
      pollCount++;

      if (!result?.messages?.length && Date.now() - lastBeat > 60_000) {
        lastBeat = Date.now();
        console.log(`[WA-POLLER] ${userKey}: listening (${pollCount} polls, offset ${offset ?? "none"}) â€” no new messages`);
        WA_BLOCKLIB.reset409();
      }
      if (result?.messages?.length) {
        console.log(`[WA-POLLER] ${userKey}: ${result.messages.length} update(s)`);
      }

      errorCount = 0;
      dupCount   = 0;

      if (result?.nextOffset !== undefined && result.nextOffset !== null) {
        offset = result.nextOffset;
      }

      for (const msg of (result?.messages ?? [])) {
        if (msg.fromAgent || msg.from_me || msg.isBot) continue;

        const text        = msg.text?.body || msg.message || msg.content || msg.text || "";
        const photoBase64 = msg.image?.data || msg.media?.data || msg.photo?.data || null;
        const msgId       = msg.id || msg.message_id || null;
        const replyTo     = typeof msg.from === "string" ? msg.from : null;

        if (!text && !photoBase64) {
          console.log(`[WA-POLLER] ${userKey}: skipped update with no text/photo (type: ${msg.type || "unknown"}).`);
          continue;
        }

        console.log(`[WA-POLLER] Message for ${userKey}: "${String(text).slice(0, 60)}"`);

        // FACE: a photo with an asking word starts the person-finder, and yes/no/
        // "stop watching" are answered here so the engine never sees them.
        try {
          const Face = require("./face");
          if (photoBase64 && Face.isLook(text)) {
            const looked = await Face.start({ image: photoBase64, source: "whatsapp", text, to: replyTo, apiKey: whatsappApiKey });
            await Sender.sendText(whatsappApiKey, looked.ok ? looked.message : `Could not read that photo: ${looked.reason}`, replyTo)
              .catch(e => console.error(`[FACE] send failed: ${e.message}`));
            continue;
          }
          const answered = await Face.answer({ text });
          if (answered.handled) {
            if (answered.reply) {
              await Sender.sendText(whatsappApiKey, answered.reply, replyTo)
                .catch(e => console.error(`[FACE] send failed: ${e.message}`));
            }
            continue;
          }
        } catch (e) {
          console.log(`[FACE] hook skipped: ${e.message}`);
        }

        const setup = await SetupFlow.handleSetupFlow(whatsappApiKey, text);
        if (setup.handled) {
          if (setup.reply) {
            await Sender.sendText(whatsappApiKey, setup.reply, replyTo)
              .catch(e => console.error(`[WA-POLLER] SEND FAILED (setup) for ${userKey}: ${e.message}`));
          }
          if (setup.account && userKey === "__bootstrap_owner__") {
            stopPollingForAccount(userKey);
          }
          continue;
        }

        // The bootstrap listener is keyed "__bootstrap_owner__", but the real account
        // may have been restored from B2 after boot â€” so also match by API key.
        const freshAccount = Manager.getAccount(userKey) || Manager.getAccountByApiKey(whatsappApiKey);
        if (!freshAccount) {
          console.warn(`[WA-POLLER] Dropped message for ${userKey}: no account matches this API key and setup did not handle it.`);
          continue;
        }
        if (freshAccount.userKey !== userKey) {
          console.log(`[WA-POLLER] ${userKey}: routing to account "${freshAccount.userKey}" by API key.`);
        }

        // Remember where the owner lives on WhatsApp so scheduled jobs (e.g. the revamp
        // GitHub Action) can message them. Set once; WHATSAPP_USER_ID in env overrides it.
        if (freshAccount.role === "owner" && replyTo && !freshAccount.whatsappUserId) {
          if (Manager.setUserId(freshAccount.userKey, replyTo)) {
            console.log(`[WA-POLLER] Saved owner WhatsApp id for ${freshAccount.userKey}.`);
          }
        }

        const welcome = SetupFlow.getWelcomeIfNew(freshAccount);
        if (welcome) {
          await Sender.sendText(whatsappApiKey, welcome, replyTo)
            .catch(e => console.error(`[WA-POLLER] SEND FAILED (welcome) for ${userKey}: ${e.message}`));
          Manager.touchActive(freshAccount.userKey);
        }

        try {
          const reply = await processMessage(whatsappApiKey, freshAccount, text || null, photoBase64, msgId, replyTo);
          if (reply) {
            await Sender.sendText(whatsappApiKey, reply, replyTo);
          } else {
            console.warn(`[WA-POLLER] ${userKey}: processMessage returned no reply for "${String(text).slice(0, 40)}".`);
          }
        } catch (e) {
          console.error(`[WA-POLLER] Message error for ${userKey}:`, e.message);
          await Sender.sendText(whatsappApiKey, `Something broke on my end â€” give me a moment and try again.`, replyTo).catch(() => {});
        }
      }

      waitAfter = 0;

    } catch (err) {
      errorCount++;
      const msg   = String(err?.message || "");
      const is409 = msg.includes("409") || msg.includes("1752041") || msg.toLowerCase().includes("duplicate");
      const is429 = msg.includes("429") || msg.includes("130429")  || msg.toLowerCase().includes("exceeded");

      if (/Bearer token|Authentication Error|\(401\)/i.test(msg)) {
        waitAfter = 5 * 60_000;
        _wait = waitAfter;
        console.error(`[WA-POLLER] âŒ WhatsApp REJECTED the API key for ${userKey} (ends â€¦${String(whatsappApiKey).slice(-4)}). ` +
          `Copy a fresh key from the agent's chat info in WhatsApp into WHATSAPP_OWNER_API_KEY on Render. Retrying in 5 min. ${msg}`);
        dupCount++;
        waitAfter = Math.min(PASSIVE_WAIT_MS * dupCount, 15 * 60_000);
        _wait = (/^(1|true|yes|on)$/i.test(String(process.env.WA_POLL_AGGRESSIVE || "").trim()) || dupCount <= 2)
          ? _conflictDelay()
          : waitAfter + Math.floor(Math.random() * 700);
        console.warn(`[WA-POLLER] Mid-run 409 for ${userKey} (${dupCount}) - waiting ${Math.round(_wait / 1000)}s.`);
        console.warn(`[WA-POLLER] 409 detail - me: ${instanceTag()} | key ...${String(whatsappApiKey).slice(-4)} | provider said: ${msg.slice(0, 400)}`);
        if (POLLER_ID) POLLER_ID.reportConflict(String(Date.now())).then(function (ls) { ls.forEach(function (x) { console.warn(WA_BLOCKLIB.mark(x)); }); }).catch(function (e) { console.warn("[WA-POLLER] reportConflict failed:", e.message); });
if (INSTANCE.where === "RENDER") console.warn("[WA-POLLER] ðŸ”Ž I am on Render, so the OTHER poller is elsewhere: your PC, a 2nd Render service, or an old deploy. Check dashboard.render.com for other services/instances using this WhatsApp key.");
        else console.warn("[WA-POLLER] ðŸ”Ž I am NOT on Render â€” I may be the one causing the 409 for the Render copy. Stop this process.");
      } else if (is429) {
        waitAfter  = -1;
        errorCount = 0;
        console.warn(`[WA-POLLER] 429 for ${userKey} â€” rate limited, throttled.`);
      } else {
        // Three 500s in a row: try short polls for 5 minutes and log whether they get through.
        if (errorCount >= 3 && msg.includes("(500)") && Date.now() >= shortUntil) {
          shortUntil = Date.now() + 5 * 60_000;
          console.warn(`[WA-POLLER] ${userKey}: repeated 500s, switching to short polls for 5 min.`);
        }
        waitAfter = Math.min(5_000 * Math.pow(2, errorCount - 1), 60_000);
        _wait = WA_BLOCKLIB.note409();
        waitAfter = _wait;
        if (/429/.test(String(msg))) _wait = Math.max(_wait, 5 * 60_000);
        console.warn(`[WA-POLLER] Error #${errorCount} for ${userKey}: ${msg} â€” waiting ${waitAfter / 1000}s.`);
        if (POLLER_ID) { try { const _ls = await POLLER_ID.reportConflict(String(Date.now())); _ls.forEach(function (x) { console.warn(WA_BLOCKLIB.mark(x)); }); } catch (e) {} }
        { const _why = WA_BLOCKLIB.hit({}); if (/^(superseded|waiting)/.test(String(_why))) { console.warn("[WA-POLLER] standing down: " + _why); WA_BLOCKLIB.heartbeat(_why); return; } }
        await sleep(_wait);
        _wait = 0; waitAfter = 0;
      }
    } finally {
      pollLocks.delete(userKey);
    }

    if (_wait > 0) await sleep(_wait);
    else if (waitAfter > 0) await sleep(_conflictDelay());
    else if (waitAfter === -1) await sleep(_rateLimitDelay());
  }

  console.log(`[WA-POLLER] Loop ended for ${userKey}`);
}

// â”€â”€ start / stop / boot â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
function startPollingForAccount(account) {
  const _blk = WA_BLOCKLIB.hit();
  if (_blk) { console.warn(`[WA-POLLER] BLOCKED (${_blk}) -- this instance does not poll WhatsApp.`); return; }
  const { userKey } = account;
  if (activeLoops.get(userKey)) return;
  if (!account.whatsappApiKey) {
    console.warn(`[WA-POLLER] ${userKey} has no API key â€” skipping.`);
    return;
  }
  activeLoops.set(userKey, true);
  console.log(`[WA-POLLER] â–¶ Queued ${account.name} (${userKey}) â€” will probe after boot delay.`);
  pollLoop(account).catch(e => {
    activeLoops.delete(userKey);
    console.error(`[WA-POLLER] Loop crashed for ${userKey}:`, e.message);
    setTimeout(() => {
      const refreshed = Manager.getAccount(userKey);
      if (refreshed) startPollingForAccount(refreshed);
    }, 30_000);
  });
}

function stopPollingForAccount(userKey) {
  activeLoops.delete(userKey);
}

function startAll() {
  Tools.startScheduler();
  const accounts = Manager.getAllAccounts();
  if (!accounts.length) {
    console.log("[WA-POLLER] No WhatsApp accounts registered yet. Waiting for owner first-message setup.");
    return;
  }
  for (const account of accounts) startPollingForAccount(account);
}

function onAccountAdded(userKey) {
  const account = Manager.getAccount(userKey);
  if (account) startPollingForAccount(account);
}

function onAccountRemoved(userKey) {
  stopPollingForAccount(userKey);
}

// One-shot alert when the live brain runs dry. `snap` carries the ledger's own
// numbers, so the message states the reset time instead of asking for a new key
// (a daily allowance has no new key to ask for).
async function notifyQuotaExhausted(apiKey, userKey, snap = {}, replyTo = null) {
  const day  = new Date().toISOString().slice(0, 10);
  const mark = `${userKey}:${day}`;
  if (_quotaNotified.has(mark)) return false;
  _quotaNotified.set(mark, true);

  getSession(userKey).quotaSnapshot = { ...snap, latched: true };

  const where = snap.reset_in ? ` Resets ${snap.reset_in}.` : "";
  const text  = `Gemini live quota is gone (${snap.used ?? "?"} / ~${snap.allowance ?? "?"} tokens today, estimate).${where}\n\n`
    + "Latched, so steps stop dialling it. inferway is carrying the job now, and the fallback order does not touch this key.\n\n"
    + "Reply /retry gemini once it resets, or /quota to see the count.";
  try {
    await Sender.sendText(apiKey, text, replyTo);
  } catch (e) {
    _quotaNotified.delete(mark);  // a failed send must not burn the day's one shot
    console.error(`[WA-POLLER] quota alert failed for ${userKey}: ${e.message}`);
    return false;
  }
  return true;
}

module.exports = {
  startAll,
  onAccountAdded,
  onAccountRemoved,
  startPollingForAccount,
  stopPollingForAccount,
  notifyQuotaExhausted,
};
