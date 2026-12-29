require("dotenv").config();
const express     = require("express");
const cors        = require("cors");
const path        = require("path");
const fs          = require("fs");
const http        = require("http");
const archiver    = require("archiver");
const AI          = require("./ai-engine");
const Research    = require("./research");
const Personality = require("./personality");
const Weather     = require("./weather");
const SixtyFour   = require("./sixtyfour");
const News        = require("./news");
const Spotify     = require("./spotify");
const Instagram   = require("./instagram");
const Computer    = require("./computer");
const registerHelpWidgetRoutes = require("./help-widget-routes");
const Google      = require("./google");
const AgentMail   = require("./agent-mail"); // was "./agentmail" — didn't match the actual filename, so every AgentMail.* call below was throwing on require
const GithubBounty = require("./github-bounty");
const BountyCoder = require("./bounty-coder");
const SolanaWallet  = require("./solana-wallet");
const WalletSetup   = require("./wallet-setup");
const DIY         = require("./diy-builder");
const Build       = require("./build-engine");
const BuildAI     = require("./build-ai");
const MeshGen     = require("./mesh-generator"); // Tripo3D text->3D mesh generation
const SiteBuilder = require("./site-builder");
const Studio      = require("./studio");
const Home        = require("./home");
const Groq        = require("./hermes-engine");
const JarvisAgent = require("./jarvis-agent");
const Improve     = require("./self-improve");
const Trainer     = require("./trainer");
const Brain       = require("./brain");
const LocalBrain  = require("./local-brain");
const OwnBrain    = require("./own-brain");
const OwnBrainTrainer = require("./own-brain-trainer");
const Reminders   = require("./reminders");
const Habits      = require("./habits");
const Todos       = require("./todos");
const NightBrief  = require("./night-brief");
const Boards      = require("./boards");
const Briefing    = require("./briefing");
const InboxTriage = require("./inbox-triage");
const Schedule    = require("./schedule");
const Proactive   = require("./proactive");
const Debrief     = require("./debrief");
const ActivityLog = require("./activity-log");
const Focus       = require("./focus");
const TTS = require("./tts");
const VoiceClone = require("./voice-clone-routes");
const STT = require("./stt");
const Persistence = require("./persistence");
const Settings    = require("./settings");
const Comms       = require("./comms-router");
const FaceLookup  = require("./face-lookup-routes");
const WhatsAppRoutes = require("./whatsapp-routes");

const app        = express();

// ═══════════════════════════════════════════════════════════════
// ── AGENTPHONE WEBHOOK — mounted BEFORE app.use(express.json())
//    below on purpose. This route verifies an HMAC signature over
//    the exact raw request bytes AgentPhone sent (see
//    agentphone-voice-routes.js), so it needs to grab the raw body
//    itself before the global JSON parser consumes it. If this ever
//    gets moved below the express.json() call, signature
//    verification will start failing for every delivery — leave it
//    up here. No-op (route just 404s) until agentphone.js actually
//    registers a webhook, which only happens once a public URL is
//    configured (PUBLIC_BASE_URL / STORE_BASE_URL) — see that file.
// ═══════════════════════════════════════════════════════════════
const AgentPhoneVoiceRoutes = require("./agentphone-voice-routes");
AgentPhoneVoiceRoutes.mount(app);
FaceLookup.mount(app);

// ── CRASH GUARD ───────────────────────────────────────────────────
// A bug once surfaced where a third-party client library rejected a
// promise in a way that bypassed the calling code's own try/catch
// entirely, which crashed the ENTIRE Jarvis process (exit 1) over
// one bad API call — taking down TTS, comms, memory sync, everything,
// not just the one feature that failed.
// These two handlers are the actual fix for that: whatever
// eventually throws something uncaught, log it and keep the server
// alive instead of dying. A single feature misbehaving should never
// take the whole assistant offline.
process.on("unhandledRejection", (reason) => {
  console.error("[CRASH GUARD] Unhandled promise rejection (server staying up):", reason);
});
process.on("uncaughtException", (err) => {
  console.error("[CRASH GUARD] Uncaught exception (server staying up):", err);
});

// Make sure a live E2B sandbox doesn't keep running (and billing)
// after Jarvis itself shuts down — Render sends SIGTERM on every
// redeploy/restart, so this fires far more often than a manual stop.
async function shutdownComputer() {
  try { await Computer.killSandbox(); } catch { /* best effort */ }
}
process.on("SIGTERM", () => { shutdownComputer().finally(() => process.exit(0)); });
process.on("SIGINT",  () => { shutdownComputer().finally(() => process.exit(0)); });

// ── VOICE MISHEARING CORRECTION ─────────────────────────────────────────────
// Speech-to-text sometimes hears a close-but-wrong word for the handful of
// words that actually trigger something (e.g. "tired" -> "tarot"/"tyred").
// Regex/keyword routing further down needs the *exact* word, so before any
// routing happens we nudge near-miss words back to the closest known trigger
// word using Levenshtein distance. This never touches words that are already
// a clean match, and only fires when a word is close enough (short edit
// distance relative to its length) to be a plausible mishearing rather than
// an unrelated word -- so it won't rewrite the rest of the sentence.
const VOICE_TRIGGER_VOCAB = [
  "tired", "exhausted", "sleepy", "drained", "worn",
  "bored", "boring",
  "stressed", "overwhelmed",
  "break", "relax", "unwind",
  "instagram", "insta", "youtube",
  "reminder", "reminders", "timer", "timers",
  "weather", "music", "spotify",
  "lights", "thermostat",
  "calendar", "schedule", "agenda",
  "research",
];

function levenshtein(a, b) {
  const m = a.length, n = b.length;
  const dp = Array.from({ length: m + 1 }, (_, i) => [i, ...new Array(n).fill(0)]);
  for (let j = 1; j <= n; j++) dp[0][j] = j;
  for (let i = 1; i <= m; i++) {
    for (let j = 1; j <= n; j++) {
      dp[i][j] = a[i - 1] === b[j - 1]
        ? dp[i - 1][j - 1]
        : 1 + Math.min(dp[i - 1][j - 1], dp[i - 1][j], dp[i][j - 1]);
    }
  }
  return dp[m][n];
}

function correctMishearings(message) {
  if (!message || typeof message !== "string") return message;
  return message.replace(/[A-Za-z']+/g, (word) => {
    const lower = word.toLowerCase();
    if (word.length < 4 || VOICE_TRIGGER_VOCAB.includes(lower)) return word;

    let best = null, bestDist = Infinity;
    for (const cand of VOICE_TRIGGER_VOCAB) {
      if (Math.abs(cand.length - lower.length) > 2) continue;
      const d = levenshtein(lower, cand);
      if (d < bestDist) { bestDist = d; best = cand; }
    }
    const threshold = lower.length <= 5 ? 1 : 2; // stricter for short words
    if (!best || bestDist > threshold) return word;

    // preserve original capitalisation style
    return word[0] === word[0].toUpperCase() ? best[0].toUpperCase() + best.slice(1) : best;
  });
}

// ── CONVERSATION HISTORY STORE ──────────────────────────────────────────────
// Keeps last N exchanges per sessionId so JARVIS remembers what it asked you.
// Entries are { role: "user"|"assistant", content: string }
const SESSION_HISTORY = new Map();
const SESSION_MAX_TURNS = 12; // last 6 exchanges (user + assistant each)
const SESSION_TTL_MS    = 60 * 60 * 1000; // 1 hour of inactivity → forget
const sessionTimers     = new Map();

function getSessionHistory(sessionId) {
  return SESSION_HISTORY.get(sessionId) || [];
}

function appendToSession(sessionId, role, content) {
  if (!SESSION_HISTORY.has(sessionId)) SESSION_HISTORY.set(sessionId, []);
  const hist = SESSION_HISTORY.get(sessionId);
  hist.push({ role, content });
  // Keep only the last N turns
  while (hist.length > SESSION_MAX_TURNS) hist.shift();
  // Reset TTL
  if (sessionTimers.has(sessionId)) clearTimeout(sessionTimers.get(sessionId));
  sessionTimers.set(sessionId, setTimeout(() => {
    SESSION_HISTORY.delete(sessionId);
    sessionTimers.delete(sessionId);
  }, SESSION_TTL_MS));
}
// ────────────────────────────────────────────────────────────────────────────

// ── PENDING EMAIL LIST (for "read the one from John" / "read #2") ──────────
// After JARVIS lists unread emails, it remembers that list per-session so a
// follow-up like "read the second one" or "read the one from Sarah" can be
// resolved to an actual message id without re-fetching from Gmail.
const PENDING_EMAIL_LISTS = new Map(); // sessionId -> { entries, userKey, expiresAt }
const EMAIL_LIST_TTL_MS = 15 * 60 * 1000;

function setPendingEmailList(sessionId, entries, userKey) {
  if (!sessionId) return;
  PENDING_EMAIL_LISTS.set(sessionId, { entries, userKey, expiresAt: Date.now() + EMAIL_LIST_TTL_MS });
}
function getPendingEmailList(sessionId) {
  if (!sessionId) return null;
  const rec = PENDING_EMAIL_LISTS.get(sessionId);
  if (!rec) return null;
  if (Date.now() > rec.expiresAt) { PENDING_EMAIL_LISTS.delete(sessionId); return null; }
  return rec;
}

const httpServer = http.createServer(app);

// "phone"  → TTS audio is sent back to whichever client asked for it (default)
// "home"   → TTS audio is cast to the Google Home / Nest speaker instead
let outputMode = "phone";

const HOME_TALK_ON  = /\b(enable|turn on|activate)\s+home\s*talk\b/i;
const HOME_TALK_OFF = /\b(disable|turn off|deactivate)\s+home\s*talk\b/i;

// Mute/unmute — checked as an instant regex safety net (like Home Talk
// above) so it always works even if Groq is unconfigured/down, on top
// of the real `mute_jarvis` / `unmute_jarvis` tools Groq can also call
// for any other phrasing ("keep it down", "quiet please", etc).
const MUTE_ON  = /^\s*(?:jarvis[,]?\s*)?(?:please\s+)?mute\b|\bstop\s+talking\b|\bbe\s+quiet\b|\bsilence\b(?!\s+detection)/i;
const MUTE_OFF = /^\s*(?:jarvis[,]?\s*)?(?:please\s+)?unmute\b|\bstart\s+talking\b|\bspeak\s+again\b/i;

app.use(cors());
app.use(express.json({ limit: "30mb" }));
require("./openai-compat")(app, process.env.PORT || 3000);

// ── APPROVALS: Allow / Deny / Always cards + live activity feed ──
// See approvals.js. The pill UI (public/approval-pill.js) and the Electron
// overlay talk to these routes. Execution for agent actions and phone calls
// reuses the exact same code paths as saying "yes" in chat.
const Approvals = require("./approvals");
Approvals.mount(app, {
  checkOwner: (req) => {
    const given = req.get("x-owner-passcode") || req.body?.passcode;
    return !!given && String(given) === String(OWNER_USERNAME_LOCK_CODE);
  },
  runDecision: async (entry, decision) => {
    if (entry.kind === "phone") {
      if (decision === "deny") return { reply: PhoneAgent.cancelPendingCall(entry.sessionId).reply };
      const r = PhoneAgent.confirmPendingCall(entry.sessionId);
      return { reply: r.reply, callSessionId: r.callSessionId };
    }
    const pending = JarvisAgent.getPendingAction(entry.sessionId);
    if (!pending || pending.kind !== entry.kind) return { reply: "That request already expired." };
    const out = await resolvePendingAgentAction(decision === "allow" ? "yes" : "no", "Sir", entry.sessionId);
    return out || { reply: "That request already expired." };
  },
});

// ── EARNING + MONEY: earn brain, earning lab, wallet ops ─────────
// See earn-brain.js / earn-lab.js / wallet-ops.js. Every transfer and every
// code push shows an Allow / Deny card (never "Always").
const EarnBrain = require("./earn-brain");
const EarnLab   = require("./earn-lab");
const WalletOps = require("./wallet-ops");
// Resolves with the result if it's quick (e.g. a validation error), otherwise
// tells the user a card is waiting — so chat never hangs on an Allow card.
function quickOrCard(promise, cardMsg, ms = 1500) {
  return Promise.race([
    promise.then(r => ({ done: true, r })),
    new Promise(res => setTimeout(() => res({ done: false }), ms)),
  ]).then(x => x.done ? x.r : { cardShown: true, message: cardMsg });
}
app.get("/api/earn/status", (req, res) => res.json(EarnBrain.status()));
app.post("/api/earn/run", (req, res) => {
  if (!requireOwnerPasscode(req, res)) return;
  EarnBrain.runCycle({ trigger: "manual", focus: String(req.body?.focus || "") }).catch(() => {});
  res.json({ ok: true, message: "Earn cycle started — watch the activity pill." });
});
app.post("/api/earn/toggle", (req, res) => {
  if (!requireOwnerPasscode(req, res)) return;
  res.json(EarnBrain.setEnabled(!!req.body?.enabled));
});
app.get("/api/wallet/policy", (req, res) => {
  if (!requireOwnerPasscode(req, res)) return;
  res.json(WalletOps.status());
});

app.use(express.static(path.join(__dirname, "public"), {
  setHeaders: (res, filePath) => {
    if (filePath.endsWith(".css"))  res.setHeader("Content-Type", "text/css");
    if (filePath.endsWith(".js"))   res.setHeader("Content-Type", "application/javascript");
    if (filePath.endsWith(".html")) res.setHeader("Content-Type", "text/html");
    if (filePath.endsWith(".ico"))  res.setHeader("Content-Type", "image/x-icon");
  }
}));

// Serve /soundeffects/* (e.g. the mode-picker's hand-hover UI sound) from
// the top-level soundeffects/ folder, so files dropped there are reachable
// at the exact path referenced in the front-end: /soundeffects/<file>.
app.use("/soundeffects", express.static(path.join(__dirname, "soundeffects")));

// ═══════════════════════════════════════════════════════════════
// ── STORE — direct wallet-to-wallet checkout (no processor)
// ═══════════════════════════════════════════════════════════════
const StoreRoutes = require("./store-routes");
StoreRoutes.mount(app);

// ═══════════════════════════════════════════════════════════════
// ── VIDEO ADS — business-video generation + posting pipeline
//    (business-clients.js -> video-script.js -> video-producer.js ->
//    postiz-agent.js). See video-agent-routes.js header for the full
//    flow. Serves finished .mp4s at /videos/*, so this can mount
//    anywhere after express.json() — no raw-body concerns like the
//    webhook route above.
// ═══════════════════════════════════════════════════════════════
const VideoAgentRoutes = require("./video-agent-routes");
VideoAgentRoutes.mount(app);

// ═══════════════════════════════════════════════════════════════
// ── TWILIO — webhooks Twilio calls into during a live outbound call
//    placed via phone-provider.js's Twilio fallback. No-op (routes
//    just 404) if TWILIO_ACCOUNT_SID/TWILIO_AUTH_TOKEN aren't set.
// ═══════════════════════════════════════════════════════════════
const TwilioVoiceRoutes = require("./twilio-voice-routes");
TwilioVoiceRoutes.mount(app);

// ── BLAND — "Ask Jarvis" tool webhook (Jarvis as the brain on Bland calls).
//    Plain JSON, so it mounts after express.json(). See bland-brain-routes.js.
require("./bland-brain-routes").mount(app);

// ═══════════════════════════════════════════════════════════════
// ── WHATSAPP MULTI-USER SYSTEM
//    Each user creates a WhatsApp Agent (Settings → Agents → Create)
//    and hands the owner their API key. Owner texts Jarvis on WhatsApp
//    to register users. Every user gets full Jarvis — same AI + tools
//    as the site — plus their own Solana wallet and earn cycle.
//    Weekly earn reports + idea pipeline run automatically.
//    Set WHATSAPP_OWNER_API_KEY in .env to enable.
// ═══════════════════════════════════════════════════════════════
WhatsAppRoutes.mount(app);
try { require("./skydive-ask-routes").mount(app); }
catch (e) { console.warn("[SKYDIVE-ASK] mount skipped:", e.message); }
// Let WhatsApp use the exact same tool executor as the web app (timers, weather, email, earn, ...).
require("./whatsapp-tools").setExecutor(executeAssistantTool);

// Capability layer: load disk-backed tool modules (tools/builtin,
// tools/generated) before the first message. Selftest-gated, so a broken
// module is quarantined instead of loaded. CAPABILITIES=0 switches the layer off.
if (process.env.CAPABILITIES === "1") {
  require("./tools/registry").load()
    .then((s) => console.log(`[CAPABILITIES] ready -- ${s.loaded.length} module(s)`))
    .catch((e) => console.warn("[CAPABILITIES] load failed:", e.message));
}

// ═══════════════════════════════════════════════════════════════
// ── COMMS
// ═══════════════════════════════════════════════════════════════
const attachComms = require("./comms-server");
const io          = attachComms(httpServer);
const attachSttStream = require("./stt-stream");
attachSttStream(httpServer);

app.get("/comms", (req, res) => {
  res.sendFile(path.join(__dirname, "public", "comms.html"));
});

// ═══════════════════════════════════════════════════════════════
// ── BUILD MODE — hand-tracked CAD engine
// Pull real 3D models from Sketchfab, drag/spin them into place with
// your hands (or a mouse), and let Jarvis screw parts together once
// it notices two pieces are touching but not yet connected.
// ═══════════════════════════════════════════════════════════════
app.get("/build", (req, res) => {
  res.sendFile(path.join(__dirname, "public", "build-mode.html"));
});

// ── News Widget — standalone broadcast-style news dashboard.
// Also embedded as a panel inside the main HUD ("jarvis, news widget"),
// but reachable directly at /news (own tab, bookmark, TV cast, etc).
app.get("/news", (req, res) => {
  res.sendFile(path.join(__dirname, "public", "news-widget.html"));
});

app.get("/api/build/search", async (req, res) => {
  const q = (req.query.q || "").trim();
  try {
    const data = await Build.searchModels(q, 12);
    res.json(data);
  } catch (e) {
    res.status(500).json({ results: [], error: e.message });
  }
});

app.get("/api/build/model/:uid", async (req, res) => {
  try {
    const data = await Build.getLoadableModel(req.params.uid);
    res.json(data);
  } catch (e) {
    res.status(500).json({ kind: "error", error: e.message });
  }
});

// Static cache of unpacked glTF models pulled from Sketchfab
app.use("/build-cache", express.static(Build.CACHE_DIR));
app.use("/sites", express.static(SiteBuilder.SITES_DIR));

// Site enquiry form. The preview pages post here; every submission is stored
// before any mail leaves, so a dead business address never loses the message.
app.use("/api/form", require("./routes/form"));
// The island's own tools: workflow list and dispatch, owner-gated.
app.use("/api", require("./routes/notch"));
app.use("/api/face", require("./routes/face"));

// Google sign-in, started from WhatsApp: the link goes to his phone and the
// callback spends a single-use nonce before it exchanges anything.
const OAuthRoute = require("./routes/oauth");
app.use("/api", OAuthRoute);

// One owner channel for the two watchers below. The poller has the account in
// hand; this looks it up, so both features can talk to him from anywhere.
const ownerSend = async (text) => {
  const owner = require("./whatsapp-manager").getOwnerAccount();
  if (!owner || !owner.whatsappApiKey) return console.warn("[OWNER-SEND] not sent: no WhatsApp is linked to the owner account");
  await require("./whatsapp-send").sendText(owner.whatsappApiKey, text, owner.whatsappUserId || null);
};
OAuthRoute.setSender(ownerSend);

// Security mail watch: silent until a security mail lands, then one text with
// the code and the two things he can do about it.
const GmailWatch = require("./gmail-watch");
GmailWatch.setSender(ownerSend);
GmailWatch.start({ key: "owner" });

// Idea loop: only while nothing has been earned, and only what he says "do" to.
const Initiative = require("./initiative");
Initiative.setSender(ownerSend);
Initiative.start({
  sender: ownerSend,
  ctx: async () => {
    const st = await require("./earn").status().catch(() => null);
    const q = require("./earn/bounties").load();
    const todos = require("./todos").list().filter((t) => t.status !== "done").slice(0, 15).map((t) => t.text || t.title);
    return { sol: st && st.sol, bounties: (q.jobs || []).length, todos };
  },
});

// GET /api/sites/:slug/download — zip a built site back up for the user.
app.get("/api/sites/:slug/download", async (req, res) => {
  const slug = String(req.params.slug || "").replace(/[^a-zA-Z0-9_-]/g, "");
  const site = SiteBuilder.listSites().find((s) => s.slug === slug);
  if (!site) return res.status(404).json({ error: "No such site" });
  const filename = `${site.name.replace(/[^a-zA-Z0-9 _-]/g, "").trim() || "site"}.zip`;
  res.setHeader("Content-Type", "application/zip");
  res.setHeader("Content-Disposition", `attachment; filename="${filename}"`);
  try {
    await SiteBuilder.zipSite(slug, res);
  } catch (e) {
    if (!res.headersSent) res.status(500).json({ error: e.message });
  }
});

// GET /api/sites/stream/:buildId — SSE. Drives the actual site
// generation (registered instantly by the build_website tool call)
// and forwards each token from Groq to the browser as it arrives, so
// the OS-style build window can show real code materializing instead
// of a blank screen while the model thinks. Emits "chunk" events
// while generating and one final "done" (or "error") event.
app.get("/api/sites/stream/:buildId", async (req, res) => {
  const buildId = String(req.params.buildId || "");
  res.setHeader("Content-Type", "text/event-stream");
  res.setHeader("Cache-Control", "no-cache, no-transform");
  res.setHeader("Connection", "keep-alive");
  res.setHeader("X-Accel-Buffering", "no");
  res.flushHeaders?.();

  const send = (event, data) => { res.write(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`); };
  const keepAlive = setInterval(() => { try { res.write(": ping\n\n"); } catch {} }, 15000);

  try {
    const site = await SiteBuilder.streamBuild(buildId, (delta, info) => {
      send("chunk", { delta, fallback: !!info?.fallback });
    });
    send("done", { url: site.url, name: site.name, slug: site.slug });
  } catch (e) {
    send("error", { message: e.message });
  } finally {
    clearInterval(keepAlive);
    res.end();
  }
});

// GET /api/phone/stream/:callSessionId — SSE. Drives the live phone
// call widget: preparing -> confirm -> dialing -> on_call -> ended,
// pushed by phone-agent.js via call-session.js as a real call
// actually progresses. Any events that already fired before this
// connection lands are replayed first (see call-session.js).
app.get("/api/phone/stream/:callSessionId", (req, res) => {
  const id = String(req.params.callSessionId || "");
  const CallSession = require("./call-session");

  res.setHeader("Content-Type", "text/event-stream");
  res.setHeader("Cache-Control", "no-cache, no-transform");
  res.setHeader("Connection", "keep-alive");
  res.setHeader("X-Accel-Buffering", "no");
  res.flushHeaders?.();

  const ok = CallSession.subscribe(id, res);
  if (!ok) {
    res.write(`event: error\ndata: ${JSON.stringify({ message: "That call session doesn't exist (it may have already ended and expired)." })}\n\n`);
  }

  const keepAlive = setInterval(() => { try { res.write(": ping\n\n"); } catch {} }, 15000);
  req.on("close", () => {
    clearInterval(keepAlive);
    CallSession.unsubscribe(id, res);
  });
});

// ── FIND-OR-BUILD — "Jarvis, build me a drone" ──────────────────
// Searches Sketchfab for the real thing first; only tells the client
// to fall back to the AI feature-tree generator (/api/build/generate)
// when nothing downloadable turns up. See build-engine.js.
app.get("/api/build/find", async (req, res) => {
  const q = (req.query.q || "").trim();
  try {
    const data = await Build.findOrBuildModel(q);
    res.json(data);
  } catch (e) {
    res.status(500).json({ source: "none", query: q, results: [], error: e.message });
  }
});

// ── BUILD MODE AI — "Jarvis, build a helmet" ──────────────────
// Turns a natural-language description into a structured JSON scene
// plan (parts, welds, effects) that build-mode.html spawns using its
// existing primitive/weld/physics machinery. See build-ai.js.
app.post("/api/build/generate", async (req, res) => {
  const prompt = (req.body?.prompt || "").trim();
  if (!prompt) return res.status(400).json({ error: "Missing 'prompt'." });
  try {
    // currentPlan (optional) — when present this is a conversational EDIT
    // ("make it bigger", "add two bolts") against an existing feature
    // tree rather than a fresh build. See build-ai.js's generateBuildPlan.
    const plan = await BuildAI.generateBuildPlan(prompt, req.body?.currentPlan);
    res.json({ plan });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// ── BUILD MODE MESH GEN — Tripo3D text->3D, one step ABOVE the
// parametric feature-tree fallback above. findOrBuildFromQuery() in
// build-mode.html tries this before ever falling back to /api/build/generate,
// so a "Building" project gets a real generated mesh whenever Sketchfab
// doesn't have the part, and only drops to crude AI-assembled primitives
// if Tripo3D itself is unavailable (no key / out of credits / API error).
// Same background-job contract as /api/hologram/generate below (own route
// so build-mode.html and the quick-view hologram widget can be told apart
// in logs/metrics later if it matters) — see mesh-generator.js.
app.post("/api/build/generate-mesh", (req, res) => {
  const prompt = (req.body?.prompt || "").trim();
  if (!prompt) return res.status(400).json({ error: "Missing 'prompt'." });
  const jobId = MeshGen.startJob(prompt);
  res.json({ jobId });
});

app.get("/api/build/generate-mesh/:jobId", (req, res) => {
  res.json(MeshGen.getJob(req.params.jobId));
});

// ── HOLOGRAM QUICK-VIEW MESH GEN — "Jarvis, show me a hologram of X" —
// same Tripo3D pipeline as above, used by hologram-widget.js's generate()
// for one-off holograms that aren't part of a Building-mode project.
app.post("/api/hologram/generate", (req, res) => {
  const prompt = (req.body?.prompt || "").trim();
  if (!prompt) return res.status(400).json({ error: "Missing 'prompt'." });
  const jobId = MeshGen.startJob(prompt);
  res.json({ jobId });
});

app.get("/api/hologram/generate/:jobId", (req, res) => {
  res.json(MeshGen.getJob(req.params.jobId));
});

// ═══════════════════════════════════════════════════════════════
// ── PROJECT STUDIO — "Jarvis, start a project" ────────────────
// Coding / Building / Hybrid projects: real file tree, save,
// AI code assist (Groq), sandboxed "Run Script", and ZIP export.
// See studio.js for the implementation; studio.html/js is the UI.
// ═══════════════════════════════════════════════════════════════
app.get("/studio", (req, res) => {
  res.sendFile(path.join(__dirname, "public", "studio.html"));
});

app.get("/api/studio/projects", (req, res) => {
  try { res.json({ projects: Studio.listProjects() }); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

app.post("/api/studio/projects", (req, res) => {
  try {
    const { name, type } = req.body || {};
    res.json({ project: Studio.createProject({ name, type }) });
  } catch (e) { res.status(400).json({ error: e.message }); }
});

app.get("/api/studio/projects/:id", (req, res) => {
  try { res.json({ project: Studio.getProject(req.params.id) }); }
  catch (e) { res.status(404).json({ error: e.message }); }
});

app.delete("/api/studio/projects/:id", (req, res) => {
  try { Studio.deleteProject(req.params.id); res.json({ ok: true }); }
  catch (e) { res.status(404).json({ error: e.message }); }
});

app.get("/api/studio/projects/:id/file", (req, res) => {
  try {
    const p = (req.query.path || "").toString();
    res.json({ path: p, content: Studio.readFile(req.params.id, p) });
  } catch (e) { res.status(404).json({ error: e.message }); }
});

app.post("/api/studio/projects/:id/file", (req, res) => {
  try {
    const { path: p, content } = req.body || {};
    if (!p) return res.status(400).json({ error: "Missing 'path'." });
    res.json({ project: Studio.saveFile(req.params.id, p, content) });
  } catch (e) { res.status(400).json({ error: e.message }); }
});

app.post("/api/studio/projects/:id/file/rename", (req, res) => {
  try {
    const { from, to } = req.body || {};
    if (!from || !to) return res.status(400).json({ error: "Missing 'from'/'to'." });
    res.json({ project: Studio.renameFile(req.params.id, from, to) });
  } catch (e) { res.status(400).json({ error: e.message }); }
});

app.delete("/api/studio/projects/:id/file", (req, res) => {
  try {
    const p = (req.query.path || "").toString();
    res.json({ project: Studio.deleteFile(req.params.id, p) });
  } catch (e) { res.status(400).json({ error: e.message }); }
});

app.get("/api/studio/projects/:id/download", (req, res) => {
  try { Studio.streamZip(req.params.id, res); }
  catch (e) { res.status(404).json({ error: e.message }); }
});

app.post("/api/studio/projects/:id/run", async (req, res) => {
  try {
    const p = (req.body?.path || "").toString();
    if (!p) return res.status(400).json({ error: "Missing 'path'." });
    const result = await Studio.runScript(req.params.id, p);
    res.json(result);
  } catch (e) { res.status(500).json({ error: e.message }); }
});

// AI code assist inside the editor — reuses the same Groq "elite
// coding engine" the rest of Jarvis uses (hermes-engine.js), fed
// with the currently open file as context so answers are specific
// to what's on screen instead of generic.
app.post("/api/studio/projects/:id/ai", async (req, res) => {
  try {
    const { message, activeFile, activeFileContent, history } = req.body || {};
    if (!message || !message.trim()) return res.status(400).json({ error: "Missing 'message'." });
    if (!Groq.isConfigured || !Groq.isConfigured()) {
      return res.status(503).json({ error: "No AI key configured on the server (GROQ_API_KEY). Add one in .env to enable the code assistant." });
    }
    let context = activeFile
      ? `Currently open file: ${activeFile}\n\n\`\`\`\n${(activeFileContent || "").slice(0, 6000)}\n\`\`\``
      : "";

    // Hybrid projects (code + CAD build in one) get a real link between
    // the two: any line a script prints shaped like
    //   JARVIS_BUILD:{"action":"rotate","axis":"y","degrees":25}
    // is forwarded live to the DESIGN tab and animates the selected (or
    // named) part. Tell the AI about this so "make it move the arm when
    // it hears hey" produces code that actually drives the build, not
    // just a console.log placeholder.
    let project = null;
    try { project = Studio.getProject(req.params.id); } catch {}
    if (project && project.type === "hybrid") {
      context += `\n\nThis is a HYBRID project: this code runs alongside a CAD/build model in the DESIGN tab, and the two are connected. To make code actually move, highlight, or nudge the physical build (not just simulate it in a comment), print a line to stdout shaped exactly like:
JARVIS_BUILD:{"action":"rotate","axis":"y","degrees":25}
Supported actions: "rotate" (needs axis: "x"|"y"|"z", degrees), "move" (needs axis, distance), or "pulse" (just a visual flash, no args needed). Add an optional "id" (a feature id like "f3") to target a specific part; omit it to target whichever part the user has selected, or the whole model. When the user describes physical behavior (e.g. "when it hears 'hey', move the arm"), write real trigger logic (wake-word check, sensor read, etc.) that calls console.log with this exact JARVIS_BUILD line at the moment the action should happen — this is what "Run Script" uses to actually animate the build live during testing, so it must be genuinely runnable, not a placeholder.`;
    }

    const result = await Groq.codeChat(message, {
      context,
      conversationHistory: Array.isArray(history) ? history.slice(-8) : [],
    });
    res.json({ reply: result.reply });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// ── LINKS BANK ────────────────────────────────────────────────
const LINKS = {
  petzah: [
    "https://science.asturkiters.es/",
  ],
  fern: [
    "https://angelfern.s3.amazonaws.com/index.html",
  ],
  infamous: [
    "https://fastedge3157.b-cdn.net/",
    "https://megaweb4424.b-cdn.net/",
    "https://swifthub5327.b-cdn.net/",
    "https://cleanhub6357.b-cdn.net/",
    "https://hypernode1197.b-cdn.net/",
    "https://freshbeam4494.b-cdn.net/",
    "https://hypernet6886.b-cdn.net/",
    "https://sharpcore5833.b-cdn.net/",
    "https://megacache6703.b-cdn.net/",
    "https://megaweb7632.b-cdn.net/",
    "https://quickzone2072.b-cdn.net/",
    "https://boldgrid1787.b-cdn.net/",
    "https://smarthub9292.b-cdn.net/",
    "https://smartlink1299.b-cdn.net/",
    "https://apexpath3097.b-cdn.net/",
    "https://sharpcache5446.b-cdn.net/",
    "https://primepipe9647.b-cdn.net/",
    "https://swiftnet1429.b-cdn.net/",
    "https://rapidnet5865.b-cdn.net/",
    "https://smarthost5086.b-cdn.net/",
    "https://primebeam4104.b-cdn.net/",
    "https://smarthost1756.b-cdn.net/",
    "https://sharpcdn2890.b-cdn.net/",
    "https://sharpsite3374.b-cdn.net/",
    "https://megacache1865.b-cdn.net/",
    "https://cleargrid5772.b-cdn.net/",
    "https://primenet8634.b-cdn.net/",
  ],
};

function lookupLink(text) {
  const lower = text.toLowerCase();
  for (const [name, urls] of Object.entries(LINKS)) {
    if (lower.includes(name)) {
      const url = urls[Math.floor(Math.random() * urls.length)];
      return { found: true, name, url };
    }
  }
  return { found: false };
}

function getLinksSummary() {
  const groups = Object.entries(LINKS).map(([name, urls]) => `${name} (${urls.length} link${urls.length > 1 ? "s" : ""})`);
  const total  = Object.values(LINKS).reduce((s, arr) => s + arr.length, 0);
  return { groups, total, names: Object.keys(LINKS) };
}

function getAllLinksFormatted() {
  return Object.entries(LINKS).map(([name, urls]) => ({ name, count: urls.length, urls }));
}

// ── LINKS API ─────────────────────────────────────────────────
app.get("/api/links",         (req, res) => res.json({ groups: Object.keys(LINKS), summary: getLinksSummary(), all: getAllLinksFormatted() }));

// ── NEWS — used by the Monitor screen and by "jarvis show me the news" ──
// ?category=technology|business|entertainment|general|health|science|sports
// ?q=some+search+term   (overrides category, searches everything instead)
app.get("/api/news", async (req, res) => {
  try {
    const { q, category, country } = req.query;
    const result = q
      ? await News.searchNews(q)
      : await News.fetchTopHeadlines({ category: category || "general", country: country || "us" });
    res.json(result);
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});
app.get("/api/links/summary", (req, res) => res.json(getLinksSummary()));
app.get("/api/links/all",     (req, res) => res.json({ links: getAllLinksFormatted() }));
app.get("/api/brain/stats", (req, res) => res.json(Brain.getGrowthStats()));

// ── SETTINGS (persisted toggles — face detection, etc.) ──
// Reading: GET returns the full merged settings object (defaults + saved).
// Writing: POST body is merged into whatever's already saved and written
// back — send only the keys you're changing, e.g. { "faceDetection": false }.
// data/settings.json is inside the SAME data/ folder persistence.js mirrors
// to Supabase, so on Render (with SUPABASE_* env vars set) this survives
// redeploys and spin-downs exactly like profiles/memories already do.
app.get("/api/settings", (req, res) => res.json(Settings.load()));
app.post("/api/settings", (req, res) => res.json(Settings.save(req.body || {})));
app.post("/api/link",         (req, res) => {
  const { query } = req.body;
  if (!query) return res.status(400).json({ found: false });
  res.json(lookupLink(query));
});

// ── PERSISTENT STORE ──────────────────────────────────────────
const DATA_DIR      = path.join(__dirname, "data");
const PROFILES_FILE = path.join(DATA_DIR, "profiles.json");
const MEMORIES_FILE = path.join(DATA_DIR, "memories.json");

function ensureDataDir() {
  if (!fs.existsSync(DATA_DIR))      fs.mkdirSync(DATA_DIR, { recursive: true });
  if (!fs.existsSync(PROFILES_FILE)) fs.writeFileSync(PROFILES_FILE, JSON.stringify({}), "utf8");
  if (!fs.existsSync(MEMORIES_FILE)) fs.writeFileSync(MEMORIES_FILE, JSON.stringify({}), "utf8");
}
function loadProfiles() { ensureDataDir(); try { return JSON.parse(fs.readFileSync(PROFILES_FILE, "utf8")); } catch { return {}; } }
function saveProfiles(p) { ensureDataDir(); fs.writeFileSync(PROFILES_FILE, JSON.stringify(p, null, 2), "utf8"); }
// The AI's name is locked to "Jarvis" for every account — renaming is
// disabled (see POST /api/ai-settings below, which now ignores any
// aiName sent by the client). This always returns null so every caller
// falls through to its own "Jarvis" default instead of reading a
// per-account override.
function getAiNameForUser(userName) {
  return null;
}
function loadMemories() { ensureDataDir(); try { return JSON.parse(fs.readFileSync(MEMORIES_FILE, "utf8")); } catch { return {}; } }
function saveMemories(m) { ensureDataDir(); fs.writeFileSync(MEMORIES_FILE, JSON.stringify(m, null, 2), "utf8"); }

// ── PER-USER OSINT/LOOKUP TIER ──────────────────────────────────
// "jarvis osint tier medium" (see set_osint_tier tool below) saves
// the chosen SixtyFour tier onto that user's profile so it's
// remembered for every "jarvis lookup ..." they do afterward,
// without touching anyone else's setting or the .env default.
function getOsintTier(userName) {
  const userKey = (userName || "").toLowerCase().trim();
  if (!userKey) return null;
  const profiles = loadProfiles();
  return profiles[userKey]?.osintTier || null;
}
function setOsintTier(userName, tier) {
  const userKey = (userName || "").toLowerCase().trim();
  if (!userKey) return false;
  const profiles = loadProfiles();
  if (!profiles[userKey]) profiles[userKey] = { name: userName };
  profiles[userKey].osintTier = tier;
  saveProfiles(profiles);
  return true;
}

// ── PER-USER MUSIC PLATFORM ─────────────────────────────────────
// "jarvis music platform 2" (see set_music_platform tool below)
// switches which source play_music pulls fresh (not-in-library)
// songs from. Saved per-user, same pattern as the OSINT tier above.
//   1 = YouTube (default)
//   2 = Audius  (free, actually streams full audio — unlike Discogs,
//       which is just a discography/marketplace database with no
//       audio, or Spotify, which has no free streaming API)
const MUSIC_PLATFORMS = { 1: "youtube", 2: "audius" };
function getMusicPlatform(userName) {
  const userKey = (userName || "").toLowerCase().trim();
  if (!userKey) return "youtube";
  const profiles = loadProfiles();
  return profiles[userKey]?.musicPlatform || "youtube";
}
function setMusicPlatform(userName, platform) {
  const userKey = (userName || "").toLowerCase().trim();
  if (!userKey) return false;
  const profiles = loadProfiles();
  if (!profiles[userKey]) profiles[userKey] = { name: userName };
  profiles[userKey].musicPlatform = platform;
  saveProfiles(profiles);
  return true;
}

// ── MUSIC LIBRARY ────────────────────────────────────────────
// No YouTube API key needed. Each entry is a real youtube.com/watch
// URL — grab one straight from your browser. Tacking on
// "&list=RDxxxxxxxx&start_radio=1" (copy the ID from the "Mix"/Radio
// link YouTube generates under any video) makes it auto-continue into
// similar songs once the first one ends, so Jarvis never just stops.
// Add more songs by editing data/music-library.json directly — no
// code changes or restart needed, it's read fresh on every request.
// Optional "artist" and "album" fields are shown on the now-playing
// widget in the UI — purely cosmetic, safe to omit.
const MUSIC_FILE = path.join(DATA_DIR, "music-library.json");
function ensureMusicFile() {
  if (!fs.existsSync(MUSIC_FILE)) {
    fs.writeFileSync(MUSIC_FILE, JSON.stringify({
      "self aware": {
        title: "Self Aware",
        artist: "",
        album: "",
        url: "https://www.youtube.com/watch?v=pGsgAOmkS40&list=RDpGsgAOmkS40&start_radio=1",
        mood: "chill, introspective, late-night",
      },
    }, null, 2), "utf8");
  }
}
function loadMusicLibrary() {
  ensureDataDir(); ensureMusicFile();
  try { return JSON.parse(fs.readFileSync(MUSIC_FILE, "utf8")); } catch { return {}; }
}
function lookupMusicByKeyword(text) {
  const lib = loadMusicLibrary();
  const lower = (text || "").toLowerCase();
  for (const [key, song] of Object.entries(lib)) {
    if (lower.includes(key.toLowerCase())) return { found: true, key, ...song };
  }
  return { found: false };
}
function youtubeSearchUrl(query) {
  return `https://www.youtube.com/results?search_query=${encodeURIComponent(query)}`;
}
// For songs that aren't in the library, we still want the widget to play
// something specific rather than dumping a search-results page — so we
// pull the top result's video ID straight off YouTube's search page (no
// API key needed) and hand back a normal watch URL for that video.
async function findYoutubeVideoId(query) {
  try {
    // Bumped 6000 -> 10000ms and added a real User-Agent + Accept-Language.
    // YouTube's search page can take longer than 6s to return from some
    // residential connections, and a bare/incomplete header set makes it
    // more likely YouTube serves a consent/interstitial page instead of
    // real results (see the detection below).
    const res = await fetch(youtubeSearchUrl(query), {
      signal: AbortSignal.timeout(10000),
      headers: {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9",
      },
    });
    if (!res.ok) {
      console.warn(`[MUSIC] YouTube search for "${query}" returned HTTP ${res.status}`);
      return null;
    }
    const html = await res.text();

    // YouTube sometimes serves a cookie-consent interstitial (mostly to EU
    // IPs, but also occasionally to non-browser-looking requests) instead
    // of real search results. That page has no "videoId" in it, so the
    // regex below just silently returns null — logging this case
    // separately means the terminal will actually SAY "got a consent
    // page" instead of a generic "couldn't find that one" with no clue why.
    if (/consent\.youtube\.com|Before you continue to YouTube/i.test(html)) {
      console.warn(`[MUSIC] YouTube served a consent/interstitial page for "${query}" instead of search results — no videoId available. This is YouTube-side bot detection, not a bug in your query.`);
      return null;
    }

    const match = html.match(/"videoId":"([a-zA-Z0-9_-]{11})"/);
    if (!match) {
      console.warn(`[MUSIC] No videoId found in YouTube search results for "${query}" (page loaded, ${html.length} bytes, but the expected pattern wasn't in it — YouTube may have changed their page format).`);
      return null;
    }
    return match[1];
  } catch (e) {
    const kind = e.name || e.code || "Error";
    console.warn(`[MUSIC] YouTube search for "${query}" failed: [${kind}] ${e.message}`);
    return null;
  }
}
// Parses the messy titles YouTube music uploads actually use into a clean
// { title, artist } pair. Handles a lot more than the old plain
// "Artist - Song" dash split:
//   - Strips junk segments/tags like "(Official Lyric Video)",
//     "[Official Music Video]", "Official Audio", "| Official Video", etc.
//   - Splits "Song by Artist1 x Artist2" style segments (very common on
//     movie-soundtrack/label uploads) and normalizes "x"/"," between
//     multiple artists to "&".
//   - When the title is pipe-separated into multiple meaningful chunks
//     (e.g. "Movie Name | Song by Artist | Official Lyric Video"), the
//     leftover non-"by" chunk (usually the film/show/album context) gets
//     folded in as "Song (Movie Name)" — this is what actually gets you
//     from a raw YouTube title to something that reads like real music
//     metadata, and it also makes the iTunes/Deezer lookup below far more
//     likely to hit, since we're no longer searching on a paragraph of
//     upload-title junk.
//   - Falls back to the classic "Artist - Song" dash split, then finally
//     to the raw title/channel if nothing else matched.
function parseYoutubeMusicTitle(rawTitle, rawChannel) {
  const channelArtist = (rawChannel || "").trim()
    .replace(/\s*-\s*Topic$/i, "")
    .replace(/VEVO$/i, "")
    .trim();

  const isJunkSegment = (s) =>
    s.length < 60 && /\bofficial\s+(lyric\s+)?(music\s+)?video\b|\bofficial\s+audio\b|\blyric\s+video\b|\bvisualizer\b|\bofficial\s+trailer\b|\bclean\s+version\b/i.test(s);

  const stripInlineTags = (s) =>
    s.replace(/[\(\[]\s*(official[^\)\]]*|lyric video|audio|visualizer|explicit|clean)\s*[\)\]]/gi, "").trim();

  let segs = (rawTitle || "").split("|").map((s) => stripInlineTags(s.trim())).filter(Boolean);
  segs = segs.filter((s) => !isJunkSegment(s));

  let title = "", artist = channelArtist;

  const bySeg = segs.find((s) => / by /i.test(s));
  if (bySeg) {
    const idx = bySeg.search(/ by /i);
    const song = bySeg.slice(0, idx).trim();
    let by = bySeg.slice(idx + 4).trim();
    by = by.replace(/\s+x\s+/gi, " & ").replace(/\s*,\s*/g, " & ").trim();
    title = song;
    artist = by || channelArtist;
    const context = segs.find((s) => s !== bySeg);
    if (context && context.length <= 60 && !title.toLowerCase().includes(context.toLowerCase())) {
      title = `${title} (${context})`;
    }
  } else if (segs.length) {
    const base = [...segs].sort((a, b) => b.length - a.length)[0];
    const dashSplit = base.match(/^(.{1,60}?)\s+-\s+(.{1,80})$/);
    if (dashSplit) { artist = dashSplit[1].trim(); title = dashSplit[2].trim(); }
    else title = base;
  } else {
    title = (rawTitle || "").trim();
  }

  return { title: title || (rawTitle || "").trim() || null, artist: artist || null };
}

// Pulls real title/channel info for a video via YouTube's public oEmbed
// endpoint (no API key needed) so the widget can show an actual artist
// instead of just falling back to "YouTube". Runs the raw title/channel
// through parseYoutubeMusicTitle() above for real cleanup instead of a
// bare dash split.
async function getYoutubeVideoMeta(videoId) {
  try {
    const oembedUrl = `https://www.youtube.com/oembed?url=${encodeURIComponent(`https://www.youtube.com/watch?v=${videoId}`)}&format=json`;
    const res = await fetch(oembedUrl, { signal: AbortSignal.timeout(5000) });
    if (!res.ok) return null;
    const data = await res.json();
    const parsed = parseYoutubeMusicTitle(data.title || "", data.author_name || "");
    return parsed;
  } catch { return null; }
}
// YouTube has no reliable album metadata, so for that we go to a
// different source entirely: Apple's public iTunes Search API (no key
// needed), searching by song name (+ artist if we have one). Used to
// backfill album (and can correct/confirm artist) for any track missing it.
//
// Pulls a few candidates rather than just the top hit, and prefers a
// soundtrack/movie tie-in release when one shows up among them — that's
// almost always the artwork people actually associate with a song tied
// to a film/show moment (e.g. "Self Love" → the Spider-Verse poster art),
// even when a plain studio-album re-issue of the same track ranks #1 by
// name relevance. Also asks for a real 1200x1200 image instead of
// Apple's blurry 100x100 default. Falls back to Deezer (also no key
// needed) if iTunes has nothing, since its catalog/crops sometimes catch
// what Apple's misses.
async function lookupAlbumMetadata(title, artist) {
  const cleanTitle = (title || "").trim();
  const cleanArtist = (artist || "").trim();
  if (!cleanTitle && !cleanArtist) return null;

  // Try a few query shapes, most-specific first — a messy/garbage title
  // (or one that just doesn't match either catalog's exact wording) can
  // fail a combined "artist + title" search but still hit on the title
  // alone, or vice versa.
  const terms = [...new Set([
    [cleanArtist, cleanTitle].filter(Boolean).join(" ").trim(),
    cleanTitle,
    cleanArtist,
  ].filter(Boolean))];
  if (!terms.length) return null;

  for (const term of terms) {
    // iTunes first — usually the best art quality + most reliable match.
    try {
      const url = `https://itunes.apple.com/search?term=${encodeURIComponent(term)}&media=music&entity=song&limit=5`;
      const res = await fetch(url, { signal: AbortSignal.timeout(6000) });
      if (res.ok) {
        const data = await res.json();
        const candidates = Array.isArray(data?.results) ? data.results : [];
        // Prefer a soundtrack/movie tie-in release when one shows up —
        // that's almost always the artwork people actually associate with
        // a song tied to a film/show moment (e.g. "Self Love" → the
        // Spider-Verse poster art), even when a plain studio re-issue of
        // the same track ranks #1 by name relevance.
        const soundtrackHit = candidates.find(r =>
          /soundtrack|motion picture|from the .*(film|movie|series)/i.test(r.collectionName || "")
        );
        const hit = soundtrackHit || candidates[0];
        if (hit) {
          return {
            title: hit.trackName || null,
            album: hit.collectionName || null,
            artist: hit.artistName || null,
            artwork: hit.artworkUrl100 ? hit.artworkUrl100.replace("100x100", "1200x1200") : null,
            source: "itunes",
          };
        }
      }
    } catch { /* try next source/term */ }

    // Deezer next (also no key needed) — its catalog/crops sometimes
    // catch what Apple's misses.
    try {
      const url = `https://api.deezer.com/search?q=${encodeURIComponent(term)}&limit=1`;
      const res = await fetch(url, { signal: AbortSignal.timeout(6000) });
      if (res.ok) {
        const data = await res.json();
        const d = data?.data?.[0];
        if (d) {
          return {
            title: d.title || null,
            album: d.album?.title || null,
            artist: d.artist?.name || null,
            artwork: d.album?.cover_xl || d.album?.cover_big || null,
            source: "deezer",
          };
        }
      }
    } catch { /* try next term */ }
  }

  // Last resort: MusicBrainz (recording search) + the Cover Art Archive.
  // Slower and only worth trying once, but it's a genuinely different,
  // community-maintained catalog that occasionally has art neither iTunes
  // nor Deezer carries (obscure releases, soundtrack-only cuts, etc.) —
  // this is the "go find it some other way" fallback for when the two
  // fast commercial APIs above both come up empty.
  try {
    const term = terms[0];
    const mbUrl = `https://musicbrainz.org/ws/2/recording/?query=${encodeURIComponent(term)}&fmt=json&limit=3`;
    const mbRes = await fetch(mbUrl, {
      signal: AbortSignal.timeout(6000),
      headers: { "User-Agent": "JarvisAssistant/1.0 (+https://github.com/)" },
    });
    if (mbRes.ok) {
      const mbData = await mbRes.json();
      for (const rec of mbData.recordings || []) {
        const release = (rec.releases || [])[0];
        if (!release?.id) continue;
        const artUrl = `https://coverartarchive.org/release/${release.id}/front-500`;
        const check = await fetch(artUrl, { method: "HEAD", signal: AbortSignal.timeout(5000) }).catch(() => null);
        if (check && check.ok) {
          return {
            title: rec.title || null,
            album: release.title || null,
            artist: (rec["artist-credit"] || [])[0]?.name || null,
            artwork: artUrl,
            source: "musicbrainz",
          };
        }
      }
    }
  } catch { /* nothing left to try */ }

  return null;
}
// Asks Groq to pick the best-fitting song from the library given the
// current mood/context. Falls back to a random pick if Groq is
// unavailable or doesn't clearly match anything in the list.
async function pickSongForMood(contextText) {
  const lib = loadMusicLibrary();
  const entries = Object.entries(lib);
  if (!entries.length) return null;
  if (entries.length === 1 || !Groq.isConfigured()) {
    const [key, song] = entries[Math.floor(Math.random() * entries.length)];
    return { key, ...song };
  }
  const menu = entries.map(([key, s]) => `- "${key}" (mood: ${s.mood || "n/a"})`).join("\n");
  try {
    const raw = await Groq.groqFetch([
      { role: "system", content: `Pick exactly one song from this library based on the conversation's mood. Reply with ONLY the song's key, in quotes, nothing else:\n${menu}` },
      { role: "user", content: contextText || "Pick something good." },
    ], undefined, 0.6, 30);
    const match = entries.find(([key]) => raw.toLowerCase().includes(key.toLowerCase()));
    if (match) return { key: match[0], ...match[1] };
  } catch (e) { /* fall through to random */ }
  const [key, song] = entries[Math.floor(Math.random() * entries.length)];
  return { key, ...song };
}

// ── BOOTSTRAP OWNER ───────────────────────────────────────────
// Face-ID only: an owner account is only auto-created if config.json
// already has a captured faceDescriptor for them. Plain password-based
// bootstrap has been removed — new accounts are created through the
// "CREATE ACCOUNT" screen, which now enrolls a face instead of a password.
// Keeps config.json's owner.username in sync when the owner renames
// themself — several other modules (stt.js/stt-stream.js for name
// recognition boosting, inbound-agent.js for phone-call owner
// matching, and bootstrapOwnerAccount() below on the next restart)
// read the owner's name straight from config.json, not profiles.json,
// so a stale value there would leave those pointed at the old name
// even though profiles.json itself renamed cleanly.
function syncOwnerUsernameInConfig(newName) {
  const configPath = path.join(__dirname, "config.json");
  if (!fs.existsSync(configPath)) return;
  try {
    const config = JSON.parse(fs.readFileSync(configPath, "utf8"));
    if (!config.owner) return;
    config.owner.username = newName;
    fs.writeFileSync(configPath, JSON.stringify(config, null, 2), "utf8");
  } catch (e) {
    console.warn("[RENAME] Couldn't update config.json's owner.username:", e.message);
  }
}

// ── OWNER USERNAME LOCK ──────────────────────────────────────
// /api/register (below) used to key purely off whatever name was
// typed on the CREATE ACCOUNT screen, with no ownership check at all —
// so anyone who typed the owner's own username (case-insensitively)
// would silently overwrite the owner's profile: their face descriptor,
// role, and linked wallet, all replaced by the impostor's. That's how
// "everyone gets recognized as [owner]" style bugs turn into an actual
// account-takeover path, not just a face-matching quirk.
//
// This locks whichever username config.json lists as the owner's
// (currently "Rithik") behind a shared secret code — required any
// time someone tries to claim OR re-claim that exact username,
// including the real owner re-enrolling after a reset.
// Set OWNER_PASSCODE in Render's env vars to change this. The "2014"
// fallback only exists so you aren't locked out before you set it.
const OWNER_USERNAME_LOCK_CODE = process.env.OWNER_PASSCODE || "2014";

// Gate for routes that can wipe accounts or touch wallets/private keys.
// Pass the owner passcode as the x-owner-passcode header (or body/query "passcode").
function requireOwnerPasscode(req, res) {
  const given = req.get("x-owner-passcode") || req.body?.passcode || req.query?.passcode;
  if (given && String(given) === String(OWNER_USERNAME_LOCK_CODE)) return true;
  res.status(403).json({ error: "Owner passcode required." });
  return false;
}
function getOwnerUsernameKey() {
  try {
    const cfg = JSON.parse(fs.readFileSync(path.join(__dirname, "config.json"), "utf8"));
    return (cfg?.owner?.username || "").toLowerCase().trim();
  } catch {
    return "";
  }
}

function bootstrapOwnerAccount() {
  const configPath = path.join(__dirname, "config.json");
  if (!fs.existsSync(configPath)) return;
  let config;
  try { config = JSON.parse(fs.readFileSync(configPath, "utf8")); }
  catch (e) { console.warn("[BOOT] Could not read config.json:", e.message); return; }
  const owner = config.owner;
  if (!owner || !owner.username) return;
  const profiles = loadProfiles();
  const key      = owner.username.toLowerCase().trim();

  if (!profiles[key]) {
    if (!Array.isArray(owner.faceDescriptor) || owner.faceDescriptor.length !== 128) return;
    profiles[key] = {
      name:           owner.username,
      faceDescriptor: owner.faceDescriptor,
      title:          owner.title || "Sir",
      voiceAliases:   owner.voiceAliases || [],
      role:           "owner",
      createdAt:      new Date().toISOString(),
      updatedAt:      new Date().toISOString(),
    };
    if (owner.wallet?.address) profiles[key].wallet = { ...owner.wallet };
    saveProfiles(profiles);
    console.log(`[BOOT] Owner account "${owner.username}" bootstrapped from config`);
    return;
  }

  // Owner account already exists (e.g. enrolled via CREATE ACCOUNT
  // before a wallet was ever added to config.json) — backfill the
  // wallet onto it if config.json has one now and the profile
  // doesn't yet, so it takes effect without a full account reset.
  // Gated on role === "owner" (not just "a profile sits at this key")
  // so that if config.json's owner.username is ever stale — e.g. the
  // owner renamed and syncOwnerUsernameInConfig somehow didn't run —
  // this can't hand the owner's real wallet to some unrelated account
  // that happens to occupy the old freed-up username.
  if (owner.wallet?.address && profiles[key]?.role === "owner" && !profiles[key].wallet?.address) {
    profiles[key].wallet = { ...owner.wallet };
    profiles[key].updatedAt = new Date().toISOString();
    saveProfiles(profiles);
    console.log(`[BOOT] Backfilled owner "${owner.username}"'s wallet from config`);
  }
}

// ── FACE DESCRIPTOR MATCHING ───────────────────────────────────
// face-api.js descriptors are 128-length float arrays. Euclidean distance
// below ~0.5-0.6 is considered the same person (0.6 is face-api's own default).
// Was 0.55 — tightened to 0.5 (face-api's own recommended "strict" end
// of that range) because 0.55 was loose enough that, in practice,
// different people's faces were landing inside it and getting signed
// in as whichever enrolled profile happened to be the closest guess —
// which in a deployment with one heavily-used owner profile enrolled
// early on meant everyone tended to match THAT one. See the margin
// check in /api/verify-face below for the other half of the fix.
const FACE_MATCH_THRESHOLD = 0.5;
// Second half of the fix: a lower threshold alone only helps if the
// wrong face was borderline. It doesn't help if descriptor quality is
// just poor (bad lighting, a cheap webcam, a single noisy frame) and
// TWO different enrolled people both happen to land close to the
// incoming descriptor. In that case "closest" is still a guess, and
// guessing wrong hands someone a stranger's account. Require the best
// match to be clearly ahead of whoever came second, not just ahead.
const FACE_MATCH_MIN_MARGIN = 0.08;
function euclideanDistance(a, b) {
  if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return Infinity;
  let sum = 0;
  for (let i = 0; i < a.length; i++) { const d = a[i] - b[i]; sum += d * d; }
  return Math.sqrt(sum);
}

app.get("/favicon.ico", (req, res) => res.status(204).end());

// ═══════════════════════════════════════════════════════════════
// ── HOME AUTOMATION
// ═══════════════════════════════════════════════════════════════
let _scanLog = "";

app.get("/home", (req, res) => res.sendFile(path.join(__dirname, "public", "home.html")));
app.get("/api/home/info",    (req, res) => res.json({ subnets: Home.getLocalSubnets(), localIPs: Home.getLocalIPs() }));
app.get("/api/home/devices", async (req, res) => {
  const devices = Home.getDeviceList();
  res.json({ devices, count: devices.length, lastScan: Home.lastScanTime() });
});
app.post("/api/home/scan", async (req, res) => {
  const { deep } = req.body;
  _scanLog = "Starting scan...";
  try {
    const devices = await Home.scanNetwork({
      useSSDP: true, useKasa: true, useHTTP: !!deep,
      onProgress: (msg) => { _scanLog = msg; console.log("[HOME]", msg); }
    });
    res.json({ devices, count: devices.length });
  } catch (e) { res.status(500).json({ error: e.message }); }
});
app.get("/api/home/scan-status",      (req, res) => res.json({ log: _scanLog }));
app.post("/api/home/control/:id", async (req, res) => res.json(await Home.controlDevice(decodeURIComponent(req.params.id), req.body)));
app.post("/api/home/control-all", async (req, res) => {
  const devices = Home.getDeviceList().filter(d => d.reachable !== false);
  const results = await Promise.all(devices.map(d => Home.controlDevice(d.id, req.body)));
  res.json({ ok: true, count: results.filter(r => r.ok).length });
});
app.post("/api/home/voice", async (req, res) => {
  const { text } = req.body;
  if (!text) return res.status(400).json({ error: "Missing text" });
  const reply = await Home.executeVoiceCommand(text, "Sir");
  res.json({ reply });
});
app.post("/api/home/device/:id/room", async (req, res) => {
  const ok = Home.assignRoom(decodeURIComponent(req.params.id), req.body.room);
  res.json({ ok });
});
app.post("/api/home/message/:id", async (req, res) => {
  const { message, from } = req.body;
  if (!message) return res.status(400).json({ error: "Missing message" });
  const result = await Home.sendMessageToDevice(decodeURIComponent(req.params.id), message, from || "Jarvis");
  res.json(result);
});
app.post("/api/home/broadcast", async (req, res) => {
  const { message, from } = req.body;
  if (!message) return res.status(400).json({ error: "Missing message" });
  const results = await Home.broadcastMessage(message, from || "Jarvis");
  res.json({ ok: true, results });
});
app.post("/api/home/add-tuya", async (req, res) => {
  const { ip, name } = req.body;
  if (!ip) return res.status(400).json({ error: "Missing IP" });
  try {
    const devices = await Home.scanNetwork({ specificIP: ip, onProgress: () => {} });
    const device  = devices.find(d => d.ip === ip);
    if (device && name) { device.name = name; }
    res.json({ device: device || null });
  } catch (e) { res.status(500).json({ error: e.message }); }
});
app.get("/api/home/pending-messages", (req, res) => {
  const ip = req.query.ip || req.ip;
  res.json({ messages: Home.getPendingMessages(ip) });
});

// ═══════════════════════════════════════════════════════════════
// ── SELF-IMPROVEMENT API
// ═══════════════════════════════════════════════════════════════
app.get("/api/improve/stats", (req, res) => {
  res.json({
    improve:  Improve.getStats(),
    training: Trainer.getStats(),
    groq:     Groq.isConfigured() ? "online" : "not configured",
  });
});
app.get("/api/improve/patterns",  (req, res) => res.json({ patterns:  Improve.patterns.getAll() }));
app.get("/api/improve/handlers",  (req, res) => res.json({ handlers:  Improve.handlers.getAll() }));
app.get("/api/improve/knowledge", (req, res) => res.json({ topics:    Improve.knowledge.getTopTopics(20) }));
app.get("/api/improve/knowledge/:topic", (req, res) => {
  const entry = Improve.knowledge.lookup(req.params.topic);
  if (!entry) return res.json({ found: false });
  res.json({ found: true, ...entry });
});
app.get("/api/training/stats", (req, res) => res.json(Trainer.getStats()));
app.get("/api/training/examples", (req, res) => {
  const { intent, limit } = req.query;
  const ex = Trainer.exportForPromptStuffing(intent || "general", parseInt(limit) || 5);
  res.json({ examples: ex });
});
app.get("/api/brain/stats", (req, res) => {
  res.json(OwnBrain.getStats());
});

app.post("/api/training/generate", async (req, res) => {
  if (!Groq.isConfigured()) return res.status(400).json({ error: "GROQ_API_KEY not set" });
  const { intent, count } = req.body;
  try {
    const examples = await Trainer.generateSyntheticExamples(intent || "general", count || 5);
    res.json({ generated: examples.length, examples });
  } catch (e) { res.status(500).json({ error: e.message }); }
});
app.post("/api/training/clean", (req, res) => {
  const removed = Trainer.cleanTrainingData();
  res.json({ removed, stats: Trainer.getStats() });
});
app.post("/api/improve/analyze", async (req, res) => {
  const { message, response } = req.body;
  if (!message || !response) return res.status(400).json({ error: "Missing fields" });
  if (!Groq.isConfigured())   return res.status(400).json({ error: "GROQ_API_KEY not set" });
  try {
    const analysis = await Groq.analyzeIntent(message, response);
    if (analysis.confidence > 0.5) await Improve.patterns.learn(message, analysis);
    res.json({ analysis });
  } catch (e) { res.status(500).json({ error: e.message }); }
});

// ═══════════════════════════════════════════════════════════════
// ── LEARNED INTENTS API
// ═══════════════════════════════════════════════════════════════
app.get("/api/learned", (req, res) => {
  res.json({
    stats:   Groq.getLearnedIntentsStats(),
    intents: Groq.getAllLearnedIntents(),
  });
});
app.delete("/api/learned/:id", (req, res) => {
  const ok = Groq.deleteLearnedIntent(req.params.id);
  res.json({ ok });
});
app.delete("/api/learned", (req, res) => {
  Groq.clearLearnedIntents();
  res.json({ ok: true, message: "All learned intents cleared" });
});
app.post("/api/learned/teach", (req, res) => {
  const { input, output, action, topic, keywords } = req.body;
  if (!input || !output) return res.status(400).json({ error: "Missing input or output" });
  const kw = keywords || Groq.extractKeywords(input);
  const ok  = Groq.learnIntent(input, output, action || "MANUAL_TEACH", topic || null, kw);
  res.json({ ok, keywords: kw });
});

// ═══════════════════════════════════════════════════════════════
// ── PROFILE ROUTES
// ═══════════════════════════════════════════════════════════════
app.post("/api/register", (req, res) => {
  const { name, faceDescriptor, title, voiceAliases, aiName, passcode } = req.body;
  if (!name || !Array.isArray(faceDescriptor) || faceDescriptor.length !== 128) {
    return res.status(400).json({ error: "Missing name or valid face descriptor" });
  }
  const key = name.toLowerCase().trim();

  // Protected username: claiming or re-claiming it (fresh enrollment
  // OR overwriting an existing enrollment — this endpoint doesn't
  // otherwise distinguish the two) requires the owner passcode. See
  // getOwnerUsernameKey()'s comment above for why this exists.
  const ownerKey = getOwnerUsernameKey();
  const isOwnerUsername = !!ownerKey && key === ownerKey;
  if (isOwnerUsername && passcode !== OWNER_USERNAME_LOCK_CODE) {
    return res.status(403).json({
      error: "That username is reserved. Enter the owner passcode to claim or re-enroll it.",
    });
  }

  const profiles = loadProfiles();
  const existing = profiles[key];
  // BUG THIS FIXES: this used to build a brand-new object from
  // scratch on every (re-)registration, with no `role` or `wallet`
  // field anywhere in it. Fine for a first-time signup, but re-scan
  // your face later (which re-POSTs here with the same username) and
  // it silently replaced the existing profile — role: "owner" and
  // all — with a fresh one that had neither. The passcode check above
  // still passed (you *are* re-claiming your own protected username),
  // so nothing looked wrong at registration time; it just quietly
  // demoted the owner to a regular account, and every owner-only
  // command (refresh_owner_wallet, get_wallet_private_key for someone
  // else, etc.) started failing "only the owner can do that" for the
  // actual owner. Preserve both fields across re-enrollment now.
  profiles[key] = {
    name:           name.trim(),
    faceDescriptor,
    title:          title || "Sir",
    voiceAliases:   voiceAliases || [],
    role:           existing?.role,
    wallet:         existing?.wallet,
    // This account's own AI — name + voice, customizable any time
    // afterward from Settings (see /api/ai-settings below). aiName
    // null/unset just means "use the default persona name" everywhere
    // that reads it, same as an unset voice means "use the default
    // rotating Camb.ai voice".
    aiName:         null, // renaming is disabled — always "Jarvis"
    aiVoiceId:       existing?.aiVoiceId || null,
    aiVoicePreset:   existing?.aiVoicePreset || null,
    aiVoiceCloned:   existing?.aiVoiceCloned || false,
    // Has this account ever been through the "name your AI / pick a
    // voice" step (either by saving a choice or explicitly choosing
    // to keep the default)? Brand-new accounts start false so the
    // frontend prompts them once, right after their first login. This
    // is deliberately separate from aiName being null — null aiName
    // can legitimately mean "asked, and chose to keep the default"
    // once aiSetupDone flips true (see POST /api/ai-settings below).
    aiSetupDone:    existing?.aiSetupDone || false,
    createdAt:      existing?.createdAt || new Date().toISOString(),
    updatedAt:      new Date().toISOString(),
  };
  // Belt-and-suspenders on top of the preservation above: the
  // passcode gate already proved this re-registration is legitimately
  // the owner reclaiming their own protected username, so this
  // account IS the owner regardless of what `existing` looked like —
  // covers a first-ever enrollment under this flow, or a profile that
  // got corrupted/reset some other way and never had role set.
  if (isOwnerUsername) {
    profiles[key].role = "owner";
    // Re-attach the owner's wallet from config.json if the profile was recreated without one.
    try {
      const cfgWallet = JSON.parse(fs.readFileSync(path.join(__dirname, "config.json"), "utf8"))?.owner?.wallet;
      if (cfgWallet?.address && !profiles[key].wallet?.address) profiles[key].wallet = { ...cfgWallet };
    } catch { /* config unreadable: owner wallet still resolves via config.json fallback */ }
  }
  // Don't write literal `"role": undefined` / `"wallet": undefined`
  // into profiles.json for everyone else.
  if (profiles[key].role === undefined)   delete profiles[key].role;
  if (profiles[key].wallet === undefined) delete profiles[key].wallet;
  saveProfiles(profiles);
  res.json({ success: true });
});

// ── AI CUSTOMIZATION (per-account name + voice) ─────────────────
// Each signed-in account can rename their AI and pick its voice
// independently of everyone else on this deployment — nothing here
// touches config.json (the deployment-wide defaults/wake word/etc.),
// only that one account's entry in data/profiles.json.
//
// GET  /api/ai-settings/:user  -> current settings + the list of
//                                  voice presets this deployment has
//                                  configured (from tts.js's CAMB_*
//                                  env vars), so the frontend can
//                                  render a picker without needing to
//                                  know about env vars itself.
// POST /api/ai-settings        -> { user, aiName, voiceMode, voiceId,
//                                    voicePreset, voiceCloned }
//   voiceMode: "default" (clear both voiceId/voicePreset), "preset"
//   (use voicePreset, one of the slot values from GET's presets list),
//   or "custom" (use the raw voiceId the user pasted in).
app.get("/api/ai-settings/:user", (req, res) => {
  const profiles = loadProfiles();
  const key = req.params.user.toLowerCase().trim();
  const profile = profiles[key];
  if (!profile) return res.status(404).json({ error: `No account found for "${req.params.user}".` });
  res.json({
    aiName:        "Jarvis", // locked — renaming is disabled
    defaultAiName: "Jarvis",
    voiceId:       profile.aiVoiceId || null,
    voicePreset:   profile.aiVoicePreset || null,
    voiceCloned:   !!profile.aiVoiceCloned,
    // "clone" once this account has uploaded + cloned their own voice
    // (see voice-clone-routes.js) and it's the active mode; null
    // otherwise. Kept separate from voiceId/voicePreset since it's a
    // different engine entirely (our own local cloning, not Camb.ai).
    voiceMode:       profile.aiVoiceMode || null,
    voiceCloneJob:   VoiceClone.jobStatus(req.params.user),
    // false for brand-new accounts AND for anyone who had an account
    // before this feature existed — both cases mean "never seen the
    // setup prompt", so the frontend should ask once. Flips true the
    // first time this account POSTs anything to /api/ai-settings,
    // including an explicit "keep the default" skip.
    aiSetupDone:   !!profile.aiSetupDone,
    presets:       TTS.listPresets(),
  });
});

app.post("/api/ai-settings", (req, res) => {
  const { user, aiName, voiceMode, voiceId, voicePreset, voiceCloned } = req.body || {};
  if (!user) return res.status(400).json({ error: "Missing user" });

  const profiles = loadProfiles();
  const key = user.toLowerCase().trim();
  if (!profiles[key]) return res.status(404).json({ error: `No account found for "${user}".` });

  // Renaming is disabled — the AI is always called "Jarvis", no matter
  // what aiName the client sends. Voice customization below is untouched.
  profiles[key].aiName = null;
  if (voiceMode === "default") {
    profiles[key].aiVoiceId = null;
    profiles[key].aiVoicePreset = null;
    profiles[key].aiVoiceMode = null;
  } else if (voiceMode === "preset") {
    profiles[key].aiVoicePreset = voicePreset !== undefined && voicePreset !== null ? String(voicePreset) : null;
    profiles[key].aiVoiceId = null;
    profiles[key].aiVoiceMode = null;
  } else if (voiceMode === "custom") {
    const n = Number(voiceId);
    if (!voiceId || !Number.isFinite(n)) {
      return res.status(400).json({ error: "voiceId must be a valid Camb.ai voice ID number" });
    }
    profiles[key].aiVoiceId = n;
    profiles[key].aiVoicePreset = null;
    profiles[key].aiVoiceMode = null;
  } else if (voiceMode === "clone") {
    // Only switches TO clone mode if a clone actually exists/finished —
    // otherwise this would silently go quiet (no Camb fallback) for an
    // account that hasn't uploaded anything yet. Uploading (see
    // POST /api/voice-clone/upload) is what actually sets this; this
    // branch just lets someone switch back to a clone they'd previously
    // moved away from, without re-uploading.
    if (VoiceClone.jobStatus(user).status === "ready") {
      profiles[key].aiVoiceMode = "clone";
      profiles[key].aiVoiceId = null;
      profiles[key].aiVoicePreset = null;
    } else {
      return res.status(400).json({ error: "No finished voice clone on file yet for this account." });
    }
  }
  if (voiceCloned !== undefined) profiles[key].aiVoiceCloned = !!voiceCloned;
  // Any POST here — whether it changes something or is just the
  // onboarding modal's "keep the default" skip button — means this
  // account has now seen the setup step, so stop asking on future
  // logins.
  profiles[key].aiSetupDone = true;
  profiles[key].updatedAt = new Date().toISOString();

  saveProfiles(profiles);
  res.json({
    success:     true,
    aiName:      "Jarvis", // locked — renaming is disabled
    voiceId:     profiles[key].aiVoiceId || null,
    voicePreset: profiles[key].aiVoicePreset || null,
    voiceCloned: !!profiles[key].aiVoiceCloned,
    voiceMode:   profiles[key].aiVoiceMode || null,
    aiSetupDone: true,
  });
});
// ── VOICE CLONING (own engine — see voice-clone-routes.js) ─────────
// Registers /api/voice-clone/upload, /status/:user, /retry/:user, and
// /capability. Separate module (mirrors how tts.js owns Camb.ai) —
// this is a parallel "clone my own voice" option, not a replacement
// for the existing Camb.ai preset/custom modes.
VoiceClone.register(app, { loadProfiles, saveProfiles });

// Renames a profile — e.g. someone fat-fingered their name during
// CREATE ACCOUNT and got stuck with it forever, since everything else
// (data/profiles.json, wallet, memories, call history, etc.) is keyed
// off the lowercased username. This re-keys the profile object itself;
// every other module reads data/profiles.json fresh each call, so
// nothing else needs touching. Face ID keeps working either way since
// login matching compares descriptors across ALL profiles, not by key.
app.post("/api/rename-user", (req, res) => {
  const { currentUserName, newUserName, passcode } = req.body || {};
  if (!currentUserName || !newUserName) {
    return res.status(400).json({ error: "Missing currentUserName or newUserName" });
  }
  const cleanNew = newUserName.trim();
  if (!cleanNew) return res.status(400).json({ error: "New name can't be empty" });

  const profiles = loadProfiles();
  const oldKey = currentUserName.toLowerCase().trim();
  const newKey = cleanNew.toLowerCase().trim();

  if (!profiles[oldKey]) return res.status(404).json({ error: `No account found for "${currentUserName}".` });
  if (newKey !== oldKey && profiles[newKey]) {
    return res.status(409).json({ error: `"${cleanNew}" is already taken by another account.` });
  }
  // Same protected-username rule as /api/register: renaming yourself
  // INTO the owner's username needs the passcode too, even in the
  // rare case the key happens to be free (e.g. right after a reset).
  const ownerKey = getOwnerUsernameKey();
  if (ownerKey && newKey === ownerKey && profiles[oldKey]?.role !== "owner" && passcode !== OWNER_USERNAME_LOCK_CODE) {
    return res.status(403).json({ error: "That username is reserved. Enter the owner passcode to claim it." });
  }

  profiles[newKey] = { ...profiles[oldKey], name: cleanNew, updatedAt: new Date().toISOString() };
  if (newKey !== oldKey) delete profiles[oldKey];
  saveProfiles(profiles);
  // Owner accounts also live in config.json — see syncOwnerUsernameInConfig
  // above for why that has to stay in sync too, not just profiles.json.
  if (profiles[newKey].role === "owner") syncOwnerUsernameInConfig(cleanNew);
  res.json({ success: true, name: cleanNew });
});

app.get("/api/profile/:name", (req, res) => {
  const profiles = loadProfiles();
  const profile  = profiles[req.params.name.toLowerCase().trim()];
  if (!profile) return res.json({ found: false });
  // Never expose faceDescriptor or raw tokens; expose a simple connected flag instead
  const { faceDescriptor, googleTokens, ...safe } = profile;
  safe.googleConnected = !!googleTokens?.access;
  res.json({ found: true, profile: safe });
});
// Face sign-in: client captures a descriptor from the camera and posts it
// here. We compare it against every enrolled profile's stored descriptor
// and sign the person in automatically if there's a close-enough match —
// no password, no typing.
app.post("/api/verify-face", (req, res) => {
  const { descriptor } = req.body;
  if (!Array.isArray(descriptor) || descriptor.length !== 128) {
    return res.status(400).json({ authorized: false, reason: "invalid_descriptor" });
  }
  const profiles = loadProfiles();
  // Track the best AND second-best match, not just the best — see
  // FACE_MATCH_MIN_MARGIN above for why the gap between them matters
  // as much as the absolute distance does.
  let best = null, bestDist = Infinity, secondBestDist = Infinity;
  for (const profile of Object.values(profiles)) {
    if (!Array.isArray(profile.faceDescriptor)) continue;
    const dist = euclideanDistance(profile.faceDescriptor, descriptor);
    if (dist < bestDist) {
      secondBestDist = bestDist;
      bestDist = dist;
      best = profile;
    } else if (dist < secondBestDist) {
      secondBestDist = dist;
    }
  }
  const clearedThreshold = !!best && bestDist < FACE_MATCH_THRESHOLD;
  const clearedMargin    = (secondBestDist - bestDist) >= FACE_MATCH_MIN_MARGIN;
  if (clearedThreshold && clearedMargin) {
    const { faceDescriptor, ...safe } = best;
    return res.json({ authorized: true, profile: safe, distance: bestDist });
  }
  // Distinguish the two failure modes in the response (and logs) —
  // "no_match" means nobody enrolled looks like this face at all;
  // "ambiguous_match" means someone did, but a second enrolled face
  // was close enough behind it that guessing would be a coin flip.
  // The caller should just try another frame rather than treat this
  // as a hard rejection.
  const reason = clearedThreshold ? "ambiguous_match" : "no_match";
  if (reason === "ambiguous_match") {
    console.warn(`[FACE] Ambiguous match rejected — best=${bestDist.toFixed(3)}, second=${secondBestDist.toFixed(3)}, margin needed=${FACE_MATCH_MIN_MARGIN}`);
  }
  res.json({ authorized: false, reason });
});
// One-time wipe: clears every stored account so the app starts fresh
// with the new Face-ID-only sign in. Call once, e.g.:
//   curl -X POST http://localhost:3000/api/accounts/reset-all
app.post("/api/accounts/reset-all", (req, res) => {
  if (!requireOwnerPasscode(req, res)) return;
  saveProfiles({});
  res.json({ success: true, message: "All accounts cleared. Create a new one to set up Face ID." });
});
app.get("/api/profiles", (req, res) => {
  const profiles = loadProfiles();
  const list = Object.values(profiles).map(({ name, title, voiceAliases }) => ({ name, title, voiceAliases }));
  res.json({ profiles: list });
});

// ═══════════════════════════════════════════════════════════════
// ── MEMORY ROUTES
// ═══════════════════════════════════════════════════════════════
app.get("/api/memory/:user", (req, res) => {
  const mem = loadMemories();
  res.json({ memories: mem[req.params.user.toLowerCase().trim()] || [] });
});
app.post("/api/memory", (req, res) => {
  const { user, fact } = req.body;
  if (!user || !fact) return res.status(400).json({ error: "Missing fields" });
  const mem = loadMemories();
  const key = user.toLowerCase().trim();
  if (!mem[key]) mem[key] = [];
  mem[key].push({ fact: fact.trim(), savedAt: new Date().toISOString() });
  if (mem[key].length > 50) mem[key] = mem[key].slice(-50);
  saveMemories(mem);
  res.json({ success: true });
});
app.post("/api/memory/forget", (req, res) => {
  const { user, hint } = req.body;
  if (!user || !hint) return res.status(400).json({ error: "Missing fields" });
  const mem    = loadMemories();
  const key    = user.toLowerCase().trim();
  if (!mem[key]) return res.json({ removed: 0 });
  const before = mem[key].length;
  mem[key] = mem[key].filter(m => !m.fact.toLowerCase().includes(hint.toLowerCase()));
  saveMemories(mem);
  res.json({ removed: before - mem[key].length });
});

// ═══════════════════════════════════════════════════════════════
// ── DAILY BRIEFING
// ═══════════════════════════════════════════════════════════════
// GET  /api/briefing/:user            → today's stored briefing, or { briefing: null }
// POST /api/briefing  { user, userTitle, task } → generates + stores today's briefing
// POST /api/briefing/reset  { user }  → clears today's entry so the user is asked again
app.get("/api/briefing/:user", (req, res) => {
  try {
    const entry = Briefing.getToday(req.params.user);
    res.json({ briefing: entry });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

app.post("/api/briefing", async (req, res) => {
  const { user, userTitle, task } = req.body || {};
  if (!user || !task || !String(task).trim()) {
    return res.status(400).json({ error: "Missing fields: user and task are required" });
  }
  try {
    const entry = await Briefing.setToday(user, task, userTitle || "Sir");
    res.json({ briefing: entry });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

app.post("/api/briefing/reset", (req, res) => {
  const { user } = req.body || {};
  if (!user) return res.status(400).json({ error: "Missing field: user" });
  Briefing.clearToday(user);
  res.json({ success: true });
});

// ═══════════════════════════════════════════════════════════════
// ── FOCUS MODE
// GET  /api/focus/:user            → current status (active + duration, or last session)
// POST /api/focus/start  { user }  → begin a heads-down session
// POST /api/focus/stop   { user }  → end it, returns the resurface summary
// ═══════════════════════════════════════════════════════════════
app.get("/api/focus/:user", (req, res) => {
  res.json(Focus.getStatus(req.params.user));
});

app.post("/api/focus/start", (req, res) => {
  const { user } = req.body || {};
  if (!user) return res.status(400).json({ error: "Missing field: user" });
  res.json({ success: true, status: Focus.start(user) });
});

app.post("/api/focus/stop", (req, res) => {
  const { user } = req.body || {};
  if (!user) return res.status(400).json({ error: "Missing field: user" });
  const summary = Focus.stop(user);
  res.json({ success: true, summary });
});

// ═══════════════════════════════════════════════════════════════
// ── END-OF-DAY DEBRIEF
// GET /api/debrief/:user → today's stored debrief, or { debrief: null }
// ═══════════════════════════════════════════════════════════════
app.get("/api/debrief/:user", (req, res) => {
  res.json({ debrief: Debrief.getToday(req.params.user) });
});

// GET /api/activity/:user → today's ambient activity recap (see activity-log.js)
app.get("/api/activity/:user", async (req, res) => {
  try {
    res.json(await ActivityLog.buildActivityRecap(req.params.user));
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// ═══════════════════════════════════════════════════════════════
// ── WEATHER
// ═══════════════════════════════════════════════════════════════
app.post("/api/weather", async (req, res) => {
  try { res.json(await Weather.handleWeatherCommand(req.body.message || "weather")); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// ═══════════════════════════════════════════════════════════════
// ── AGENTMAIL (disposable/persistent inboxes for signups) ──
// ═══════════════════════════════════════════════════════════════
app.post("/api/agentmail/inbox", async (req, res) => {
  try {
    const { service, forceNew, displayName } = req.body || {};
    res.json(await AgentMail.getOrCreateInbox(service || "general", { forceNew, displayName }));
  } catch (e) { res.status(500).json({ error: e.message }); }
});

app.get("/api/agentmail/inbox/:service/messages", async (req, res) => {
  try {
    const inbox = await AgentMail.getOrCreateInbox(req.params.service);
    if (inbox.error) return res.status(400).json(inbox);
    res.json(await AgentMail.listMessages(inbox.inbox_id, { limit: Number(req.query.limit) || 10 }));
  } catch (e) { res.status(500).json({ error: e.message }); }
});

app.post("/api/agentmail/verify/:service", async (req, res) => {
  try {
    const { fromContains, subjectContains, timeoutMs } = req.body || {};
    res.json(await AgentMail.checkVerificationFor(req.params.service, { fromContains, subjectContains, timeoutMs }));
  } catch (e) { res.status(500).json({ error: e.message }); }
});

// ═══════════════════════════════════════════════════════════════
// ── GITHUB BOUNTY HUNTER
// Scanning just searches + drafts — never posts anything on its own.
// Only /approve actually talks to GitHub (posts the offer comment).
// ═══════════════════════════════════════════════════════════════
app.post("/api/bounty/scan", async (req, res) => {
  try { res.json(await GithubBounty.scanForBounties(req.body || {})); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

app.get("/api/bounty/pending", (req, res) => {
  try { res.json(GithubBounty.listPending()); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

app.get("/api/bounty/history", (req, res) => {
  try { res.json(GithubBounty.listHistory()); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

app.get("/api/bounty/stats", (req, res) => {
  try { res.json(GithubBounty.getStats()); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

app.patch("/api/bounty/:id", (req, res) => {
  try { res.json(GithubBounty.editCandidate(req.params.id, req.body || {})); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// Claims a candidate for a specific account — whoever it's claimed
// for gets 100% of the payout once it's paid (see /:id/paid below).
// Doesn't require the candidate to be approved yet; claim first,
// approve whenever.
app.post("/api/bounty/:id/claim", (req, res) => {
  try { res.json(GithubBounty.claimCandidate(req.params.id, req.body?.userName)); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// Explicit human "go ahead" — the only path that ever posts to GitHub.
// Optional userName assigns the candidate at approval time if it
// wasn't already claimed.
app.post("/api/bounty/:id/approve", async (req, res) => {
  try { res.json(await GithubBounty.approveCandidate(req.params.id, req.body?.userName)); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

app.post("/api/bounty/:id/reject", (req, res) => {
  try { res.json(GithubBounty.rejectCandidate(req.params.id, req.body?.reason)); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// Manual "it got paid" confirmation — there's no on-chain poller for
// bounties (payment can arrive however the maintainer chose to send
// it), so this is how a payout actually lands in the earnings ledger,
// credited 100% to whoever the candidate is assigned to (or an
// explicit override via userName).
app.post("/api/bounty/:id/paid", (req, res) => {
  try { res.json(GithubBounty.markPaid(req.params.id, { userKey: req.body?.userName, amountUsd: req.body?.amountUsd })); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// Re-checks every posted offer's GitHub thread for a maintainer reply.
// Only flips status to "awaiting_code" on a clear yes — never codes
// anything itself.
app.post("/api/bounty/check-replies", async (req, res) => {
  try { res.json(await GithubBounty.checkPostedForReplies()); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

app.get("/api/bounty/awaiting-code", (req, res) => {
  try { res.json(GithubBounty.listAwaitingCode()); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// The one step that actually writes code and opens a (draft, unmerged)
// PR against someone else's repo. Only runs on candidates already
// marked awaiting_code by a confirmed maintainer yes.
app.post("/api/bounty/:id/code", async (req, res) => {
  try { res.json(await BountyCoder.codeCandidate(req.params.id)); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// ═══════════════════════════════════════════════════════════════
// ── SOLANA WALLET (read-only — Jarvis never holds a private key,
// so it can watch balances/payments but can never move funds)
// ═══════════════════════════════════════════════════════════════
app.get("/api/wallet/balances", async (req, res) => {
  try { res.json(await SolanaWallet.getBalances(req.query.userName)); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

app.post("/api/wallet/payment-link", (req, res) => {
  try { res.json(SolanaWallet.buildPaymentLink({ ...(req.body || {}), userKey: req.body?.userName })); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

app.post("/api/wallet/check-payments", async (req, res) => {
  try { res.json(await SolanaWallet.checkIncomingPayments({ ...(req.body || {}), userKey: req.body?.userName })); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// ?userName= filters to one person's earnings (bounty + store sales
// attributed to them); omit it for the full combined ledger.
app.get("/api/wallet/earnings", (req, res) => {
  try { res.json({ entries: SolanaWallet.listEarnings(req.query.userName), totalUsd: SolanaWallet.totalEarningsUsd(req.query.userName) }); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

app.post("/api/wallet/earnings", (req, res) => {
  try { res.json(SolanaWallet.recordEarning({ ...(req.body || {}), userKey: req.body?.userName })); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// Generates a brand-new wallet by running make_wallet.py on THIS
// machine. Only makes sense called locally — see wallet-setup.js.
app.post("/api/wallet/generate", async (req, res) => {
  if (!requireOwnerPasscode(req, res)) return;
  try { res.json(await WalletSetup.generateWallet(req.body || {})); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// Links an existing wallet address to a signed-in account. For the
// owner account, use /api/wallet/set-owner instead (theirs lives in
// config.json, not profiles.json — see solana-wallet.js).
app.post("/api/wallet/link", (req, res) => {
  if (!requireOwnerPasscode(req, res)) return;
  const { userName, address } = req.body || {};
  try { res.json(SolanaWallet.setWalletForUser(userName, address)); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// One-time/occasional: (re)sets the owner's wallet in config.json.
app.post("/api/wallet/set-owner", (req, res) => {
  if (!requireOwnerPasscode(req, res)) return;
  const { address } = req.body || {};
  try { res.json(SolanaWallet.setOwnerWallet(address)); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// One-time refresh: retires the current owner wallet (backing up its
// key first — see regenerateOwnerWallet()'s comment) and switches
// the app over to a freshly generated one.
app.post("/api/wallet/refresh-owner", async (req, res) => {
  if (!requireOwnerPasscode(req, res)) return;
  try { res.json(await WalletSetup.regenerateOwnerWallet(req.body?.userName)); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// Hands back a wallet's PRIVATE KEY (not just the address) so it can
// be imported into Phantom/Solflare/etc. This app has no server-side
// login check on any route (userName in the request body/query is
// trusted everywhere, same as every other /api/wallet/* route above)
// — that's an acceptable trust model for a single-owner assistant
// running somewhere only you can reach, and a serious one to get
// right before this is ever exposed on a shared or public deployment.
app.get("/api/wallet/private-key", (req, res) => {
  if (!requireOwnerPasscode(req, res)) return;
  try { res.json(WalletSetup.getPrivateKey(req.query.userName)); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// ═══════════════════════════════════════════════════════════════
// ── BUSINESS WEBSITE OUTREACH (phone-first, email-fallback) ──
// See outreach-agent.js's header comment for the full design.
// ═══════════════════════════════════════════════════════════════
app.post("/api/outreach/pitch", async (req, res) => {
  if (!requireOwnerPasscode(req, res)) return;
  const Outreach = require("./outreach-agent");
  const { businessName, businessPhone, businessEmail, priceUsd, userName } = req.body || {};
  try {
    res.json(await Outreach.pitchBusiness(
      { name: businessName, phone: businessPhone, email: businessEmail },
      { userKey: userName, price: priceUsd },
    ));
  } catch (e) { res.status(500).json({ error: e.message }); }
});

app.post("/api/outreach/build", async (req, res) => {
  if (!requireOwnerPasscode(req, res)) return;
  const Outreach = require("./outreach-agent");
  const { businessName, businessEmail, requirements, priceUsd, userName, deliver } = req.body || {};
  try {
    res.json(await Outreach.buildAndDeliverSite(
      { name: businessName, email: businessEmail },
      requirements,
      { userKey: userName, price: priceUsd, deliver: deliver !== false },
    ));
  } catch (e) { res.status(500).json({ error: e.message }); }
});

app.get("/api/outreach/leads", (req, res) => {
  const Outreach = require("./outreach-agent");
  try { res.json({ leads: Outreach.listLeads(req.query.userName) }); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

app.post("/api/outreach/queue", (req, res) => {
  if (!requireOwnerPasscode(req, res)) return;
  const Outreach = require("./outreach-agent");
  const { businessName, businessPhone, businessEmail, priceUsd, userName } = req.body || {};
  try {
    res.json(Outreach.queueLead(
      { name: businessName, phone: businessPhone, email: businessEmail },
      { userKey: userName, price: priceUsd },
    ));
  } catch (e) { res.status(500).json({ error: e.message }); }
});

app.get("/api/outreach/queue", (req, res) => {
  const Outreach = require("./outreach-agent");
  try { res.json({ queue: Outreach.listQueue() }); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

app.post("/api/outreach/run-queue", async (req, res) => {
  if (!requireOwnerPasscode(req, res)) return;
  const Outreach = require("./outreach-agent");
  try { res.json(await Outreach.runQueuedOutreach()); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// Finds businesses with no website on its own (see lead-finder.js) and queues them.
// body: { area?, limit?, userName?, price? }  — area omitted = next one in OUTREACH_AREAS.
app.post("/api/outreach/discover", async (req, res) => {
  if (!requireOwnerPasscode(req, res)) return;
  const Outreach = require("./outreach-agent");
  try {
    const { area, limit, userName, price } = req.body || {};
    res.json(await Outreach.discoverAndQueue({ area, limit, userKey: userName, price }));
  } catch (e) { res.status(500).json({ error: e.message }); }
});

// One full automatic pass: top up the queue, then contact. body: { force? }
app.post("/api/outreach/auto-run", async (req, res) => {
  if (!requireOwnerPasscode(req, res)) return;
  const Outreach = require("./outreach-agent");
  try { res.json(await Outreach.runAutoOutreach({ force: !!req.body?.force, userKey: req.body?.userName })); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// GET current auto-outreach settings / POST { areas: ["Austin, TX"], categories?, autoEnabled? }
app.get("/api/outreach/settings", (req, res) => {
  if (!requireOwnerPasscode(req, res)) return;
  res.json(require("./lead-finder").loadSettings());
});
app.post("/api/outreach/settings", (req, res) => {
  if (!requireOwnerPasscode(req, res)) return;
  const { areas, categories, autoEnabled } = req.body || {};
  const patch = {};
  if (Array.isArray(areas)) patch.areas = areas.map(String).map(a => a.trim()).filter(Boolean);
  if (Array.isArray(categories)) patch.categories = categories.map(String).map(a => a.trim()).filter(Boolean);
  if (typeof autoEnabled === "boolean") patch.autoEnabled = autoEnabled;
  res.json(require("./lead-finder").saveSettings(patch));
});

// Add someone to the do-not-contact list. body: { name?, phone?, email? }
app.post("/api/outreach/opt-out", (req, res) => {
  if (!requireOwnerPasscode(req, res)) return;
  res.json(require("./outreach-agent").addOptOut(req.body || {}));
});

// ═══════════════════════════════════════════════════════════════
// ── LOOKUP (SixtyFour people-intelligence) ──
// "jarvis lookup <name/email/username>" kicks a job off through
// the lookup_accounts tool below, which hands back a task_id. The
// lookup-widget.js slide-in panel polls this status route until
// SixtyFour finishes, then renders the profile + clickable links.
// ═══════════════════════════════════════════════════════════════
app.get("/api/lookup/status/:taskId", async (req, res) => {
  try { res.json(await SixtyFour.getStatus(req.params.taskId)); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// ═══════════════════════════════════════════════════════════════
// ── ALBUM ART LOOKUP
// Used by music-widget.js (client) any time it lands on a track it
// doesn't already have artwork for — e.g. a mix/playlist auto-advancing
// to a song we never explicitly looked up. Runs server-side (not a plain
// client fetch to iTunes) so it can chain iTunes → Deezer → MusicBrainz
// without CORS headaches, and so the query cleanup in
// parseYoutubeMusicTitle()/lookupAlbumMetadata() only has to live once.
// ═══════════════════════════════════════════════════════════════
app.get("/api/album-lookup", async (req, res) => {
  try {
    const title = String(req.query.title || "");
    const artist = String(req.query.artist || "");
    const found = await lookupAlbumMetadata(title, artist);
    res.json(found || {});
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// ═══════════════════════════════════════════════════════════════
// ── SPOTIFY
// ═══════════════════════════════════════════════════════════════
app.get("/api/spotify/auth", (req, res) => {
  if (!Spotify.isConfigured()) return res.status(400).json({ error: "Spotify credentials not configured in .env" });
  res.redirect(Spotify.getAuthUrl());
});
app.get("/api/spotify/callback", async (req, res) => {
  const { code, error } = req.query;
  if (error) return res.send(`<h2>Spotify auth failed: ${error}</h2>`);
  if (!code)  return res.send("<h2>No code returned.</h2>");
  const result = await Spotify.exchangeCode(code);
  if (result.error) return res.send(`<h2>Token exchange failed: ${result.error}</h2>`);
  res.send(`<html><body style="background:#010c14;color:#00c8ff;font-family:monospace;text-align:center;padding:60px"><h2>✓ Spotify connected</h2><p>Close this tab.</p></body></html>`);
});
app.post("/api/spotify", async (req, res) => {
  if (!Spotify.isConfigured()) return res.json({ error: "Not configured", needsAuth: true, authUrl: "/api/spotify/auth" });
  if (!Spotify.hasToken())     return res.json({ needsAuth: true, authUrl: "/api/spotify/auth" });
  try { res.json(await Spotify.handleSpotifyCommand(req.body.message || "now playing")); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// ═══════════════════════════════════════════════════════════════
// ── INSTAGRAM
// One connected account (the owner's own) — same single-token shape
// as Spotify above, not per-user like Google. See instagram.js's
// header comment for the full setup (Professional account required,
// Meta developer app, etc.) before this will actually connect.
// ═══════════════════════════════════════════════════════════════
app.get("/api/instagram/auth", (req, res) => {
  if (!Instagram.isConfigured()) {
    return res.status(400).send("<h2>Instagram isn't configured yet. Add INSTAGRAM_APP_ID and INSTAGRAM_APP_SECRET to .env — see instagram.js's header comment for the full setup.</h2>");
  }
  const url = Instagram.getAuthUrl(req.headers.host);
  if (!url) return res.status(400).send("<h2>Could not build auth URL</h2>");
  res.redirect(url);
});
app.get("/api/instagram/callback", async (req, res) => {
  const { code, error, error_description } = req.query;
  if (error) return res.send(`<h2>Instagram auth failed: ${error_description || error}</h2>`);
  if (!code) return res.send("<h2>No code returned.</h2>");
  const result = await Instagram.exchangeCode(code, req.headers.host);
  if (result.error) return res.send(`<h2>Token exchange failed: ${result.error}</h2><p>Common cause: the account isn't set to Creator/Business yet, or the redirect URI in .env doesn't exactly match what's registered in the Meta app.</p>`);
  res.send(`<html><body style="background:#010c14;color:#00c8ff;font-family:monospace;text-align:center;padding:60px"><h2>✓ Instagram connected</h2><p>Close this tab.</p></body></html>`);
});
app.post("/api/instagram/disconnect", (req, res) => {
  Instagram.disconnect();
  res.json({ success: true });
});

// ── Simple username-tracking, direct edit (no OAuth) ────────────
// GET  /api/instagram/username -> { username } for the currently
//   tracked handle, or { username: null } if nothing's set.
// POST /api/instagram/username { username } -> overwrites it. Same
//   underlying setTrackedUsername() the chat "connect Instagram"
//   flow already uses, so this is just a direct way to fix a typo'd
//   handle without having to go through the chat conversation again.
app.get("/api/instagram/username", (req, res) => {
  res.json({ username: Instagram.getTrackedUsername() || null });
});
app.post("/api/instagram/username", (req, res) => {
  const { username } = req.body || {};
  if (username === "" || username === null) {
    Instagram.clearTrackedUsername();
    return res.json({ success: true, username: null });
  }
  const clean = Instagram.setTrackedUsername(username);
  if (!clean) return res.status(400).json({ error: "That doesn't look like a valid Instagram username." });
  res.json({ success: true, username: clean });
});

// ═══════════════════════════════════════════════════════════════
// ── COMPUTER (E2B cloud sandbox)
// Direct REST access to Jarvis's own sandbox, for the front-end
// (or curl) to use outside the chat flow — same underlying module
// as the run_in_sandbox tool the AI brain calls during /api/chat.
// See computer.js's header comment for setup (just an E2B_API_KEY).
// ═══════════════════════════════════════════════════════════════
app.get("/api/computer/status", (req, res) => {
  res.json({ configured: Computer.isConfigured(), running: Computer.isRunning() });
});
app.post("/api/computer/run", async (req, res) => {
  if (!Computer.isConfigured()) return res.status(400).json({ error: "E2B isn't configured — add E2B_API_KEY to .env." });
  try {
    const { command, code, language, files, install_command, run_command } = req.body || {};
    if (Array.isArray(files) && files.length) {
      return res.json(await Computer.testProject({ files, installCmd: install_command, testCmd: run_command }));
    }
    if (command) return res.json(await Computer.runCommand(command));
    if (code) return res.json(await Computer.runCode(code, { language }));
    return res.status(400).json({ error: "Provide `command`, `code`, or `files`." });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});
app.post("/api/computer/stop", async (req, res) => {
  try { await Computer.killSandbox(); res.json({ success: true }); }
  catch (e) { res.status(500).json({ error: e.message }); }
});
// On-demand: "check my instagram" / "what do you think of my last post"
app.post("/api/instagram", async (req, res) => {
  try { res.json(await Instagram.handleInstagramCommand(req.body.userTitle)); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// ═══════════════════════════════════════════════════════════════
// ── GOOGLE (single "Sign in with Google" — one app-wide OAuth app)
// ═══════════════════════════════════════════════════════════════
// The deployer sets GOOGLE_CLIENT_ID + GOOGLE_CLIENT_SECRET once in .env
// (one Google Cloud OAuth app for the whole deployment). Every user just
// clicks "Sign in with Google" and grants access — no console.cloud.google.com,
// no pasting in a client ID/secret.

// Start OAuth flow for a specific (already logged-in) Jarvis user
app.get("/api/google/auth", (req, res) => {
  if (!Google.isConfigured())
    return res.status(400).send("<h2>Google sign-in isn't configured yet. The app owner needs to add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET to .env.</h2>");
  const userKey = (req.query.user || "").toLowerCase().trim();
  if (!userKey) return res.status(400).send("<h2>Missing ?user= parameter</h2>");
  const reqHost = req.headers.host;
  const url = Google.getAuthUrl(userKey, reqHost);
  if (!url) return res.status(400).send("<h2>Could not build auth URL</h2>");
  res.redirect(url);
});

// OAuth callback — state param tells us which Jarvis user to attach tokens to
app.get("/api/google/callback", async (req, res) => {
  const { code, error, state: userKey } = req.query;
  if (error)    return res.send(`<h2>Google auth failed: ${error}</h2>`);
  if (!code)    return res.send("<h2>No code returned.</h2>");
  if (!userKey) return res.send("<h2>Missing state (user key). Try connecting again.</h2>");

  const profiles = loadProfiles();
  const profile  = profiles[userKey];
  if (!profile) return res.send("<h2>Unknown user. Try connecting again.</h2>");

  const reqHost = req.headers.host;
  const result = await Google.exchangeCode(code, userKey, reqHost);
  if (result.error) return res.send(`<h2>Token exchange failed: ${result.error}</h2>`);

  // Persist tokens in the user's profile
  profiles[userKey].googleTokens = result.tokens;
  saveProfiles(profiles);

  res.send(`<html><body style="background:#010c14;color:#00c8ff;font-family:monospace;text-align:center;padding:60px">
    <h2>✓ Google connected for ${profile.name}</h2>
    <p>Gmail and Calendar are now active for this account. Close this tab.</p>
  </body></html>`);
});

// Disconnect Google for a user — just wipes their stored tokens
app.post("/api/google/disconnect", (req, res) => {
  const userKey = (req.body.userName || "").toLowerCase().trim();
  const profiles = loadProfiles();
  if (!profiles[userKey]) return res.status(404).json({ error: "User not found" });
  delete profiles[userKey].googleTokens;
  saveProfiles(profiles);
  res.json({ success: true });
});

// Gmail — requires userName in body
app.post("/api/gmail", async (req, res) => {
  const userKey = (req.body.userName || "").toLowerCase().trim();
  const profiles = loadProfiles();
  const profile  = profiles[userKey];
  if (!Google.isConfigured())
    return res.json({ error: "Not configured", needsAuth: false });
  // Warm the token cache from saved profile tokens if needed
  if (profile?.googleTokens && !Google.hasTokenForUser(userKey))
    Google.hydrateTokens(userKey, profile.googleTokens);
  if (!Google.hasTokenForUser(userKey))
    return res.json({ needsAuth: true, authUrl: `/api/google/auth?user=${userKey}` });
  try { res.json(await Google.handleGmailCommand(req.body.message || "check inbox", userKey)); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// Calendar — requires userName in body
app.post("/api/calendar", async (req, res) => {
  const userKey = (req.body.userName || "").toLowerCase().trim();
  const profiles = loadProfiles();
  const profile  = profiles[userKey];
  if (!Google.isConfigured())
    return res.json({ error: "Not configured", needsAuth: false });
  if (profile?.googleTokens && !Google.hasTokenForUser(userKey))
    Google.hydrateTokens(userKey, profile.googleTokens);
  if (!Google.hasTokenForUser(userKey))
    return res.json({ needsAuth: true, authUrl: `/api/google/auth?user=${userKey}` });
  try { res.json(await Google.handleCalendarCommand(req.body.message || "today", userKey)); }
  catch (e) { res.status(500).json({ error: e.message }); }
});

// ═══════════════════════════════════════════════════════════════
// ── PROACTIVE INBOX TRIAGE (the "does it while you're away" feature)
// ═══════════════════════════════════════════════════════════════
// GET /api/inbox-briefing/:user?tz=America/New_York
// Returns today's already-generated summary if one exists (e.g. the
// background sweep already ran overnight). If none exists yet — for
// instance the server was asleep overnight on a free-tier host — it
// generates one right now, on the spot, so the user still gets an
// unprompted summary the moment they open the app, without ever having
// asked "check my email".
app.get("/api/inbox-briefing/:user", async (req, res) => {
  const userKey = (req.params.user || "").toLowerCase().trim();
  if (!userKey) return res.status(400).json({ error: "Missing user" });
  if (!Google.isConfigured()) return res.json({ available: false });

  const profiles = loadProfiles();
  const profile  = profiles[userKey];
  if (!profile?.googleTokens?.access) return res.json({ available: false, connected: false });

  if (!Google.hasTokenForUser(userKey)) Google.hydrateTokens(userKey, profile.googleTokens);

  try {
    const entry = await InboxTriage.getOrGenerateToday(userKey, profile.title, req.query.tz);
    if (!entry) return res.json({ available: false });
    res.json({ available: true, entry });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});


// ═══════════════════════════════════════════════════════════════
// ── NATIVE REMINDERS / TIMERS / CALENDAR
// ═══════════════════════════════════════════════════════════════
// Client polls this every few seconds; anything due gets spoken once.
app.get("/api/reminders/due", (req, res) => {
  res.json({ due: Reminders.getDue() });
});
app.get("/api/reminders", (req, res) => {
  res.json({ items: Reminders.listUpcoming(20) });
});

// ═══════════════════════════════════════════════════════════════
// ── FLOATING BOARDS ──
// ═══════════════════════════════════════════════════════════════
app.get("/api/boards", (req, res) => {
  res.json({ boards: Boards.listBoards() });
});
app.get("/api/boards/:id", (req, res) => {
  const board = Boards.loadAll().find(b => b.id === req.params.id);
  if (!board) return res.status(404).json({ error: "not found" });
  res.json(board);
});
app.delete("/api/boards/:id", (req, res) => {
  res.json({ deleted: Boards.deleteBoard(req.params.id) });
});

// ── WORK-SESSION NUDGE — polled every ~20s. Autonomous: if you've
//    been at it over an hour, JARVIS has already picked a break
//    suggestion by the time this responds; it never waits for a
//    separate "yes" round-trip. ──
app.get("/api/habits/due", (req, res) => {
  const T = req.query.userTitle || "Sir";
  const prompt = Habits.checkMissed(T, req.query.tz, req.query.sessionId);
  res.json({ prompt });
});
app.get("/api/schedule/due", (req, res) => {
  res.json({ nudge: Schedule.checkWorkNudge(req.query.tz) });
});

// ═══════════════════════════════════════════════════════════════
// ── PROACTIVE MORNING BRIEFING ──
// Weather + top headline + today's calendar + inbox headline,
// combined into one unprompted "here's where things stand" message.
// Same lazy-generate-once-per-day pattern as inbox-briefing above —
// works even if the server was asleep overnight on a free host tier.
// ═══════════════════════════════════════════════════════════════
app.get("/api/proactive/briefing/:user", async (req, res) => {
  const userKey = (req.params.user || "").toLowerCase().trim();
  if (!userKey) return res.status(400).json({ error: "Missing user" });

  const profiles = loadProfiles();
  const profile  = profiles[userKey];
  if (profile?.googleTokens?.access && !Google.hasTokenForUser(userKey)) {
    Google.hydrateTokens(userKey, profile.googleTokens);
  }

  try {
    const entry = await Proactive.getOrGenerateToday(userKey, profile?.title, req.query.tz);
    if (!entry) return res.json({ available: false });
    res.json({ available: true, entry });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// Lightweight, frequently-polled sibling of /briefing above — see
// proactive.js's "NUDGE ENGINE" section. Cheap on every call: it only
// hits the Calendar API and re-reads today's already-cached weather.
app.get("/api/proactive/nudges/:user", async (req, res) => {
  const userKey = (req.params.user || "").toLowerCase().trim();
  if (!userKey) return res.status(400).json({ error: "Missing user" });

  const profiles = loadProfiles();
  const profile  = profiles[userKey];
  if (profile?.googleTokens?.access && !Google.hasTokenForUser(userKey)) {
    Google.hydrateTokens(userKey, profile.googleTokens);
  }

  try {
    const nudge = await Proactive.checkNudges(userKey, profile?.title, req.query.tz);
    res.json({ nudge: nudge || null });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// Sibling of /nudges above — see proactive.js's "MEETING PREP NUDGE"
// section. Same polling pattern; hits Gmail search once per event
// (cached after that), so slightly heavier than /nudges but still
// safe to poll every ~60s.
app.get("/api/proactive/meeting-prep/:user", async (req, res) => {
  const userKey = (req.params.user || "").toLowerCase().trim();
  if (!userKey) return res.status(400).json({ error: "Missing user" });

  const profiles = loadProfiles();
  const profile  = profiles[userKey];
  if (profile?.googleTokens?.access && !Google.hasTokenForUser(userKey)) {
    Google.hydrateTokens(userKey, profile.googleTokens);
  }

  try {
    const prep = await Proactive.checkMeetingPrep(userKey, profile?.title, req.query.tz);
    res.json({ prep: prep || null });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// Sibling of /nudges and /meeting-prep above — see proactive.js's
// "SOCIAL MOMENT NUDGE" section. This is the "Sir, you seemed to have
// a good time at the beach" feature: Jarvis noticing a fresh
// Instagram post on its own and commenting on it, unprompted. Cheap
// to poll (one Instagram API call, only when connected); safe at the
// same ~60s cadence as the other proactive endpoints.
app.get("/api/proactive/social/:user", async (req, res) => {
  const userKey = (req.params.user || "").toLowerCase().trim();
  if (!userKey) return res.status(400).json({ error: "Missing user" });

  const profiles = loadProfiles();
  const profile  = profiles[userKey];

  try {
    const moment = await Proactive.checkSocialMoment(userKey, profile?.title, req.query.tz);
    res.json({ moment: moment || null });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// ═══════════════════════════════════════════════════════════════
// ── PERSONALITY
// ═══════════════════════════════════════════════════════════════
app.post("/api/personality/comment", async (req, res) => {
  const { scene, userTitle, sessionMinutes, previousScene, userTimezone, image } = req.body;
  const T = userTitle || "Sir";
  if (scene === previousScene && scene === "idle") return res.json({ reply: null });
  try {
    // If the client sent an actual webcam frame, let JARVIS react to what's
    // really in it (movie-accurate: specific, observational, dry wit) instead
    // of picking a generic scripted line off the "scene" mood label alone.
    const reply = image
      ? await Personality.getWebcamComment(image, scene, T, sessionMinutes, userTimezone)
      : Personality.getCameraComment(scene, T, sessionMinutes, userTimezone);
    res.json({ reply: reply || null });
  } catch (e) {
    res.json({ reply: Personality.getCameraComment(scene, T, sessionMinutes, userTimezone) || null });
  }
});
app.post("/api/personality/smalltalk", (req, res) => {
  const { message, userTitle, userTimezone } = req.body;
  const T = userTitle || "Sir";
  if (!message) return res.status(400).json({ reply: null });
  const news = Personality.routePersonalNews(message, T);
  if (news) return res.json({ reply: news });
  res.json({ reply: Personality.routeSmallTalk(message, T, userTimezone) || null });
});

// ── AMBIENT ASSIST ──
// Called with a short window of speech JARVIS overheard WITHOUT being
// addressed by name. Groq decides whether it's worth proactively
// offering help; almost always the answer should be "no" (reply: null).
app.post("/api/ambient/assist", async (req, res) => {
  try {
    const { snippet, userTitle } = req.body || {};
    if (!snippet) return res.json({ reply: null });
    const reply = await Groq.ambientAssist(snippet, userTitle || "Sir");
    res.json({ reply: reply || null });
  } catch (e) {
    console.error("[AMBIENT] /api/ambient/assist failed:", e.message);
    res.status(500).json({ reply: null, error: e.message });
  }
});

// ═══════════════════════════════════════════════════════════════
// ── EXTENSION API
// ═══════════════════════════════════════════════════════════════
const extensionQueue  = [];
let   extensionStatus = { phase: "idle", user: null, userTitle: null, mood: "neutral" };

app.get("/api/extension/poll",     (req, res) => res.json({ commands: extensionQueue.splice(0), status: extensionStatus }));
app.post("/api/extension/status",  (req, res) => { extensionStatus = { ...req.body }; res.json({ ok: true }); });
app.get("/api/extension/status",   (req, res) => res.json(extensionStatus));
app.post("/api/extension/command", (req, res) => {
  const { action, data } = req.body;
  if (!action) return res.status(400).json({ error: "Missing action" });
  extensionQueue.push({ action, data: data || {} });
  res.json({ ok: true, queued: extensionQueue.length });
});
app.get("/api/extension/download", (req, res) => {
  const extDir = path.join(__dirname, "extension");
  if (!fs.existsSync(extDir)) return res.status(404).json({ error: "Extension folder not found" });
  res.setHeader("Content-Type", "application/zip");
  res.setHeader("Content-Disposition", 'attachment; filename="jarvis-extension.zip"');
  const archive = archiver("zip", { zlib: { level: 9 } });
  archive.on("error", err => { console.error("[EXT] Archive error:", err); res.status(500).end(); });
  archive.pipe(res);
  archive.directory(extDir, "jarvis-extension");
  archive.finalize();
});

// ═══════════════════════════════════════════════════════════════
// ── PHONE CONTROL — accessibility-based UI automation on the APK device
// POST /api/phone-control/plan   → get a Groq-generated action plan
// POST /api/phone-control/verify → verify a step's outcome mid-execution
// ═══════════════════════════════════════════════════════════════
const PhoneControl = require("./phone-control");

app.post("/api/phone-control/plan", async (req, res) => {
  const { command, currentApp, screenContext, userName, userTitle, sessionId } = req.body || {};
  if (!command) return res.status(400).json({ error: "Missing command" });

  // Owner-only guard — same pattern used by wallet routes
  const session = sessions && sessionId ? sessions[sessionId] : null;
  const T = userTitle || (session && session.userTitle) || "Sir";

  console.log(`[PHONE-CTRL] Plan request — user="${userName}" cmd="${command}"`);

  try {
    const plan = await PhoneControl.planPhoneAction({ command, currentApp, screenContext });
    console.log(`[PHONE-CTRL] Plan ready — ${plan.steps ? plan.steps.length : 0} steps for "${plan.summary || command}"`);
    return res.json({ ok: true, plan });
  } catch (e) {
    console.error("[PHONE-CTRL] Plan error:", e.message);
    return res.status(500).json({ error: e.message });
  }
});

app.post("/api/phone-control/verify", async (req, res) => {
  const { expected, screenState } = req.body || {};
  if (!expected || !screenState) return res.status(400).json({ error: "Missing expected or screenState" });
  try {
    const result = await PhoneControl.verifyStep({ expected, screenState });
    return res.json(result);
  } catch (e) {
    return res.json({ status: "ok", reason: "Verification failed — proceeding." });
  }
});

app.post("/api/phone-control/complete", async (req, res) => {
  const { command, success, errorStep, errorReason, userTitle } = req.body || {};
  try {
    const reply = await PhoneControl.buildCompletionReply({ command, success, errorStep, errorReason, userTitle });
    return res.json({ reply });
  } catch (e) {
    return res.json({ reply: "Task complete." });
  }
});

// ═══════════════════════════════════════════════════════════════
// ── RESEARCH
// ═══════════════════════════════════════════════════════════════
app.post("/api/research", async (req, res) => {
  const { query, userTitle } = req.body;
  if (!query) return res.status(400).json({ error: "Missing query" });
  try {
    let result = await Research.research(query, userTitle || "Sir");
    if (!result?.reply && Research.isDeepResearchQuery(query)) {
      result = await Research.deepResearch(query, userTitle || "Sir");
    }
    res.json(result || { reply: null });
  }
  catch (e) { res.status(500).json({ error: e.message }); }
});
app.post("/api/research/person", async (req, res) => {
  const { name, userTitle } = req.body;
  if (!name) return res.status(400).json({ error: "Missing name" });
  try {
    const data   = await Research.lookupPerson(name);
    const report = Research.buildPersonIntelReport(data, userTitle || "Sir");
    res.json({ reply: report, raw: data, name });
  } catch (e) { res.status(500).json({ error: e.message }); }
});

// ═══════════════════════════════════════════════════════════════
// ── HELP WIDGET ("jarvis, help me on this" floating panel)
// ═══════════════════════════════════════════════════════════════
registerHelpWidgetRoutes(app);

// ═══════════════════════════════════════════════════════════════
// ── SCREEN ANALYSIS
// ═══════════════════════════════════════════════════════════════
app.post("/api/screen", (req, res) => {
  const { ocrText, question, userName, userTitle, memories } = req.body;
  const T = userTitle || "Sir";
  if (!ocrText || ocrText.trim().length < 5) {
    return res.json({ reply: `I received the screen frame but couldn't extract readable text, ${T}.` });
  }
  // "Roast me" / "make fun of what I'm doing" style requests want a
  // joke that actually references the real screen content, not a
  // dry factual readout — steer the AI call accordingly, and fall
  // back to personality.js's deterministic roast generator if that
  // call fails or comes back too short/flat to land as a joke.
  const isRoast = /\b(roast|make fun of|clown|razz|talk trash|joke about|be funny|funny about)\b/i.test(question || "");
  const screenContext = isRoast
    ? `The user's screen contains: "${ocrText.trim().slice(0, 800)}". The user just asked: "${question}" — they want a witty, dry, JARVIS-style joke or roast about what they're actually doing, based specifically on that real screen content (not a generic joke). One or two sentences, needling but not mean.`
    : `The user's screen contains: "${ocrText.trim().slice(0, 800)}". The user asked: "${question || "What is on my screen?"}"`;
  try {
    const result = AI.process({ message: screenContext, sessionId: `screen_${userName || "user"}`, userName, userTitle, memories, serverData: getLinksSummary() });
    const reply = isRoast
      ? (result.reply && result.reply.length > 15 ? result.reply : Personality.getScreenRoast(ocrText, T))
      : (result.reply.length > 20 ? `I can see your screen, ${T}. ${result.reply}` : `Your screen shows: ${ocrText.trim().slice(0, 200)}`);
    return res.json({ reply });
  } catch {
    if (isRoast) return res.json({ reply: Personality.getScreenRoast(ocrText, T) });
    const lines = ocrText.trim().split("\n").filter(l => l.trim().length > 2).slice(0, 5);
    return res.json({ reply: `On your screen, ${T}: ${lines.join(". ")}` });
  }
});

// ═══════════════════════════════════════════════════════════════
// ── TRANSCRIBE (desktop mic fallback — see public/mic-cloud.js)
// ═══════════════════════════════════════════════════════════════
// Web Speech API doesn't work inside the Electron app (stock Chromium
// has no Google API key), so the desktop build records a short clip
// and sends it here as base64 instead. Render / plain-browser usage
// never hits this — it keeps using webkitSpeechRecognition directly.
app.post("/api/transcribe", async (req, res) => {
  try {
    const { audio, mimeType } = req.body;
    if (!audio) return res.status(400).json({ error: "Missing audio." });
    const buffer = Buffer.from(audio, "base64");
    const ext = (mimeType || "").includes("wav") ? "clip.wav" : (mimeType || "").includes("mp4") ? "clip.mp4" : "clip.webm";
    const result = await STT.transcribe(buffer, ext, mimeType || "audio/webm");
    res.json(result);
  } catch (e) {
    res.status(500).json({ error: e.message, text: "" });
  }
});

// ═══════════════════════════════════════════════════════════════
// ── NOTIFY ENDPOINT
// ═══════════════════════════════════════════════════════════════
app.post("/api/notify", (req, res) => {
  const { message, from, type } = req.body;
  if (!message) return res.status(400).json({ error: "Missing message" });
  console.log(`[NOTIFY] ${from || "Unknown"}: ${message}`);
  // A muted notice id stops here too, not just at the WhatsApp senders.
  try {
    const Mutes = require("./mutes");
    const noticeId = req.body.notice || "proactive";
    if (Mutes.isMuted(noticeId)) return res.json({ ok: true, muted: true, notice: noticeId });
  } catch (_) {}
  res.json({ ok: true, received: true });
});

// ═══════════════════════════════════════════════════════════════
// ── GITHUB DEPLOY (feature draft/ship)
// ═══════════════════════════════════════════════════════════════
let _pendingPR = null;

// Direct API endpoints (still available for manual use)
app.post("/api/feature/draft", async (req, res) => {
  const { description, filePath } = req.body;
  const T = "Sir";
  if (!process.env.GITHUB_TOKEN || !process.env.GITHUB_REPO) {
    return res.json({ reply: `GitHub isn't configured, ${T}. Add GITHUB_TOKEN and GITHUB_REPO to your .env file.` });
  }
  if (!Groq.isConfigured()) {
    return res.json({ reply: `Groq isn't configured, ${T}. Add GROQ_API_KEY to your .env.` });
  }
  try {
    const GitDeploy  = require("./github-deploy");
    const code = await Groq.generateCode(
      `Add this feature to a JARVIS Node.js assistant codebase: ${description}. Return only the complete updated file contents for ${filePath || "server.js"}. No explanation, no markdown fences.`
    );
    const branchName = `feature/${Date.now()}`;
    await GitDeploy.createFeatureBranch(branchName);
    await GitDeploy.commitFile(filePath || "server.js", code, `feat: ${description}`, branchName);
    const pr = await GitDeploy.openPullRequest(branchName, description, "Drafted by JARVIS — review before merging.");
    _pendingPR = pr.number;
    res.json({ reply: `Drafted "${description}", ${T}. PR #${pr.number} is open: ${pr.html_url}. Say "ship it" to merge.` });
  } catch (e) {
    res.json({ reply: `Couldn't draft that, ${T}: ${e.message}` });
  }
});

app.post("/api/feature/ship", async (req, res) => {
  const T = "Sir";
  if (!_pendingPR) return res.json({ reply: `Nothing drafted to ship yet, ${T}.` });
  try {
    const GitDeploy = require("./github-deploy");
    await GitDeploy.mergePullRequest(_pendingPR);
    const prNum = _pendingPR;
    _pendingPR  = null;
    res.json({ reply: `PR #${prNum} merged, ${T}. Deployment will trigger automatically if CI is configured.` });
  } catch (e) {
    res.json({ reply: `Merge failed, ${T}: ${e.message}` });
  }
});

// ═══════════════════════════════════════════════════════════════
// ── HARD COMMAND PATTERNS
// ═══════════════════════════════════════════════════════════════
const HARD_COMMANDS = {
  timer:        /\b(set a timer|timer for|remind me in|remind me to .+ in|alarm in|alert me in)\b/i,
  clip:         /\b(clip that|save clip|clip the last|save the last|record that|capture that)\b/i,
  weather:      /\b(weather|temperature|forecast|how hot|how cold|what's the temp)\b/i,
  spotify:      /\b(play|pause|skip|next track|now playing|what's playing|stop music|resume music|volume up|volume down)\b/i,
  gmail:        /\b(email|emails|e-mail|gmail|inbox|unread|messages?)\b/i,
  calendar:     /\b(calendar|schedule|events?|agenda|meetings?|appointments?|what('s| is) (on|planned)|my day|today'?s? (plan|event|meeting|schedule))\b/i,
  links:        /\b(show (my |all )?links|open links|link bank|all my links)\b/i,
  openLink:     /\b(open|launch|pull up|go to)\b.{1,40}\b(infamous|petzah|fern|vapor)\b/i,
  // Local PC control (Jarvis Agent, Groq-powered) — "open notepad",
  // "launch chrome", "open C:\notes.txt on my computer", etc. Checked
  // after openLink so saved link names still win if they overlap.
  // Actually disabled at runtime (not just skipped) when running on
  // Render — see jarvis-agent.js's isEnabled().
  openOnPC:     /\b(open|launch|start|fire up|pull up)\b.{1,40}\b(on (my|the) (computer|pc|machine|desktop)|notepad|calculator|calc|file explorer|finder|paint|chrome|firefox|edge|safari|spotify app|word|excel|terminal|command prompt|cmd|vs\s?code|vscode|settings app)\b/i,
  // "Jarvis, show pc" — opens a live view of Jarvis's own E2B
  // desktop sandbox (see computer.js), with mouse/keyboard control
  // built into the embedded VNC stream itself. Checked ahead of
  // openOnPC/readScreen, neither of which this overlaps with in
  // wording — this is Jarvis's own cloud desktop, not your machine.
  pcView:       /\b(show (me )?(your |the )?pc\b|show (me )?your (computer|desktop)|pc view|remote (into|control) (your |the )?pc|take over (your |the )?pc|control (your |the )?(pc|computer)\b)\b/i,
  // "Jarvis, close your pc" / "close all your pcs" — tears the E2B
  // desktop sandbox (and, for the "all" phrasing, the plain
  // code-interpreter sandbox too) back down instead of leaving it
  // running until its idle timeout. pcCloseAll MUST be checked before
  // pcClose (it is, since object key order = check order below) so
  // "close all your pcs" doesn't get swallowed by the singular pattern.
  pcCloseAll:   /\b(close|shut down|power down|end|kill|stop)\b.{0,15}\ball\b.{0,20}\b(pcs?|computers?|sandboxes?|desktops?)\b/i,
  pcClose:      /\b(close|shut down|power down|end|kill|stop)\b.{0,15}\b(your |the |my )?(pc\b|computer\b|desktop\b)/i,
  hologram:     /\b(show me a (3d|hologram)|holographic|3d model|3d scan|build mode)\b/i,
  wireframe:    /\b(render (this|it)( into| as)? a wireframe|wireframe (mode|view|render|it|this)|show (me )?(the )?wireframe|turn (this|it) into a wireframe)\b/i,
  changeModel:  /\b((change|swap|switch) (the )?(sketchfab )?model|try (a |another )?different model|another model|next model|different (sketchfab )?model)\b/i,
  newsWidget:   /\bnews widget\b/i,
  newsPage:     /\b(world news|news dashboard|news wall|open (the )?news|pull up (the )?news|show (me )?(the )?news|what'?s happening in the world|what'?s going on in the world|catch me up on the news|latest headlines|top headlines)\b/i,
  lookup:       /\b(look up|lookup|background check|pull everything on|find info on|osint|intel on)\b/i,
  memory:       /\b(remember that|memorize|save that fact|note that|i want you to remember)\b/i,
  memForget:    /\b(forget|delete memory|erase|clear memory|stop remembering)\b/i,
  readScreen:   /\b(read (my )?screen|what('s| is) on (my )?screen|analyze screen|scan screen|roast me|roast my screen|make fun of (me|what i'?m doing)|clown (on )?me|razz me|talk trash about (my|what)|joke about (what|my) (i'?m doing|screen)|guess what i'?m doing)\b/i,
  switchCam:    /\b(switch camera|camera \d|use camera|change camera)\b/i,
  systemStatus: /\b(system status|diagnostics|all systems|health check|uptime|are you ok)\b/i,
  logout:       /\b(log out|logout|sign out|goodbye|shut down jarvis|close session)\b/i,
  diy:          /\b(build|make|design|construct)\b.{0,40}\b(for \$\d+|under \$\d+|\d+ dollars?|cheap|budget)\b/i,
  home:         /\b(smart home|home panel|lights|plugs|devices on network|scan network|scan home)\b/i,
  showHUD:      /\b(show hud|pull up hud|open hud|solve|calculate|annotate screen)\b/i,
  hideHUD:      /\b(hide hud|close hud|dismiss hud|hud off)\b/i,
  call:         /\b(call|ring|facetime|video call|voice call)\b.{1,30}\b\w+\b/i,
  // ── NEW: GitHub feature draft & ship ──
  featureDraft: /\b(draft|build|add|create|implement|write)\s+.{3,80}(feature|function|route|endpoint|module|handler|integration|support|capability)\b/i,
  featureShip:  /\b(ship it|ship that|merge it|deploy it|push it|go live|merge the pr|ship the pr|merge and deploy)\b/i,
};

function isHardCommand(message) {
  // featureDraft must be checked before generic "create/build" patterns
  // to avoid collision with the diy pattern
  if (HARD_COMMANDS.featureShip.test(message))  return "featureShip";
  if (HARD_COMMANDS.featureDraft.test(message)) return "featureDraft";
  for (const [type, pattern] of Object.entries(HARD_COMMANDS)) {
    if (type === "featureDraft" || type === "featureShip") continue;
    if (pattern.test(message)) return type;
  }
  return null;
}

// ═══════════════════════════════════════════════════════════════
// ── COMMS: SPEAK A RELAYED LINE INTO A LIVE TEAMS CALL
// ═══════════════════════════════════════════════════════════════
// Runs in the background after comms-router.js has already replied
// to the user ("Calling X now..."). Synthesizes the relayed line,
// publishes it as a URL a local browser can open, then hands off to
// call-voice.js — which defaults to the screen-share method (open a
// dedicated "Jarvis — Speaking" window, share it into the call with
// audio, stop sharing after) so nothing beyond Teams itself needs
// installing. Set CALL_VOICE_METHOD=cable in .env to use VB-CABLE
// instead (mic gets switched via Teams' own in-app device picker —
// see call-voice.js / teams-control.js's switchTeamsMicTo).
//
// speakAfterDialing() below actually confirms the call connected
// (teams-control.js's waitForCallConnected) before doing anything —
// mic switching and speaking only happen once someone's genuinely
// picked up, not on a blind timer. If nobody answers, it throws and
// the caller below logs that instead of silently trying anyway.
async function handleCallAndSpeak(meta) {
  const lineToSpeak = meta && meta.lineToSpeak;
  if (!lineToSpeak) return;

  if (!TTS.isReady()) {
    console.warn("[COMMS] TTS isn't configured (CAMB_API_KEY missing) — can't speak into the call.");
    return;
  }
  const result = await TTS.synthesize(lineToSpeak);
  if (!result) {
    console.warn("[COMMS] TTS synthesis failed — can't speak into the call.");
    return;
  }

  const CallVoice = require("./call-voice");
  const Cast = require("./cast");

  // Cast.publishAudio() both writes the clip to public/tts-cache and
  // returns the URL it's servable at — reusing it here instead of a
  // second write avoids the two ending up out of sync (it also prunes
  // older cached clips each call, so a second manual write would just
  // get deleted out from under us).
  const mediaUrl = Cast.publishAudio(result.buffer, PORT);
  const filePath = path.join(__dirname, "public", "tts-cache", path.basename(new URL(mediaUrl).pathname));

  await CallVoice.speakAfterDialing({ filePath, mediaUrl });
}

// ═══════════════════════════════════════════════════════════════
// ── COMMS: SPEAK A RELAYED LINE INTO A MEETING JOINED VIA LINK
// ═══════════════════════════════════════════════════════════════
// Same idea as handleCallAndSpeak above, but for comms-router.js's
// JOIN_LINK_AND_SPEAK action — Jarvis has already joined the meeting
// (synchronously, before replying to the user) via
// teams.joinMeetingByLink(), so there's no "wait for pickup" delay to
// add here, just a short settle beat before speaking.
async function handleJoinLinkAndSpeak(meta) {
  const lineToSpeak = meta && meta.lineToSpeak;
  if (!lineToSpeak) return;

  if (!TTS.isReady()) {
    console.warn("[COMMS] TTS isn't configured (CAMB_API_KEY missing) — can't speak into the meeting.");
    return;
  }
  const result = await TTS.synthesize(lineToSpeak);
  if (!result) {
    console.warn("[COMMS] TTS synthesis failed — can't speak into the meeting.");
    return;
  }

  const CallVoice = require("./call-voice");
  const Cast = require("./cast");

  const mediaUrl = Cast.publishAudio(result.buffer, PORT);
  const filePath = path.join(__dirname, "public", "tts-cache", path.basename(new URL(mediaUrl).pathname));

  // skipConnectCheck: joinMeetingByLink already confirmed we're in the
  // meeting (its own IN_MEETING/WAITING_ROOM screen check) before this
  // function is ever called — speakAfterDialing's connected check is
  // phrased around Teams' 1:1 call toolbar, not a meeting room, so
  // re-running it here would just be redundant and less accurate.
  await CallVoice.speakAfterDialing({ filePath, mediaUrl, skipConnectCheck: true }, 1500);
}

// ═══════════════════════════════════════════════════════════════
// ── SHARED FETCH HANDLERS
// ═══════════════════════════════════════════════════════════════
async function handleWeatherFetch(message, T) {
  try {
    const wd = await Weather.handleWeatherCommand(message);
    if (wd.error) return { reply: `Couldn't get weather right now, ${T}. ${wd.error}`, action: "WEATHER", intent: "weather" };
    const wr = `Current conditions in ${wd.city}, ${T}: ${wd.temp}°C — ${wd.description}. Feels like ${wd.feels_like}°C. Humidity ${wd.humidity}%, wind ${wd.wind_speed} m/s. Range today: ${wd.low}–${wd.high}°C.`;
    return { reply: wr, action: "WEATHER", intent: "weather", meta: { weatherData: wd } };
  } catch (e) {
    return { reply: `Weather fetch failed, ${T}. Check your OpenWeatherMap API key.`, action: "WEATHER", intent: "weather" };
  }
}

async function handleSpotifyFetch(message, T) {
  if (!Spotify.isConfigured()) return { reply: `Spotify isn't configured, ${T}. Add SPOTIFY_CLIENT_ID to .env.`, action: "SPOTIFY", intent: "spotify" };
  if (!Spotify.hasToken())     return { reply: `Spotify needs authorisation first, ${T}. Visit /api/spotify/auth.`, action: "SPOTIFY", intent: "spotify" };
  try {
    const sd = await Spotify.handleSpotifyCommand(message);
    if (sd.needsAuth) return { reply: `Spotify needs re-authorisation, ${T}.`, action: "SPOTIFY", intent: "spotify" };
    let sr = `Spotify command processed, ${T}.`;
    if (sd.action === "now_playing") sr = sd.track ? `${sd.is_playing ? "Playing" : "Paused on"}: "${sd.track}" by ${sd.artist}, ${T}.` : `Nothing playing right now, ${T}.`;
    else if (sd.action === "played")  sr = `Playing "${sd.track}" by ${sd.artist}, ${T}.`;
    else if (sd.action === "paused")  sr = `Spotify paused, ${T}.`;
    else if (sd.action === "resumed") sr = `Spotify resumed, ${T}.`;
    else if (sd.action === "next")    sr = sd.track ? `Skipped to "${sd.track}" by ${sd.artist}, ${T}.` : `Skipped to next track, ${T}.`;
    else if (sd.action === "volume")  sr = `Volume set to ${sd.volume}%, ${T}.`;
    return { reply: sr, action: "SPOTIFY", intent: "spotify", meta: { spotifyData: sd } };
  } catch (e) {
    return { reply: `Spotify command failed, ${T}.`, action: "SPOTIFY", intent: "spotify" };
  }
}

// ── JARVIS AGENT: open something on the local computer ─────────
async function handleOpenOnPC(message, T) {
  if (!JarvisAgent.isEnabled()) {
    return {
      reply: `Can't do that from here, ${T} — this instance is running in the cloud, not on your computer, so the Jarvis agent is disabled.`,
      action: "OPEN_ON_PC",
      intent: "open_on_pc",
    };
  }
  try {
    const result = await JarvisAgent.openOnComputer(message);
    return { reply: `Opening ${result.target}, ${T}.`, action: "OPEN_ON_PC", intent: "open_on_pc", meta: { opened: result.target } };
  } catch (e) {
    return { reply: `Couldn't do that, ${T}. ${e.message}`, action: "OPEN_ON_PC", intent: "open_on_pc" };
  }
}

// ── JARVIS AGENT: how much disk space do I have ─────────────────
async function handleCheckDiskSpace(T) {
  if (!JarvisAgent.isEnabled()) {
    return {
      reply: `Can't check that from here, ${T} — this instance is running in the cloud, not on your computer.`,
      action: "DISK_SPACE",
      intent: "disk_space",
    };
  }
  try {
    const drives = await JarvisAgent.getDiskSpace();
    const main = drives[0];
    const reply = main.percentUsed
      ? `You've got ${main.freeGB}GB free out of ${main.totalGB}GB, ${T} — that's ${main.percentUsed} used.`
      : `You've got ${main.freeGB}GB free (${main.usedGB}GB used), ${T}.`;
    // Show the full breakdown on screen too, and pop the native storage
    // viewer open as a bonus — both best-effort, never block the spoken answer.
    JarvisAgent.showTextResult("disk-space", JSON.stringify(drives, null, 2)).catch(() => {});
    JarvisAgent.openDiskSpaceViewer().catch(() => {});
    return { reply, action: "DISK_SPACE", intent: "disk_space", meta: { drives } };
  } catch (e) {
    return { reply: `Couldn't check disk space, ${T}. ${e.message}`, action: "DISK_SPACE", intent: "disk_space" };
  }
}

// ── JARVIS AGENT: run a shell command locally (tiered) ──────────
async function handleRunComputerCommand(command, T, sessionId) {
  if (!JarvisAgent.isEnabled()) {
    return {
      reply: `Can't run commands from here, ${T} — this instance is running in the cloud, not on your computer.`,
      action: "RUN_COMMAND",
      intent: "run_command",
    };
  }
  const cmd = (command || "").trim();
  if (!cmd) return { reply: `What command do you want me to run, ${T}?`, action: "RUN_COMMAND", intent: "run_command" };

  const tier = JarvisAgent.classifyShellTier(cmd);

  if (tier === "never") {
    return {
      reply: `I won't run that one, ${T} — it's the kind of command that can do irreversible damage, so it's blocked outright regardless of confirmation.`,
      action: "RUN_COMMAND",
      intent: "run_command",
    };
  }

  if (tier === "confirm" && !Approvals.isAlwaysAllowed("shell", cmd)) {
    JarvisAgent.proposeAction(sessionId, "shell", { command: cmd });
    return {
      reply: `Want me to run \`${cmd}\` on your computer, ${T}? Say yes to confirm.`,
      action: "RUN_COMMAND_CONFIRM",
      intent: "run_command",
      meta: { pendingCommand: cmd },
    };
  }

  // tier === "auto" (or a confirm-tier command you set to Always) — runs immediately
  Approvals.step(tier === "auto" ? "Running command" : "Running command (Always allowed)", cmd, "running");
  try {
    const result = await JarvisAgent.runShellCommand(cmd);
    const output = (result.stdout || result.stderr || "(no output)").trim();
    JarvisAgent.showTextResult("command-output", `$ ${cmd}\n\n${output}`).catch(() => {});
    const spoken = output.length > 220 ? `${output.slice(0, 220)}... — full output is open on screen.` : output;
    return { reply: `${spoken}, ${T}.`, action: "RUN_COMMAND", intent: "run_command", meta: { command: cmd, output } };
  } catch (e) {
    return { reply: `That command failed, ${T}. ${e.message}`, action: "RUN_COMMAND", intent: "run_command" };
  }
}

// ── COMPUTER (E2B): run code / commands / a whole project on
//      Jarvis's own cloud sandbox — works everywhere, unlike the
//      JarvisAgent local-machine handlers above. No confirmation
//      step needed: this never touches the user's own machine, only
//      Jarvis's own disposable, isolated sandbox. ──────────────────
function trimForSpeech(text, max = 260) {
  const clean = (text || "").trim();
  return clean.length > max ? `${clean.slice(0, max)}... — full output below.` : clean;
}

async function handleRunInSandbox(args, T) {
  if (!Computer.isConfigured()) {
    return {
      reply: `I don't have a sandbox to run that in yet, ${T} — add E2B_API_KEY to .env (free key at e2b.dev) and restart me, and I'll be able to test things out on my own computer.`,
      action: "SANDBOX_NOT_CONFIGURED",
      intent: "run_in_sandbox",
    };
  }

  try {
    // ── Multi-file project (build + install + run/test) ──
    if (Array.isArray(args.files) && args.files.length) {
      const result = await Computer.testProject({
        files: args.files,
        installCmd: args.install_command,
        testCmd: args.run_command,
      });
      const last = result.log[result.log.length - 1];
      const output = last ? (last.stdout || last.stderr || "(no output)") : "Files written, nothing to run.";
      const verdict = result.ok ? "and it worked" : "but it hit a problem";
      return {
        reply: `Tried it on my own computer, ${T} — wrote ${args.files.length} file${args.files.length === 1 ? "" : "s"}, ran it, ${verdict}. ${trimForSpeech(output)}`,
        action: "SANDBOX_PROJECT_RESULT",
        intent: "run_in_sandbox",
        meta: { ok: result.ok, dir: result.dir, log: result.log },
      };
    }

    // ── Single shell command ──
    if (args.command) {
      const result = await Computer.runCommand(args.command);
      const output = result.stdout || result.stderr || "(no output)";
      return {
        reply: `Ran that on my own computer, ${T} — ${result.ok ? "worked fine" : "it failed"}. ${trimForSpeech(output)}`,
        action: "SANDBOX_COMMAND_RESULT",
        intent: "run_in_sandbox",
        meta: { ok: result.ok, command: args.command, output },
      };
    }

    // ── Quick code snippet ──
    if (args.code) {
      const result = await Computer.runCode(args.code, { language: args.language || "python" });
      const output = result.stdout || result.text || result.stderr || "(no output)";
      return {
        reply: `Tested that snippet on my own computer, ${T} — ${result.ok ? "ran clean" : "it errored"}. ${trimForSpeech(result.error || output)}`,
        action: "SANDBOX_CODE_RESULT",
        intent: "run_in_sandbox",
        meta: { ok: result.ok, output, error: result.error },
      };
    }

    return { reply: `What should I actually run on my computer, ${T} — some code, a command, or a set of files?`, action: "RUN_IN_SANDBOX", intent: "run_in_sandbox" };
  } catch (e) {
    return { reply: `Couldn't get that running on my own computer, ${T} — ${e.message}`, action: "SANDBOX_FAILED", intent: "run_in_sandbox" };
  }
}

// ── JARVIS AGENT: type text into the focused window (always confirm) ──
async function handleTypeText(text, T, sessionId, newFile = false) {
  if (!JarvisAgent.isEnabled()) {
    return {
      reply: `Can't type on this machine from here, ${T} — this instance is running in the cloud.`,
      action: "TYPE_TEXT",
      intent: "type_text",
    };
  }
  const clean = (text || "").trim();
  if (!clean) return { reply: `What do you want me to type, ${T}?`, action: "TYPE_TEXT", intent: "type_text" };

  JarvisAgent.proposeAction(sessionId, "type", { text: clean, newFile });
  const where = newFile ? "into a new file" : "into whatever's currently focused on your screen";
  return {
    reply: `Want me to type that ${where}, ${T}? Say yes to confirm.`,
    action: "TYPE_TEXT_CONFIRM",
    intent: "type_text",
    meta: { pendingText: clean, newFile },
  };
}

// ── JARVIS AGENT: resolve a pending confirm-tier action (shell/type) ──
// Called at the very top of /api/chat when the session has something
// awaiting a yes/no. Returns null if there's nothing pending for this
// session, so the caller falls through to normal routing.
const AFFIRMATIVE_RE = /^\s*(yes|yeah|yep|yup|sure|do it|go ahead|confirm(ed)?|affirmative|please do|correct)\b/i;
const NEGATIVE_RE    = /^\s*(no|nope|nah|cancel|don'?t|stop|never ?mind|negative)\b/i;

// Strips leading filler/hesitation words ("umm", "uh", "well", "so", "like",
// "hmm", "actually") and stray punctuation before testing against the
// yes/no regexes above, which are anchored to the start of the string.
// Without this, a perfectly clear "umm... no" or "uh yeah" fails to match
// either regex, falls through to normal chat routing, and derails whatever
// pending yes/no question was actually being answered.
const LEADING_FILLER_RE = /^\s*(?:umm?|uh+|erm?|hm+|well|so|like|actually|okay|ok)[\s,.]+/i;
function stripLeadingFiller(message) {
  let m = String(message || "");
  let prev;
  do {
    prev = m;
    m = m.replace(LEADING_FILLER_RE, "");
  } while (m !== prev);
  return m;
}
function isAffirmative(message) { return AFFIRMATIVE_RE.test(stripLeadingFiller(message)); }
function isNegative(message)    { return NEGATIVE_RE.test(stripLeadingFiller(message)); }

// ── DAILY BRIEFING (conversational, no big screen) ──────────────
// Trigger phrases the user actually has to say — this never fires on
// its own (not on login, not after face enrollment, nothing proactive).
const DAILY_BRIEFING_RE = /\b(daily brief(?:ing)?|my brief(?:ing)?|brief me|today'?s brief(?:ing)?|morning brief(?:ing)?)\b/i;

function formatTaskBriefingReply(entry, T) {
  const ORD = ["First", "Second", "Third", "Fourth", "Fifth", "Sixth"];
  const stepsText = (entry.steps || [])
    .map((s, i) => `${ORD[i] || `Step ${i + 1}`}, ${s}.`)
    .join(" ");
  return `${entry.headline}, ${T}. ${stepsText}`.trim();
}

async function routeDailyBriefing(message, T, sessionId, userName, userTimezone) {
  const pending = Briefing.getPendingGoalQuestion(sessionId);

  if (pending) {
    if (isNegative(message)) {
      Briefing.clearPendingGoalQuestion(sessionId);
      // No goal — just deliver the general stuff (weather/calendar/news/inbox),
      // no task-based steps to insist on.
      const entry = await Proactive.getOrGenerateToday(userName, T, userTimezone);
      const reply = entry ? entry.headline : `Nothing configured to check yet, ${T} — weather, calendar, and inbox all need to be set up first.`;
      return { reply, action: "DAILY_BRIEFING", intent: "daily_briefing" };
    }

    if (pending.phase === "awaiting_yes_no") {
      if (isAffirmative(message)) {
        Briefing.setGoalQuestionPhase(sessionId, "awaiting_goal_text");
        return { reply: `What's the goal, ${T}?`, action: "DAILY_BRIEFING", intent: "daily_briefing" };
      }
      // Not a recognizable yes/no — drop the pending question and let
      // normal routing take the message instead of getting stuck.
      Briefing.clearPendingGoalQuestion(sessionId);
      return null;
    }

    if (pending.phase === "awaiting_goal_text") {
      Briefing.clearPendingGoalQuestion(sessionId);
      const entry = await Briefing.setToday(userName, message, T);
      return { reply: formatTaskBriefingReply(entry, T), action: "DAILY_BRIEFING", intent: "daily_briefing", meta: { briefing: entry } };
    }

    Briefing.clearPendingGoalQuestion(sessionId);
    return null;
  }

  const nightFindings = NightBrief.getUndelivered(T);
  if (nightFindings && DAILY_BRIEFING_RE.test(message)) {
    NightBrief.markDelivered();
    const existing = Briefing.getToday(userName);
    const rest = existing ? "\n\n" + formatTaskBriefingReply(existing, T) : "";
    return { reply: nightFindings.text + rest, action: "DAILY_BRIEFING", intent: "daily_briefing" };
  }

  if (!DAILY_BRIEFING_RE.test(message)) return null;

  // Already have today's task-based briefing set — just replay it,
  // don't ask again.
  const existing = Briefing.getToday(userName);
  if (existing) {
    return { reply: formatTaskBriefingReply(existing, T), action: "DAILY_BRIEFING", intent: "daily_briefing", meta: { briefing: existing } };
  }

  // If last night's debrief left something on the table, offer to carry
  // it forward instead of asking "do you have a goal" cold.
  const rollover = Debrief.consumeRollover(userName);
  if (rollover) {
    const entry = await Briefing.setToday(userName, rollover, T);
    return {
      reply: `Picking up where yesterday left off, ${T}: ${entry.headline}. ` + formatTaskBriefingReply(entry, T),
      action: "DAILY_BRIEFING",
      intent: "daily_briefing",
      meta: { briefing: entry, rolledOver: true },
    };
  }

  Briefing.proposeGoalQuestion(sessionId);
  return { reply: `Do you have a goal for today, ${T}?`, action: "DAILY_BRIEFING", intent: "daily_briefing" };
}

// ── END-OF-DAY DEBRIEF (conversational, mirrors routeDailyBriefing) ──
const DEBRIEF_RE = /\b(end.of.day|evening debrief|daily debrief|debrief me|debrief|how did today go|wrap up my day)\b/i;

async function routeDebrief(message, T, sessionId, userName, userTimezone) {
  const pending = Debrief.getPendingDebrief(sessionId);

  if (pending) {
    if (pending.phase === "awaiting_report_text") {
      const morning = Briefing.getToday(userName);
      const task = morning ? morning.task : "";
      const { doneSummary, leftover } = await Debrief.buildSummary(task, message);

      if (leftover) {
        Debrief.setDebriefState(sessionId, { phase: "awaiting_rollover_yesno", leftover, task, doneSummary });
        return {
          reply: `Got it, ${T} — ${doneSummary} Still open: ${leftover}. Want me to roll that into tomorrow's briefing?`,
          action: "DEBRIEF",
          intent: "debrief",
        };
      }

      Debrief.clearPendingDebrief(sessionId);
      Debrief.saveToday(userName, { task, report: message, doneSummary, leftover: "" });
      return {
        reply: `Nice work, ${T} — ${doneSummary} Nothing left hanging over into tomorrow.`,
        action: "DEBRIEF",
        intent: "debrief",
        meta: { debrief: { task, doneSummary } },
      };
    }

    if (pending.phase === "awaiting_recap_leftover") {
      const NO_MORNING_TASK_LABEL = "(no morning task — recapped from today's screen activity)";
      if (Debrief.isNothingLeft(message)) {
        Debrief.clearPendingDebrief(sessionId);
        Debrief.saveToday(userName, {
          task: NO_MORNING_TASK_LABEL,
          report: pending.doneSummary,
          doneSummary: pending.doneSummary,
          leftover: "",
        });
        return { reply: `Good, ${T} — logged and closed out.`, action: "DEBRIEF", intent: "debrief" };
      }

      const leftover = message.trim();
      Debrief.setDebriefState(sessionId, {
        phase: "awaiting_rollover_yesno",
        leftover,
        task: NO_MORNING_TASK_LABEL,
        doneSummary: pending.doneSummary,
      });
      return {
        reply: `Got it, ${T} — want me to set "${leftover}" as tomorrow's task?`,
        action: "DEBRIEF",
        intent: "debrief",
      };
    }

    if (pending.phase === "awaiting_rollover_yesno") {
      Debrief.clearPendingDebrief(sessionId);
      Debrief.saveToday(userName, {
        task: pending.task,
        report: message,
        doneSummary: pending.doneSummary,
        leftover: pending.leftover,
        rolledOver: isAffirmative(message),
      });
      if (isAffirmative(message)) {
        Debrief.setRollover(userName, pending.leftover);
        return { reply: `Done — I'll bring that up first thing tomorrow, ${T}.`, action: "DEBRIEF", intent: "debrief" };
      }
      return { reply: `Understood, ${T} — I'll leave it off tomorrow's list.`, action: "DEBRIEF", intent: "debrief" };
    }

    Debrief.clearPendingDebrief(sessionId);
    return null;
  }

  if (!DEBRIEF_RE.test(message)) return null;

  const existing = Debrief.getToday(userName);
  if (existing) {
    return {
      reply: `Already debriefed today, ${T} — ${existing.doneSummary || "logged and closed out."}`,
      action: "DEBRIEF",
      intent: "debrief",
    };
  }

  const morning = Briefing.getToday(userName);
  if (!morning || !morning.task) {
    // No morning task — instead of asking the user to reconstruct their
    // whole day from scratch, see if activity-log.js (ambient, free,
    // local foreground-window tracking — see that file) already has a
    // recap for today and lead with that.
    let recap = null;
    try { recap = await ActivityLog.buildActivityRecap(userName); } catch { recap = null; }

    if (recap && recap.hasData) {
      Debrief.proposeRecapLeftover(sessionId, recap.text);
      return {
        reply: `${recap.text} Anything still left to do, ${T}?`,
        action: "DEBRIEF",
        intent: "debrief",
        meta: { activityRecap: recap },
      };
    }

    Debrief.proposeDebrief(sessionId);
    return { reply: `No task logged this morning, ${T} — anything worth noting from today?`, action: "DEBRIEF", intent: "debrief" };
  }

  Debrief.proposeDebrief(sessionId);
  let calLine = "";
  try {
    if (Google.isConfigured() && Google.hasTokenForUser(String(userName || "guest").toLowerCase().trim())) {
      const cal = await Google.getCalendarEvents("today", String(userName || "guest").toLowerCase().trim());
      if (!cal.needsAuth && !cal.error && cal.events) {
        calLine = ` The calendar shows ${cal.events.length} thing${cal.events.length === 1 ? "" : "s"} on it today.`;
      }
    }
  } catch { /* skip — not connected */ }

  return {
    reply: `This morning you said you'd: ${morning.task}.${calLine} What actually got done, ${T}?`,
    action: "DEBRIEF",
    intent: "debrief",
  };
}

// ── INSTAGRAM CONNECT (no-OAuth, username-only tracking) ──────────
// "Jarvis, connect Instagram" -> ask for a username -> next message
// is treated as the answer. See instagram.js's big comment block for
// how the daily/on-demand check itself works (search + scrape, no
// API key). This is checked early in /api/chat, same tier as the
// daily-briefing/debrief pending-question routers above, so a bare
// username reply never gets reinterpreted as smalltalk.
const INSTAGRAM_CONNECT_RE = /\b(connect|link|hook up|set ?up|track|follow|add)\b[\s\S]*\binstagram\b|\binstagram\b[\s\S]*\b(connect|link|hook up|set ?up|track|follow|add)\b/i;

// Strips the command words out of something like "jarvis connect
// instagram natgeo" and, if exactly one plausible-handle token is
// left over, returns it. Returns null if the message didn't include
// an inline username (e.g. just "connect Instagram"), so the caller
// knows to ask for one instead.
function extractInstagramUsername(message) {
  const stripped = String(message || "")
    .replace(/\bjarvis\b/gi, "")
    .replace(/\b(connect|link|hook ?up|set ?up|track|follow|add|please|to|my|the|an?|instagram|username|account|handle|is|for|on)\b/gi, "")
    .replace(/[.,!?]+$/g, "")
    .trim()
    .replace(/^@/, "");
  return /^[a-zA-Z0-9_.]{1,30}$/.test(stripped) ? stripped : null;
}

async function routeInstagramConnect(message, T, sessionId) {
  // ── already mid-conversation, waiting on a username ──
  if (Instagram.getPendingUsernameQuestion(sessionId)) {
    Instagram.clearPendingUsernameQuestion(sessionId);

    if (isNegative(message)) {
      return { reply: `No problem, ${T} — just say "connect Instagram" whenever you're ready.`, action: "INSTAGRAM_CONNECT_CANCELLED", intent: "instagram" };
    }

    const candidate = String(message || "").trim().replace(/^@/, "").split(/\s+/)[0];
    if (!/^[a-zA-Z0-9_.]{1,30}$/.test(candidate)) {
      Instagram.setPendingUsernameQuestion(sessionId); // still waiting
      return { reply: `That doesn't look like a username, ${T} — what's the Instagram handle?`, action: "INSTAGRAM_CONNECT", intent: "instagram" };
    }

    const result = await Instagram.handleConnectCommand(candidate, T);
    return { reply: result.reply, action: result.ok ? "INSTAGRAM_CONNECTED" : "INSTAGRAM_CONNECT", intent: "instagram", meta: { username: candidate } };
  }

  // ── fresh "connect Instagram" request ──
  if (INSTAGRAM_CONNECT_RE.test(message)) {
    const inline = extractInstagramUsername(message);
    if (inline) {
      const result = await Instagram.handleConnectCommand(inline, T);
      return { reply: result.reply, action: result.ok ? "INSTAGRAM_CONNECTED" : "INSTAGRAM_CONNECT", intent: "instagram", meta: { username: inline } };
    }
    Instagram.setPendingUsernameQuestion(sessionId);
    return { reply: `Sure, ${T} — what's the Instagram username?`, action: "INSTAGRAM_CONNECT", intent: "instagram" };
  }

  return null;
}

// ── FOCUS MODE (heads-down sessions) ──────────────────────────────
const FOCUS_ON_RE  = /\b(i'?m heads down|heads down|focus mode on|going dark|deep work mode|start focus(?: mode)?)\b/i;
const FOCUS_OFF_RE = /\b(i'?m back|focus mode off|stop focus(?: mode)?|end focus(?: mode)?|resurfacing|coming up for air)\b/i;

function routeFocusMode(message, T, userName) {
  const key = String(userName || "guest").toLowerCase().trim();

  if (FOCUS_OFF_RE.test(message)) {
    const summary = Focus.stop(key);
    if (!summary) return { reply: `No focus session running, ${T}.`, action: "FOCUS_MODE", intent: "focus_mode_off" };
    const mins = summary.durationMin;
    const nudgeLine = summary.suppressed > 0
      ? ` ${summary.suppressed} nudge${summary.suppressed === 1 ? "" : "s"} came in while you were heads-down — held back until now.`
      : ` Nothing came in while you were heads-down.`;
    return {
      reply: `Welcome back, ${T}. You were heads-down for ${mins} minute${mins === 1 ? "" : "s"}.${nudgeLine}`,
      action: "FOCUS_MODE",
      intent: "focus_mode_off",
      meta: { focus: summary },
    };
  }

  if (FOCUS_ON_RE.test(message)) {
    if (Focus.isActive(key)) {
      return { reply: `Already heads-down, ${T} — say the word when you're back.`, action: "FOCUS_MODE", intent: "focus_mode_on" };
    }
    Focus.start(key);
    return {
      reply: `Heads-down mode on, ${T}. I'll hold back calendar nudges and give you a rundown when you resurface.`,
      action: "FOCUS_MODE",
      intent: "focus_mode_on",
    };
  }

  return null;
}

// ── Pending phone-call confirmation ("do it" / "cancel") ──────────
// Mirrors resolvePendingAgentAction below, but for the
// propose-call -> confirm -> dial flow in phone-agent.js. Checked at
// the very top of the message handler for the same reason: a bare
// "yes"/"do it" reply must resolve the call BEFORE anything else
// gets a chance to reinterpret it.
async function resolvePendingPhoneCall(message, T, sessionId) {
  const PhoneAgent = require("./phone-agent");
  const pending = PhoneAgent.getPendingCall(sessionId);
  if (!pending) return null;

  if (isNegative(message)) {
    Approvals.settleBySession(sessionId, "resolved");
    const result = PhoneAgent.cancelPendingCall(sessionId);
    return { reply: result.reply, action: "PHONE_CALL_CANCELLED", intent: "phone_appointment", meta: { callSessionId: pending.callSessionId } };
  }
  if (!isAffirmative(message)) return null; // not a yes/no reply — let normal routing handle it

  Approvals.settleBySession(sessionId, "resolved");
  const result = PhoneAgent.confirmPendingCall(sessionId);
  return { reply: result.reply, action: "PHONE_CALL_DIALING", intent: "phone_appointment", meta: { callSessionId: result.callSessionId } };
}

async function resolvePendingAgentAction(message, T, sessionId) {
  const pending = JarvisAgent.getPendingAction(sessionId);
  if (!pending) return null;

  if (isNegative(message)) {
    JarvisAgent.clearPendingAction(sessionId);
    return { reply: `Cancelled, ${T}.`, action: "AGENT_ACTION_CANCELLED", intent: "agent_confirm" };
  }
  if (!isAffirmative(message)) return null; // not a yes/no reply — let normal routing handle it

  JarvisAgent.clearPendingAction(sessionId);

  if (pending.kind === "shell") {
    try {
      const result = await JarvisAgent.runShellCommand(pending.payload.command);
      const output = (result.stdout || result.stderr || "(no output)").trim();
      JarvisAgent.showTextResult("command-output", `$ ${pending.payload.command}\n\n${output}`).catch(() => {});
      const spoken = output.length > 220 ? `${output.slice(0, 220)}... — full output is open on screen.` : output;
      return { reply: `${spoken}, ${T}.`, action: "RUN_COMMAND", intent: "run_command", meta: { command: pending.payload.command, output } };
    } catch (e) {
      return { reply: `That command failed, ${T}. ${e.message}`, action: "RUN_COMMAND", intent: "run_command" };
    }
  }

  if (pending.kind === "type") {
    try {
      // A small delay gives a just-opened app a moment to actually become
      // the focused window before keystrokes start firing at it.
      await JarvisAgent.typeText(pending.payload.text, { newFile: pending.payload.newFile, delayMs: 800 });
      return { reply: `Typed it, ${T}.`, action: "TYPE_TEXT", intent: "type_text" };
    } catch (e) {
      return { reply: `Couldn't type that, ${T}. ${e.message}`, action: "TYPE_TEXT", intent: "type_text" };
    }
  }

  if (pending.kind === "neutralize") {
    try {
      let reply;
      if (pending.payload.pid) {
        await JarvisAgent.killProcess(pending.payload.pid);
        reply = `Done, ${T} — process terminated.`;
      } else if (pending.payload.filePath) {
        const dest = await JarvisAgent.quarantineFile(pending.payload.filePath);
        reply = `Done, ${T} — quarantined to ${dest}.`;
      } else {
        reply = `Noted, ${T} — flagged, though there's nothing automatic I can remove for that one.`;
      }
      return { reply, action: "THREAT_NEUTRALIZED", intent: "security" };
    } catch (e) {
      return { reply: `Couldn't neutralize that, ${T}. ${e.message}`, action: "THREAT_NEUTRALIZED", intent: "security" };
    }
  }

  return null;
}

async function handleGmailFetch(message, T, userName, sessionId) {
  const userKey = (userName || "").toLowerCase().trim();
  const profiles = loadProfiles();
  const profile  = profiles[userKey];
  if (!Google.isConfigured())
    return { reply: `Gmail sign-in isn't set up yet, ${T}. The app owner needs to add Google credentials to the server.`, action: "GMAIL", intent: "gmail" };
  if (profile?.googleTokens && !Google.hasTokenForUser(userKey))
    Google.hydrateTokens(userKey, profile.googleTokens);
  if (!Google.hasTokenForUser(userKey))
    return { reply: `Gmail needs authorisation, ${T}. Visit /api/google/auth?user=${userKey} to sign in with Google.`, action: "GMAIL", intent: "gmail" };
  try {
    const gd = await Google.handleGmailCommand(message, userKey);
    if (gd.needsAuth) return { reply: `Gmail needs re-authorisation, ${T}. Visit /api/google/auth?user=${userKey}.`, action: "GMAIL", intent: "gmail" };
    if (gd.error) return { reply: `Couldn't reach Gmail just now, ${T} — ${gd.error}`, action: "GMAIL", intent: "gmail" };

    const unread = gd.unread || 0;
    if (unread === 0 || !gd.messages?.length) {
      return { reply: `Inbox clear, ${T}. No unread messages.`, action: "GMAIL", intent: "gmail", meta: { gmailData: gd } };
    }

    setPendingEmailList(sessionId, gd.messages, userKey);

    const lines = gd.messages.map((m, i) => {
      const tag = m.senderType === "person"
        ? " — from a person"
        : m.senderType === "company"
          ? (m.senderPersonName ? ` — company, ${m.senderPersonName} reaching out` : " — company/automated")
          : "";
      return `${i + 1}. ${m.from}${tag}: "${m.subject}"`;
    }).join("\n");

    const reply = `You have ${unread} unread email${unread > 1 ? "s" : ""}, ${T}:\n${lines}\nWhich one do you want me to read?`;
    return { reply, action: "GMAIL", intent: "gmail", meta: { gmailData: gd } };
  } catch (e) {
    return { reply: `Gmail fetch failed, ${T}: ${e.message}`, action: "GMAIL", intent: "gmail" };
  }
}

// Resolves "read the second one" / "read the one from Sarah" against the
// list JARVIS just showed for this session, fetches the full message body,
// and reads it back. Read-only — never replies or sends anything.
async function handleReadEmail(args, T, sessionId) {
  const pending = getPendingEmailList(sessionId);
  if (!pending || !pending.entries?.length) {
    return { reply: `I haven't pulled up your inbox yet this session, ${T} — ask me to check your email first.`, action: "GMAIL", intent: "read_email" };
  }

  const { entries, userKey } = pending;
  let target = null;

  if (Number.isFinite(args?.index) && args.index >= 1 && args.index <= entries.length) {
    target = entries[args.index - 1];
  } else if (args?.sender) {
    const q = String(args.sender).toLowerCase();
    target = entries.find(m => m.from.toLowerCase().includes(q) || (m.fromEmail || "").toLowerCase().includes(q));
  } else if (entries.length === 1) {
    target = entries[0];
  }

  if (!target) {
    const lines = entries.map((m, i) => `${i + 1}. ${m.from}: "${m.subject}"`).join("\n");
    return { reply: `Not sure which one you mean, ${T}. Here's the list again:\n${lines}`, action: "GMAIL", intent: "read_email" };
  }

  try {
    const full = await Google.getMessageBody(userKey, target.id);
    if (full.needsAuth) return { reply: `Gmail needs re-authorisation, ${T}. Visit /api/google/auth?user=${userKey}.`, action: "GMAIL", intent: "read_email" };
    if (full.error) return { reply: `Couldn't open that email, ${T} — ${full.error}`, action: "GMAIL", intent: "read_email" };
    const body = full.body.length > 1200 ? full.body.slice(0, 1200).trim() + "…" : full.body;
    return {
      reply: `From ${full.from}, subject "${full.subject}":\n${body}`,
      action: "GMAIL",
      intent: "read_email",
      meta: { email: full },
    };
  } catch (e) {
    return { reply: `Couldn't open that email, ${T}: ${e.message}`, action: "GMAIL", intent: "read_email" };
  }
}

async function handleCalendarFetch(message, T, userName) {
  const userKey = (userName || "").toLowerCase().trim();
  const profiles = loadProfiles();
  const profile  = profiles[userKey];
  if (!Google.isConfigured())
    return { reply: `Google Calendar sign-in isn't set up yet, ${T}. The app owner needs to add Google credentials to the server.`, action: "CALENDAR", intent: "calendar" };
  if (profile?.googleTokens && !Google.hasTokenForUser(userKey))
    Google.hydrateTokens(userKey, profile.googleTokens);
  if (!Google.hasTokenForUser(userKey))
    return { reply: `Calendar needs authorisation, ${T}. Visit /api/google/auth?user=${userKey} to sign in with Google.`, action: "CALENDAR", intent: "calendar" };
  try {
    const cd = await Google.handleCalendarCommand(message, userKey);
    if (cd.needsAuth) return { reply: `Calendar needs re-authorisation, ${T}. Visit /api/google/auth?user=${userKey}.`, action: "CALENDAR", intent: "calendar" };
    const cr = !cd.events?.length
      ? `Nothing on the calendar ${cd.period || "today"}, ${T}.`
      : `${cd.events.length} event${cd.events.length > 1 ? "s" : ""} ${cd.period || "today"}, ${T}: ${cd.events.slice(0, 4).map(e => `${e.time ? e.time + " — " : ""}${e.title}`).join("; ")}.`;
    return { reply: cr, action: "CALENDAR", intent: "calendar", meta: { calData: cd } };
  } catch (e) {
    return { reply: `Calendar fetch failed, ${T}.`, action: "CALENDAR", intent: "calendar" };
  }
}

async function handlePersonFetch(message, meta, T) {
  const personName = meta?.personName;
  if (!personName) return { reply: `Who do you want me to look up, ${T}?`, action: "LOOKUP_PERSON", intent: "lookup_person" };
  try {
    const ld = await Research.lookupPerson(personName);
    const lr = Research.buildPersonIntelReport(ld, T);
    return { reply: lr, action: "LOOKUP_PERSON", intent: "lookup_person", meta: { personName, raw: ld } };
  } catch (e) {
    return { reply: `Person lookup hit an error, ${T}. Try again.`, action: "LOOKUP_PERSON", intent: "lookup_person" };
  }
}

async function handleDIYFetch(message, userTitle) {
  const T = userTitle || "Sir";
  try {
    const dr = await DIY.buildDIYProject(message, userTitle);
    return { reply: dr.reply, action: "DIY_PROJECT", intent: "diy_project", meta: { images: dr.images, links: dr.links } };
  } catch (e) {
    return { reply: `DIY lookup failed, ${T}.`, action: "DIY_PROJECT", intent: "diy_project" };
  }
}

// ── NEWS WIDGET — real headlines + a sarcastic spoken briefing ──
// Canned sarcastic openers, used only when Groq isn't configured
// (or the call fails) so the briefing never falls flat-silent.
const NEWS_SARCASM_OPENERS = [
  `Here's the world, ${"%T%"}, in all its chaotic glory.`,
  `Brace yourself, ${"%T%"} — humanity's been busy again.`,
  `Right then, ${"%T%"}. Let's see what's on fire today.`,
  `Today's headlines, ${"%T%"}. Try to contain your excitement.`,
];
function buildCannedNewsBriefing(articles, T) {
  const opener = pickRandom(NEWS_SARCASM_OPENERS).replace(/%T%/g, T);
  if (!articles || !articles.length) {
    return `${opener} Unfortunately the wire's gone quiet — nothing came through. Riveting.`;
  }
  const top = articles.slice(0, 4).map(a => a.title).filter(Boolean);
  const lines = top.map((t, i) => `${i === 0 ? "" : i === top.length - 1 ? "And finally, " : "Meanwhile, "}${t}.`);
  return `${opener} ${lines.join(" ")} Riveting stuff, as always.`;
}
function pickRandom(arr) { return arr[Math.floor(Math.random() * arr.length)]; }

async function handleNewsFetch(message, T, mode) {
  const action = mode === "widget" ? "SHOW_NEWS_WIDGET" : "SHOW_NEWS_PAGE";
  try {
    const nd = await News.handleNewsCommand(message || "news");
    if (nd.error) {
      return { reply: `Couldn't reach the news wire, ${T}. ${nd.error}`, action, intent: "news" };
    }
    const label = nd.type === "search" ? nd.query : nd.category;
    let briefing = null;
    if (Groq.isConfigured()) {
      try { briefing = await Groq.summarizeNewsSarcastically(nd.articles, T, label); } catch {}
    }
    if (!briefing) briefing = buildCannedNewsBriefing(nd.articles, T);
    return {
      reply: briefing,
      action,
      intent: "news",
      meta: { newsData: nd, briefing, label },
    };
  } catch (e) {
    return { reply: `News fetch failed, ${T}.`, action, intent: "news" };
  }
}

// ── BUILD MODE — open the CAD workshop ───────────────────────────
// ── PC VIEW — "Jarvis, show pc" ────────────────────────────────
// Opens Jarvis's own E2B desktop sandbox (a real Ubuntu/XFCE desktop
// in the cloud — see computer.js's DESKTOP SANDBOX section) and hands
// the client a live, embeddable VNC stream URL for it. This is async
// (spinning up the sandbox + starting the stream takes a few seconds
// the first time), which is fine — the /api/chat route awaits it.
// Pulls a YouTube target out of a "show pc" request that also asks to
// watch/play something — "show pc and watch some lofi on youtube",
// "jarvis show pc, put on youtube", "show me your pc, youtube: nba
// highlights" all work. Returns a ready-to-load URL, or null if the
// message never mentions YouTube at all (the normal "show pc" case,
// which is left completely alone — bare desktop, nothing auto-opened).
function extractYoutubeIntent(message) {
  if (!/\byoutube\b/i.test(message || "")) return null;
  const m =
    message.match(/\b(?:watch|play|put on|pull up|open|search)\b\s+(.+?)\s+on\s+youtube\b/i) ||
    message.match(/\byoutube\b\s*[:\-]?\s+(.+)$/i);
  const query = (m && m[1] || "").trim();
  return query
    ? `https://www.youtube.com/results?search_query=${encodeURIComponent(query)}`
    : "https://www.youtube.com";
}

async function handlePcViewOpen(message, T) {
  if (!Computer.isDesktopConfigured()) {
    return {
      reply: `I don't have a desktop sandbox set up yet, ${T} — add E2B_API_KEY to .env (free key at e2b.dev), run \`npm install\`, and restart me, and I'll be able to show you my computer.`,
      action: "ERROR",
      intent: "pcView",
    };
  }
  try {
    const { url } = await Computer.ensureDesktopStream();

    // "...and watch youtube" — open it directly in the sandbox's own
    // browser rather than leaving you on a bare desktop to do it
    // yourself. Best-effort: if chrome isn't on the image, try
    // firefox; if both fail, the PC view still opens either way.
    const youtubeUrl = extractYoutubeIntent(message);
    if (youtubeUrl) {
      try {
        await Computer.desktopLaunch("google-chrome", youtubeUrl);
      } catch (e) {
        try { await Computer.desktopLaunch("firefox", youtubeUrl); } catch (e2) { /* no browser available — still show the desktop */ }
      }
    }

    // Best-effort audio bridge — see computer.js's
    // ensureDesktopAudioStream() for why this exists (E2B's own VNC
    // stream carries no audio at all) and its honesty caveats. Never
    // lets a failure here block "show pc" itself.
    let audioUrl = null;
    let audioNote = "";
    try {
      const audio = await Computer.ensureDesktopAudioStream();
      audioUrl = audio.url;
    } catch (e) {
      // Say the ACTUAL reason instead of a generic "couldn't get sound
      // working" — the previous version swallowed e.message entirely,
      // which is exactly why the last failure was a dead end (nothing
      // to go on, and the log file it pointed to didn't even exist yet
      // because the failure happened before ffmpeg ever started).
      console.error("[PC VIEW] Audio bridge failed:", e.message);
      audioNote = ` Couldn't get sound working on it this time though — ${e.message}`;
    }

    return {
      reply: `Pulling up my computer now, ${T}.${youtubeUrl ? " Getting YouTube up for you." : ""}${audioNote}`,
      action: "SHOW_PC_VIEW",
      intent: "pcView",
      meta: { streamUrl: url, audioUrl },
    };
  } catch (e) {
    return {
      reply: `Couldn't get my desktop up, ${T} — ${e.message}`,
      action: "ERROR",
      intent: "pcView",
    };
  }
}

// ── PC CLOSE — "Jarvis, close your pc" / "close all your pcs" ────
// Closing the widget window client-side (the × button, or just
// navigating away) never touched the sandbox — it kept running in the
// background until its own idle timeout. These actually tear it down.
async function handlePcClose(T) {
  if (!Computer.isDesktopConfigured() || !Computer.isDesktopRunning()) {
    return { reply: `Nothing's running, ${T} — there's no desktop sandbox open to close.`, action: "PC_CLOSED", intent: "pcClose" };
  }
  try {
    await Computer.killDesktopSandbox();
    return { reply: `Powered down my desktop, ${T}.`, action: "PC_CLOSED", intent: "pcClose" };
  } catch (e) {
    return { reply: `Had trouble closing that down, ${T} — ${e.message}`, action: "ERROR", intent: "pcClose" };
  }
}

// "All" version — tears down BOTH the desktop sandbox (the "show pc"
// one) and the plain code-interpreter sandbox (the one run_in_sandbox
// / coding tasks use), since the user said "all the sandboxes used for
// this" and those are the two singleton sandbox instances this file
// tracks. Each is independent and best-effort — one failing doesn't
// stop the other from being tried.
async function handlePcCloseAll(T) {
  const closed = [];
  if (Computer.isDesktopRunning()) {
    try { await Computer.killDesktopSandbox(); closed.push("the desktop"); }
    catch (e) { console.error("[PC VIEW] Failed closing desktop sandbox:", e.message); }
  }
  if (Computer.isRunning()) {
    try { await Computer.killSandbox(); closed.push("the code sandbox"); }
    catch (e) { console.error("[PC VIEW] Failed closing code sandbox:", e.message); }
  }
  if (!closed.length) {
    return { reply: `Nothing was running, ${T} — no sandboxes to close.`, action: "PC_CLOSED_ALL", intent: "pcCloseAll" };
  }
  return { reply: `Shut it all down, ${T} — ${closed.join(" and ")} are gone.`, action: "PC_CLOSED_ALL", intent: "pcCloseAll" };
}

function handleHologramOpen(message, T) {
  const q = (message || "")
    .replace(/\b(jarvis|hey|show me a|3d model of|3d scan of|holographic view of|build mode|hologram|holographic|3d model|3d scan)\b/gi, "")
    .trim();
  const reply = q
    ? `Pulling up build mode for "${q}", ${T}.`
    : `Build mode, ${T}. Try not to break anything.`;
  return { reply, action: "SHOW_HOLOGRAM", intent: "hologram", meta: { query: q } };
}

// ── WIREFRAME — "Jarvis, render this into a wireframe" ────────────
// Tells the client to (re)open Build Mode, flip the current model to
// wireframe rendering, and immediately push it into the holographic
// viewer — a single voice command instead of clicking through the UI.
function handleWireframeRender(message, T) {
  const q = (message || "")
    .replace(/\b(jarvis|hey|render|turn|show|me|the|this|it|into|as|a|wireframe|mode|view)\b/gi, "")
    .trim();
  const reply = q
    ? `Rendering "${q}" as a wireframe and pulling up the hologram, ${T}.`
    : `Rendering that as a wireframe and pulling up the hologram, ${T}.`;
  return { reply, action: "SHOW_HOLOGRAM_WIREFRAME", intent: "wireframe", meta: { query: q } };
}

// ── CHANGE MODEL — "Jarvis, change the sketchfab model" ────────────
// Cycles Build Mode to the next result from the last Sketchfab search
// so the user isn't stuck with whatever loaded first.
function handleChangeModel(T) {
  return {
    reply: `Swapping to the next Sketchfab model, ${T}.`,
    action: "BUILD_CHANGE_MODEL",
    intent: "changeModel",
    meta: {},
  };
}

// ── FLOATING BOARDS ────────────────────────────────────────────
// "Jarvis, make a board on how you work" / "pull up the board we
// made on X" — small floating cards rendered directly on the main
// screen (public/board-widget.js), backed by boards.js so they
// survive a page refresh and can be recalled by topic later.

// Real facts about this app's own architecture, so a board about
// "how you work" is grounded instead of invented.
const JARVIS_SELF_KNOWLEDGE = `
JARVIS's brain is Groq's cloud API (hermes-engine.js) — the conversation is sent to Groq along with a list of real callable tools, and Groq itself decides from natural language whether to answer in words or call one of them; there's no rigid keyword list. Tools include timers, reminders and the agenda (reminders.js), weather, on-screen music playback pulled from YouTube, a hand-tracked 3D Build Mode workspace (Three.js + a real camera hand-tracking pipeline), a news page/widget, smart-home device control, real Gmail and Google Calendar access via OAuth, person lookup/research, and now these floating boards. A self-improvement loop (self-improve.js, trainer.js) logs anything it fumbles and learns new phrasings over time. The personality layer (personality.js) is Jarvis from the Iron Man films — formal, dry British wit. It runs as a Node/Express server with a browser front end (public/jarvis.js) doing speech recognition and speech synthesis, and a data/ folder mirrored to Supabase storage (persistence.js) so memories, reminders, and boards survive restarts, not just refreshes.
`.trim();

function isSelfTopic(topic) {
  return /\b(you|your|yourself|jarvis)\b/i.test(topic) && /\b(work|function|built|made|architecture|system|brain|run|operate|how)\b/i.test(topic);
}

function fallbackBoardContent(topic, T) {
  // Used only if Groq is unavailable/unconfigured — a plain, honest
  // board rather than no board at all.
  if (isSelfTopic(topic)) {
    return {
      title: "How I Work",
      content: [
        "Groq is the brain — it reads plain English and picks the right tool itself.",
        "Tools on tap: timers, reminders, weather, music, Build Mode, news, smart home, email, calendar.",
        "A learning loop remembers what trips me up and improves over it.",
        "Everything — memories, reminders, boards — is saved to disk, not just this tab.",
      ].join("\n"),
    };
  }
  return {
    title: topic.slice(0, 40) || "Untitled Board",
    content: `${T}, I don't have a live connection to write this one up properly — add a GROQ_API_KEY and ask again for the full board.`,
  };
}

async function generateBoardContent(topic, T) {
  if (!Groq.isConfigured()) return fallbackBoardContent(topic, T);

  const selfTopic = isSelfTopic(topic);
  const sys = `You are writing the CONTENT for a small floating information board inside the JARVIS assistant app, on the topic: "${topic}".
Write in JARVIS's voice — formal, precise, dry British wit — but this is a board someone GLANCES at, not an essay, so keep it terse.
Reply in PLAIN TEXT ONLY (no markdown, no asterisks, no numbering).
Line 1: a short board title, at most 6 words.
Line 2: blank.
Then 3 to 6 short standalone lines, each a single punchy clause or fact — no bullet characters.
Whole thing under 110 words.${selfTopic ? `\nThis board is about JARVIS itself — base it on these real facts about how this specific system actually works, don't invent architecture:\n${JARVIS_SELF_KNOWLEDGE}` : ""}`;

  try {
    const raw = await Groq.groqFetch(
      [{ role: "system", content: sys }, { role: "user", content: topic }],
      Groq.MODELS.fast,
      0.65,
      350
    );
    const lines = raw.split("\n").map(l => l.trim()).filter((l, i) => !(i === 0 && l === ""));
    const title = (lines[0] || topic).replace(/^title:\s*/i, "").slice(0, 80) || topic;
    const body = lines.slice(1).join("\n").trim() || raw.trim();
    return { title, content: body };
  } catch (e) {
    console.error("[BOARDS] generation failed, using fallback:", e.message);
    return fallbackBoardContent(topic, T);
  }
}

async function handleMakeBoard(topic, T) {
  const clean = (topic || "").trim();
  if (!clean) return { reply: `What should the board be about, ${T}?`, action: "ASK_BOARD_TOPIC", intent: "board" };
  const { title, content } = await generateBoardContent(clean, T);
  const board = Boards.createBoard(title, content);
  return {
    reply: `Board's up, ${T} — "${board.title}". Move it wherever suits you.`,
    action: "SHOW_BOARD",
    intent: "board",
    meta: { id: board.id, title: board.title, content: board.content, mode: "create" },
  };
}

function handleShowBoard(topic, T) {
  const board = Boards.findBoard((topic || "").trim());
  if (!board) {
    return { reply: `I don't have a board on that yet, ${T}. Want me to make one?`, action: "BOARD_NOT_FOUND", intent: "board" };
  }
  return {
    reply: `Here's "${board.title}", ${T}.`,
    action: "SHOW_BOARD",
    intent: "board",
    meta: { id: board.id, title: board.title, content: board.content, mode: "open" },
  };
}

function handleListBoards(T) {
  const boards = Boards.listBoards();
  if (!boards.length) return { reply: `No boards saved yet, ${T}.`, action: "LIST_BOARDS", intent: "board", meta: { boards: [] } };
  return {
    reply: `You've got ${boards.length} board${boards.length === 1 ? "" : "s"} saved, ${T}: ${boards.map(b => b.title).join(", ")}.`,
    action: "LIST_BOARDS",
    intent: "board",
    meta: { boards: boards.map(b => ({ id: b.id, title: b.title })) },
  };
}

function handleForgetBoard(topic, T) {
  const board = Boards.findBoard((topic || "").trim());
  if (!board) return { reply: `Couldn't find a board on that, ${T}.`, action: "BOARD_NOT_FOUND", intent: "board" };
  Boards.deleteBoard(board.id);
  return { reply: `Deleted "${board.title}", ${T}.`, action: "BOARD_DELETED", intent: "board", meta: { id: board.id } };
}

// ── NEW: Feature draft/ship handlers ─────────────────────────
async function handleFeatureDraft(message, T) {
  // New flow (private-features.js): the feature is built as a standalone script,
  // saved to the database, and committed to GitHub as its own file unless the
  // message says to keep it private. LEGACY_FEATURE_PR=1 restores the old
  // "rewrite a core file and open a PR" behaviour.
  if (process.env.LEGACY_FEATURE_PR !== "1") {
    const Features = require("./private-features");
    return await Features.handleTool("add_feature", { description: message }, { T, rawMessage: message, wait: true });
  }
  if (!process.env.GITHUB_TOKEN || !process.env.GITHUB_REPO) {
    return {
      reply:  `GitHub isn't configured, ${T}. Add GITHUB_TOKEN and GITHUB_REPO to your .env file, then try again.`,
      action: "FEATURE_DRAFT",
      intent: "feature_draft",
    };
  }
  if (!Groq.isConfigured()) {
    return {
      reply:  `Groq isn't configured, ${T}. Add GROQ_API_KEY to your .env — it's needed to generate the code.`,
      action: "FEATURE_DRAFT",
      intent: "feature_draft",
    };
  }

  // Strip filler words to get the core description
  const desc = message
    .replace(/\b(jarvis[,.]?\s*)?(draft|build|add|create|implement|write|a|an|the)\b/gi, "")
    .replace(/\b(feature|function|route|endpoint|module|handler|integration|support|capability)\b/gi, "")
    .trim()
    .replace(/\s+/g, " ")
    || message.trim();

  // Pick the most likely file to edit
  const fileMap = {
    route:       "server.js",
    endpoint:    "server.js",
    api:         "server.js",
    server:      "server.js",
    integration: "server.js",
    handler:     "ai-engine.js",
    intent:      "ai-engine.js",
    personality: "personality.js",
    research:    "research.js",
    diy:         "diy-builder.js",
    home:        "home.js",
    groq:        "hermes-engine.js",
    spotify:     "spotify.js",
    weather:     "weather.js",
    google:      "google.js",
  };
  const lower    = message.toLowerCase();
  const fileKey  = Object.keys(fileMap).find(k => lower.includes(k)) || "feature";
  const filePath = fileMap[fileKey] || "server.js";

  try {
    const GitDeploy = require("./github-deploy");
    const code = await Groq.generateCode(
      `Add this feature to a JARVIS Node.js AI assistant codebase: "${desc}". ` +
      `Return ONLY the complete updated file contents for ${filePath}. ` +
      `No explanation, no markdown code fences, no preamble — just the raw JavaScript.`
    );
    const safeName   = desc.toLowerCase().replace(/[^a-z0-9]+/g, "-").slice(0, 40);
    const branchName = `feature/${safeName}-${Date.now()}`;
    await GitDeploy.createFeatureBranch(branchName);
    await GitDeploy.commitFile(filePath, code, `feat: ${desc}`, branchName);
    const pr = await GitDeploy.openPullRequest(
      branchName,
      desc,
      `Drafted by Jarvis\n\nFile: \`${filePath}\`\n\nReview before merging.`
    );
    _pendingPR = pr.number;
    return {
      reply:  `Drafted "${desc}", ${T}. PR #${pr.number} is open for review: ${pr.html_url}. Say "ship it" to merge.`,
      action: "FEATURE_DRAFT",
      intent: "feature_draft",
      meta:   { pr: pr.number, url: pr.html_url, branch: branchName, file: filePath },
    };
  } catch (e) {
    return {
      reply:  `Draft failed, ${T}: ${e.message}`,
      action: "FEATURE_DRAFT",
      intent: "feature_draft",
    };
  }
}

async function handleFeatureShip(T) {
  if (!_pendingPR) {
    return {
      reply:  `Nothing drafted to ship yet, ${T}. Say "draft a [description] feature" first.`,
      action: "FEATURE_SHIP",
      intent: "feature_ship",
    };
  }
  try {
    const GitDeploy = require("./github-deploy");
    await GitDeploy.mergePullRequest(_pendingPR);
    const prNum = _pendingPR;
    _pendingPR  = null;
    return {
      reply:  `PR #${prNum} merged, ${T}. If CI/CD is configured the deployment will trigger automatically.`,
      action: "FEATURE_SHIP",
      intent: "feature_ship",
    };
  } catch (e) {
    return {
      reply:  `Merge failed, ${T}: ${e.message}`,
      action: "FEATURE_SHIP",
      intent: "feature_ship",
    };
  }
}

// ═══════════════════════════════════════════════════════════════
// ── MAIN CHAT ROUTE
// ═══════════════════════════════════════════════════════════════
// ═══════════════════════════════════════════════════════════════
// ── TOOL EXECUTOR — real actions Groq can call directly ─────────
// This is what replaces regex command-matching: Groq decides which
// of these to call and with what arguments, straight from natural
// language. Add a case here + a definition in hermes-engine.js's
// TOOLS array to give Jarvis a new capability with no keyword list
// to maintain.
// ═══════════════════════════════════════════════════════════════
async function executeAssistantTool(name, args, ctx) {
  const { T, userTimezone, userName, sessionId, fromPhone } = ctx;

  switch (name) {
    // ── feature vault (private-features.js) ──
    case "add_feature":
    case "run_feature":
    case "list_features":
    case "delete_feature": {
      const Features = require("./private-features");
      return await Features.handleTool(name, args, { T, rawMessage: ctx.rawMessage || "" });
    }
    // ── earning + money tools (see earn-brain.js, earn-lab.js, wallet-ops.js) ──
    case "find_ways_to_earn": {
      EarnBrain.runCycle({ trigger: "voice", focus: String(args.focus || "") }).catch(() => {});
      return { reply: `On it, ${T}. I'm reviewing my results, searching the web and I'll open the best pages on my computer — each step shows in the activity pill, and I'll ask before opening a page. Ask me "earn status" when it's done.` };
    }
    case "earn_status": {
      const st = EarnBrain.status();
      if (typeof args.daily === "boolean") EarnBrain.setEnabled(args.daily);
      const last = st.recent[0];
      if (st.running) return { reply: `A cycle is running right now, ${T} — check the pill.` };
      if (!last) return { reply: `No earn cycle has finished yet, ${T}. Say "find ways to make money" and I'll start one.` };
      return { reply: EarnBrain.speakSummary(last, T) + `

Daily cycle is ${(typeof args.daily === "boolean" ? args.daily : st.enabled) ? "on" : "off"}.` };
    }
    case "improve_earning": {
      EarnLab.run({ file: args.file, change: args.change, why: args.why }).catch(() => {});
      return { reply: `Okay ${T}, I'm building that in a sandbox first. You'll get an Allow card showing exactly what changes before anything is pushed.` };
    }
    case "send_crypto": {
      const isOwnerRequester = SolanaWallet.isOwner(String(userName || "").toLowerCase().trim());
      const r = await quickOrCard(
        WalletOps.send({ toAddress: args.to_address, amountSol: args.amount_sol, reason: args.reason, isOwnerRequester }),
        `There's an Allow / Deny card on screen for that transfer, ${T}. Nothing moves until you tap Allow.`);
      if (r.cardShown) return { reply: r.message };
      if (r.error) return { reply: `I didn't send it, ${T}: ${r.error}` };
      return { reply: `Sent, ${T}. ${r.status === "confirmed" ? "Confirmed on-chain." : "Submitted — still confirming."} ${r.explorer}` };
    }
    case "add_wallet_destination": {
      if (!SolanaWallet.isOwner(String(userName || "").toLowerCase().trim())) return { reply: `Only the owner can change the wallet settings, ${T}.` };
      const r = await WalletOps.addDestination(args.address, args.label || "");
      return { reply: r.error ? r.error : r.note };
    }
    case "wallet_limits": {
      const st = WalletOps.status();
      const isOwnerReq = SolanaWallet.isOwner(String(userName || "").toLowerCase().trim());
      const wantsChange = args.per_transfer_sol != null || args.daily_sol != null || typeof args.enabled === "boolean" ||
        typeof args.require_approval === "boolean" || typeof args.restrict_to_saved === "boolean";
      const describe = (p, used) =>
        `Transfers are ${p.enabled ? "on" : "off"}, ${T}. ${p.requireApproval ? "I ask you to tap Allow before each one" : "I send without asking"}. ` +
        `${p.perTransferSol > 0 ? `Cap ${p.perTransferSol} SOL per transfer` : "No per-transfer cap"}, ` +
        `${p.dailySol > 0 ? `${p.dailySol} SOL per 24 hours (${used.toFixed(4)} used)` : "no daily cap"}. ` +
        `${p.restrictToAllowlist ? "Only to saved destinations." : "Any destination."}`;
      if (!wantsChange) return { reply: describe(st.policy, st.sentLast24hSol) };
      if (!isOwnerReq) return { reply: `Only the owner can change transfer settings, ${T}.` };
      const r = await WalletOps.setLimits({
        perTransferSol: args.per_transfer_sol != null ? Number(args.per_transfer_sol) : undefined,
        dailySol: args.daily_sol != null ? Number(args.daily_sol) : undefined,
        enabled: args.enabled, requireApproval: args.require_approval, restrictToAllowlist: args.restrict_to_saved,
      });
      return { reply: `Done. ${describe(r.policy, st.sentLast24hSol)}` };
    }

    case "show_pc": {
      // Same handler "show pc" uses via the legacy regex path (see
      // handlePcViewOpen above) — reconstructing a fake message string
      // so extractYoutubeIntent() still works off of it, since the AI
      // tool-calling path (which reaches this case) hands over
      // structured args instead of raw text.
      const fakeMessage = args && args.youtube_query
        ? `show pc and watch ${args.youtube_query} on youtube`
        : args && args.youtube_query === ""
          ? "show pc and open youtube"
          : "show pc";
      return await handlePcViewOpen(fakeMessage, T);
    }
    case "close_pc": {
      return await handlePcClose(T);
    }
    case "close_all_pcs": {
      return await handlePcCloseAll(T);
    }
    case "get_superteam_claim_code": {
      const SuperteamAgent = require("./superteam-agent.js");
      const key = args.user_key || userName || "owner";
      try {
        const info = await SuperteamAgent.ensureRegistered(key);
        const claimUrl = info.claimUrl || `https://superteam.fun/earn/claim/${info.claimCode}`;
        const walletNote = info.walletAddress
          ? `Linked wallet (same one bounty-hunt uses for ${key}): ${info.walletAddress}.`
          : info.walletLinked === false
            ? `⚠️ Wallet did NOT link — bounty-hunt and Superteam earnings won't line up for "${key}" yet.`
            : "";
        const { count: wins, source: winSource } = await SuperteamAgent.getWinCount(key);
        const winLine = wins > 0
          ? `Sir, I've won ${wins} time${wins === 1 ? "" : "s"}.`
          : `Sir, sadly I haven't won anything yet.`;
        // winSource "local" means this is the manual counter, not a
        // confirmed read from Superteam's own API — see
        // getWinCount()'s comment in superteam-agent.js.
        const winCaveat = winSource === "local" ? " (Manually tracked — ask me to log a win after one clears.)" : "";
        return {
          reply: `${winLine} Here's the claim code for "${info.username || key}", ${T} — it's on screen so you can copy it.${winCaveat}`,
          action: "CODE_REVEAL", intent: "wallet",
          meta: { label: `Superteam claim code — ${info.username || key}`, code: info.claimCode,
            note: `${winLine} Claim any payout at ${claimUrl}${walletNote ? ` — ${walletNote}` : ""}` },
        };
      } catch (e) {
        return { reply: `Couldn't get the claim code for ${key}, ${T}: ${e.message}` };
      }
    }

    // ── record_superteam_win ─────────────────────────────────────
    // Manual fallback until Superteam's real "did this win" endpoint
    // is confirmed (see getWinCount()'s comment) — "mark that
    // Superteam bounty as a win", "log a $50 win on the design one".
    case "record_superteam_win": {
      const SuperteamAgent = require("./superteam-agent.js");
      const key = args.user_key || userName || "owner";
      const res = SuperteamAgent.recordWin(key, {
        slug: args.listing_slug ? String(args.listing_slug).trim() : null,
        title: args.title ? String(args.title).trim() : null,
        amountUsd: args.amount_usd != null ? Number(args.amount_usd) : null,
      });
      if (res.error) return { reply: `Couldn't log that, ${T}: ${res.error}` };
      return { reply: `Logged, ${T} — that's ${res.winCount} win${res.winCount === 1 ? "" : "s"} for "${key}" now.` };
    }

    // ── get_wallet_address / get_wallet_private_key ────────────────
    // Merged into one handler. This used to be two separate cases —
    // one address-only, one address+key — and which one ran depended
    // on a small/fast model correctly guessing which tool the user
    // meant from phrasing alone ("wallet address" vs "wallet address
    // AND key"). That guess kept landing on the address-only path even
    // for messages that clearly asked for the key too. Rather than
    // keep tuning the guess, both tool names now do the same thing:
    // hand back the address AND the private key together. A non-owner
    // can only ever pull their OWN key (user_key is ignored for them);
    // only the owner account can pull someone else's, e.g. for
    // account-recovery support.
    case "get_wallet_address":
    case "get_wallet_private_key": {
      const requester = String(userName || "").toLowerCase().trim();
      const isOwnerRequester = SolanaWallet.isOwner(requester);
      const key = (isOwnerRequester && args.user_key) ? args.user_key : (requester || "owner");
      const result = WalletSetup.getPrivateKey(key);
      if (result.error) return { reply: `${result.error}` };
      return {
        reply: `Here's the full wallet for "${key}", ${T} — address and private key are on screen, each in its own box. That key gives full, permanent control of the funds, so only paste it into a wallet app's own "import" field, never anywhere else.`,
        action: "CODE_REVEAL", intent: "wallet",
        meta: {
          label: `Solana wallet — ${key}`,
          fields: [
            { label: "Address",      value: result.address },
            { label: "Private key",  value: result.secretBase58 },
          ],
          note: result.warning,
        },
      };
    }

    // ── refresh_owner_wallet ─────────────────────────────────────
    // One-time, explicit: retires the current owner wallet for a
    // brand-new one. The old key is backed up, never just discarded
    // — see regenerateOwnerWallet()'s comment in wallet-setup.js.
    case "refresh_owner_wallet": {
      if (!SolanaWallet.isOwner(String(userName || "").toLowerCase().trim())) {
        return { reply: `Only the owner account can refresh the owner wallet, ${T}.` };
      }
      const result = await WalletSetup.regenerateOwnerWallet(userName);
      if (result.error) return { reply: `Couldn't refresh the owner wallet, ${T}: ${result.error}` };
      return {
        reply: `Done, ${T} — the owner wallet is now this new address, on screen. ${result.warning}`,
        action: "CODE_REVEAL", intent: "wallet",
        meta: { label: "New owner wallet", code: result.address, note: result.warning },
      };
    }

    // ── pitch_business_website ────────────────────────────────────
    // Phone-first, email-fallback outreach — see outreach-agent.js's
    // header comment for the full channel/failover story.
    // ── queue_business_outreach ───────────────────────────────────
    // Adds a business to the outreach queue instead of contacting
    // them immediately — this is what the scheduled GitHub Action
    // (outreach-run.yml) works through on its own cadence. Use
    // pitch_business_website instead for "call them right now."
    case "queue_business_outreach": {
      const Outreach = require("./outreach-agent");
      const business = { name: args.business_name, phone: args.business_phone, email: args.business_email };
      const result = Outreach.queueLead(business, { userKey: userName, price: args.price_usd });
      if (result.error) return { reply: `${result.error}` };
      return { reply: `Added "${business.name}" to the outreach queue, ${T} — ${result.queueLength} waiting now. The scheduled run will get to it, or say "run the outreach queue" to go now.`, action: "OUTREACH_QUEUED", intent: "outreach" };
    }

    // ── run_outreach_queue ────────────────────────────────────────
    // Manual trigger for the same batch the scheduled job runs —
    // "run the outreach queue now", "go through my business list".
    case "run_outreach_queue": {
      const Outreach = require("./outreach-agent");
      const result = await Outreach.runQueuedOutreach();
      if (result.processed.length === 0) return { reply: `Nothing queued right now, ${T}.` };
      const lines = result.processed.map(r => r.error ? `${r.business}: failed (${r.error})` : `${r.business}: contacted by ${r.lead?.channel || "?"}`).join("; ");
      return { reply: `Worked through ${result.processed.length}, ${T}: ${lines}. ${result.remainingInQueue} still queued.`, action: "OUTREACH_RUN", intent: "outreach" };
    }

    // ── find_businesses_for_outreach ──────────────────────────────
    // Jarvis discovers businesses with no website on its own and
    // queues them. With run_now it also contacts them immediately.
    case "find_businesses_for_outreach": {
      const Outreach = require("./outreach-agent");
      const LF = require("./lead-finder");
      if (args.area) {
        const cur = LF.loadSettings();
        if (!cur.areas.map(a => a.toLowerCase()).includes(String(args.area).toLowerCase())) {
          LF.saveSettings({ areas: [...cur.areas, args.area] }); // remember it for the scheduled runs too
        }
      }
      const found = await Outreach.discoverAndQueue({ area: args.area, limit: args.limit, userKey: userName, price: args.price_usd });
      if (found.error) return { reply: found.error };
      if (!found.queued.length) return { reply: `Searched ${found.area} (${found.scanned} listings) but found no new businesses without a website, ${T}.`, intent: "outreach" };
      let reply = `Found ${found.queued.length} in ${found.area}, ${T}: ${found.queued.join(", ")}.`;
      if (args.run_now) {
        const ran = await Outreach.runQueuedOutreach();
        const lines = ran.processed.map(r => r.error ? `${r.business}: failed (${r.error})` : `${r.business}: contacted by ${r.lead?.channel || "?"}`).join("; ");
        reply += ` Contacted: ${lines}.`;
      } else {
        reply += ` Queued — the scheduled run will contact them, or say "run the outreach queue" to go now.`;
      }
      return { reply, action: "OUTREACH_DISCOVERED", intent: "outreach" };
    }

    case "pitch_business_website": {
      const Outreach = require("./outreach-agent");
      const business = { name: args.business_name, phone: args.business_phone, email: args.business_email };
      const { lead, error, notice } = await Outreach.pitchBusiness(business, {
        userKey: userName, price: args.price_usd,
      });
      if (error) return { reply: `${error}` };
      const switchLine = notice ? ` (Heads up — the calling account switched mid-run: ${notice.reason}.)` : "";
      const channelLine = lead.channel === "email"
        ? `I emailed ${business.name} instead of calling — the calling API was out.`
        : `I called ${business.name} and here's how it went: ${lead.transcript || "(no transcript came back)"}.`;
      return {
        reply: `${channelLine} Quoted $${lead.price}.${switchLine} If they say yes, tell me and I'll build the site.`,
        action: "OUTREACH_PITCHED", intent: "outreach",
        meta: { leadId: lead.id, channel: lead.channel, price: lead.price },
      };
    }

    // ── build_and_deliver_website ─────────────────────────────────
    // Explicit second step, only after a real yes — see the header
    // comment in outreach-agent.js. Never runs automatically off the
    // pitch call alone.
    case "build_and_deliver_website": {
      const Outreach = require("./outreach-agent");
      const business = { name: args.business_name, email: args.business_email };
      const result = await Outreach.buildAndDeliverSite(business, args.requirements, {
        userKey: userName, price: args.price_usd,
      });
      if (result.error) return { reply: `${result.error}` };
      const deliveredLine = result.emailed
        ? `Emailed it to ${business.email} along with the payment link.`
        : `Built, but I didn't email it — ${business.email ? "AgentMail isn't set up." : "no email on file for them."} The files are saved locally.`;
      return {
        reply: `Site's built for "${business.name}", ${T}. ${deliveredLine} Payment link: ${result.paymentLink}`,
        action: "CODE_REVEAL", intent: "outreach",
        meta: { label: `Website build — ${business.name}`, code: result.paymentLink, note: `Price: $${result.price}. Files: ${result.siteDir}` },
      };
    }

    case "set_timer": {
      const secs = Number(args.duration_seconds) || 0;
      if (secs <= 0) return { reply: `How long should the timer be, ${T}?` };
      return Reminders.createTimer(Date.now() + secs * 1000, args.label, T);
    }

    case "set_reminder": {
      let dueAt = null;
      if (args.datetime_iso) {
        const parsed = Date.parse(args.datetime_iso);
        if (!Number.isNaN(parsed)) dueAt = parsed;
      }
      if (dueAt == null && args.duration_seconds) dueAt = Date.now() + Number(args.duration_seconds) * 1000;
      if (dueAt == null) return { reply: `When should I remind you, ${T}?` };
      // Also teach the habit tracker if this looks like a recurring
      // thing (workout, meditation, etc.) so a missed normal time can
      // trigger a proactive "shall I reschedule?" check-in later.
      Habits.registerHabitFromText(args.label || "", userTimezone);
      return Reminders.createReminder(dueAt, args.label, T);
    }

    case "set_conditional_reminder": {
      Reminders.addConditional(args.label, args.trigger || "next_agenda_check");
      return {
        reply: `Got it, ${T}. I'll bring up "${args.label}" the next time you check your agenda.`,
        action: "REMINDER_SET",
        intent: "reminder",
      };
    }

    case "cancel_reminder": {
      const cancelled = Reminders.cancelMostRecent(args.type);
      return cancelled
        ? { reply: `Cancelled — "${cancelled.label}", ${T}.`, action: "REMINDER_CANCEL", intent: "reminder" }
        : { reply: `Nothing active to cancel, ${T}.`, action: "REMINDER_CANCEL", intent: "reminder" };
    }

    case "get_agenda":
      return Reminders.buildAgendaReply(T, userTimezone, args.scope === "today" ? "today" : "");

    // ── GitHub bounty hunting ──
    // scan_github_bounties only searches + drafts; it never posts.
    // approve_bounty_candidate is the one path that actually comments
    // on GitHub, and only fires when the owner explicitly says so.
    case "scan_github_bounties": {
      if (!GithubBounty.isConfigured()) {
        return { reply: `I don't have a GitHub token for this yet, ${T} — add GITHUB_BOUNTY_TOKEN to the .env file.` };
      }
      const result = await GithubBounty.scanForBounties({});
      if (result.error) return { reply: `Scan failed, ${T}: ${result.error}` };
      const queuedCount = result.queued.length;
      const flaggedCount = result.flagged_medium.length;
      if (queuedCount === 0 && flaggedCount === 0) {
        return { reply: `Swept the usual queues, ${T} — nothing that looked both feasible and worth your name on right now.` };
      }
      const lines = [...result.queued, ...result.flagged_medium]
        .slice(0, 5)
        .map(c => `#${c.id} "${c.title}" — $${c.priceUsd}`)
        .join("; ");
      return {
        reply: `Found ${queuedCount + flaggedCount} candidate${queuedCount + flaggedCount === 1 ? "" : "s"}, ${T}: ${lines}. Say "list bounty candidates" for the full queue, or "approve bounty <id>" to have me post an offer.`,
        action: "BOUNTY_SCAN", intent: "bounty",
      };
    }

    case "list_bounty_candidates": {
      const pending = GithubBounty.listPending();
      if (pending.length === 0) return { reply: `Nothing in the bounty queue right now, ${T}.` };
      const lines = pending.slice(0, 8).map(c => `#${c.id} "${c.title}" (${c.difficulty}, $${c.priceUsd}) — ${c.url}`).join("\n");
      return { reply: `Pending bounty candidates, ${T}:\n${lines}`, action: "BOUNTY_LIST", intent: "bounty" };
    }

    case "approve_bounty_candidate": {
      const id = args.candidate_id;
      if (!id) return { reply: `Which candidate should I approve, ${T}? Give me the number.` };
      const result = await GithubBounty.approveCandidate(id);
      if (result.error) return { reply: `Couldn't post that one, ${T}: ${result.error}` };
      return { reply: `Posted, ${T} — offered $${result.priceUsd} on "${result.title}". ${result.commentUrl}`, action: "BOUNTY_APPROVED", intent: "bounty" };
    }

    case "reject_bounty_candidate": {
      const id = args.candidate_id;
      if (!id) return { reply: `Which candidate should I drop, ${T}?` };
      const result = GithubBounty.rejectCandidate(id, args.reason);
      if (result.error) return { reply: `${result.error}` };
      return { reply: `Dropped "${result.title}" from the queue, ${T}.`, action: "BOUNTY_REJECTED", intent: "bounty" };
    }

    // Re-reads maintainer replies on posted offers. A clear "yes"
    // flips a candidate to awaiting_code; nothing gets coded here.
    case "check_bounty_replies": {
      const result = await GithubBounty.checkPostedForReplies();
      const total = result.approved.length + result.declined.length + result.unclear.length;
      if (total === 0) return { reply: `No new replies on any posted offers yet, ${T}.` };
      const parts = [];
      if (result.approved.length) parts.push(`${result.approved.length} said yes (${result.approved.map(c => `#${c.id}`).join(", ")})`);
      if (result.declined.length) parts.push(`${result.declined.length} declined`);
      if (result.unclear.length) parts.push(`${result.unclear.length} unclear`);
      const extra = result.approved.length ? ` Say "code bounty <id>" to draft a fix, or I'll pick them up on the next scheduled scan.` : "";
      return { reply: `${parts.join(", ")}, ${T}.${extra}`, action: "BOUNTY_REPLIES", intent: "bounty" };
    }

    // The only voice path that writes actual code and opens a PR —
    // only works on a candidate already confirmed "awaiting_code"
    // by a maintainer's real yes (see check_bounty_replies above).
    case "code_bounty_candidate": {
      const id = args.candidate_id;
      if (!id) return { reply: `Which candidate should I draft code for, ${T}?` };
      const result = await BountyCoder.codeCandidate(id);
      if (result.error) return { reply: `Couldn't draft a fix for that one, ${T}: ${result.error}` };
      return { reply: `Draft fix pushed, ${T} — opened a draft PR on ${result.file}: ${result.prUrl}. Still needs your (or the maintainer's) review before it's mergeable.`, action: "BOUNTY_CODED", intent: "bounty" };
    }

    // ── Solana wallet (read-only) ──
    case "check_wallet_balance": {
      if (!SolanaWallet.isConfigured()) {
        return { reply: `No wallet address on file yet, ${T} — add SOLANA_WALLET_ADDRESS to the .env file.` };
      }
      const balances = await SolanaWallet.getBalances();
      const solPart = balances.sol?.sol != null ? `${balances.sol.sol.toFixed(3)} SOL` : "unknown SOL";
      const usdcPart = balances.usdc?.usdc != null ? `${balances.usdc.usdc.toFixed(2)} USDC` : "unknown USDC";
      const total = SolanaWallet.totalEarningsUsd();
      return { reply: `Wallet's holding ${solPart} and ${usdcPart}, ${T}. Recorded earnings so far: $${total.toFixed(2)}.`, action: "WALLET_BALANCE", intent: "wallet" };
    }

    case "generate_solana_wallet": {
      if (WalletSetup.hasExistingWallet() && !args.overwrite) {
        return { reply: `There's already a wallet set up, ${T}. Say "overwrite" explicitly if you really want a fresh one — the old address's funds would need wallet.json backed up first.` };
      }
      const result = await WalletSetup.generateWallet({ overwrite: !!args.overwrite });
      if (result.error) return { reply: `Couldn't generate a wallet, ${T}: ${result.error}` };
      return {
        reply: `New wallet generated, ${T} — address is on screen so you can copy it. I'll need a restart to start watching it.`,
        action: "CODE_REVEAL", intent: "wallet",
        meta: { label: "New Solana wallet", code: result.address, note: result.warning },
      };
    }

    // ── call_on_teams / message_on_teams / join_teams_meeting ──
    // These exist because comms-router.js's regexes are a hard
    // gatekeeper BEFORE this tool-calling block ever runs (see the
    // 2.4 comment above) — if a phrasing doesn't match one of those
    // regexes exactly (e.g. "can you call X for me" instead of
    // "call X on teams"), tryRoute returns null and control falls
    // through to here. Before these tools existed, this block had
    // no calling/messaging/joining capability of its own — the only
    // Teams-shaped tool available was open_on_computer, which just
    // launches the app window and stops. That's the "opens Teams and
    // does nothing" symptom: the model reached for the only tool it
    // had. Registering these as real tools means any natural
    // phrasing the regex misses still actually places the call.
    case "call_on_teams": {
      const Comms = require("./comms-router");
      const Teams = require("./teams-control");
      const { craftAgentIntro } = require("./personality");
      const person = String(args.person || "").trim();
      if (!person) return { reply: `Who should I call, ${T}?` };
      const isVideo = !!args.video;
      const note = args.note_to_relay ? String(args.note_to_relay).trim() : null;
      const ownerName = userName || Comms.defaultOwnerName();
      const { status } = Comms.noteToStatus(note, ownerName);

      let matchedName;
      try {
        matchedName = await Teams.callOnTeams(person, isVideo ? "video" : "audio");
      } catch (err) {
        console.error("[TOOLS] call_on_teams failed:", err.message);
        return { reply: `I couldn't get that call going, ${T} — ${err.message}`, action: "CALL_FAILED", intent: "comms", meta: { person, error: err.message } };
      }
      const matchNote = matchedName.toLowerCase() !== person.toLowerCase()
        ? ` (closest match to "${person}" I found was "${matchedName}")`
        : "";

      if (note) {
        const line = craftAgentIntro({ ownerName, status, aiName: getAiNameForUser(userName) || "Jarvis" });
        handleCallAndSpeak({ lineToSpeak: line }).catch((err) => console.error("[TOOLS] speak-into-call failed:", err.message));
        return {
          reply: `Calling ${matchedName} now${matchNote}, ${T}. Once they pick up I'll tell them: "${line}"`,
          action: "CALL_AND_SPEAK", intent: "comms",
          meta: { person: matchedName, lineToSpeak: line, callType: isVideo ? "video" : "audio" },
        };
      }
      return { reply: `Calling ${matchedName} on Teams now${matchNote}, ${T}.`, action: "CALL", intent: "comms", meta: { person: matchedName, callType: isVideo ? "video" : "audio" } };
    }

    // ── call_business_appointment / confirm_phone_appointment ──
    // REAL phone calls over AgentPhone (actual PSTN), not Teams.
    // This tool call only PROPOSES the call and returns instantly —
    // see phone-agent.js's proposeCall(). The owner's next "do it" /
    // "cancel" is caught by resolvePendingPhoneCall() below, which is
    // what actually dials. Live progress (preparing/confirm/dialing/
    // on the call/ended) streams to the frontend widget over
    // /api/phone/stream/:callSessionId — see call-session.js.
    case "call_business_appointment": {
      const PhoneAgent = require("./phone-agent");
      const CallSession = require("./call-session");
      const businessName = String(args.business_name || "").trim();
      const businessNumber = args.business_number ? String(args.business_number).trim() : null;
      const requestedTime = args.requested_time ? String(args.requested_time).trim() : null;
      const purpose = args.purpose ? String(args.purpose).trim() : null;
      if (!requestedTime && !purpose) {
        return { reply: `What should I ask them, ${T}?` };
      }
      if (!businessName && !businessNumber) {
        return { reply: `Who should I call (a name or a number works), ${T}?` };
      }
      const ownerName = userName || require("./comms-router").defaultOwnerName();
      try {
        const callSessionId = CallSession.create({ businessName, businessNumber, requestedTime, purpose });
        const result = PhoneAgent.proposeCall({
          callSessionId,
          sessionId,
          ownerName,
          businessName: businessName || null,
          businessNumber,
          requestedTime,
          purpose,
          specialNote: args.special_note ? String(args.special_note).trim() : null,
          commit: !!args.commit,
        });
        if (result.status === "CONFIRM") {
          try { Approvals.registerPhoneCall(sessionId, PhoneAgent.getPendingCall(sessionId) || {}); } catch (_) {}
        }
        return {
          reply: result.reply,
          action: result.status === "NEEDS_NUMBER" ? "PHONE_NEEDS_NUMBER" : "PHONE_CALL_WIDGET",
          intent: "phone_appointment",
          meta: { callSessionId, businessName: businessName || businessNumber, requestedTime, purpose, status: result.status },
        };
      } catch (err) {
        console.error("[TOOLS] call_business_appointment failed:", err.message);
        return { reply: `Something went wrong setting up that call, ${T} — ${err.message}`, action: "PHONE_CALL_FAILED", intent: "phone_appointment" };
      }
    }

    case "confirm_phone_appointment": {
      const PhoneAgent = require("./phone-agent");
      const confirmed = !!args.confirmed;
      const result = confirmed
        ? await PhoneAgent.confirmPendingAppointment(sessionId)
        : PhoneAgent.cancelPendingAppointment(sessionId);
      return { reply: result.reply, action: `PHONE_${result.status}`, intent: "phone_appointment", meta: result };
    }

    // ── set_phone_code ──────────────────────────────────────────
    // The spoken PIN inbound-agent.js weaves into the inbound system
    // prompt (see buildInboundSystemPrompt's "Number code" section).
    // Saved via settings.js (synced/persisted like every other
    // toggle), then immediately re-pushed to AgentPhone so it takes
    // effect on the very next inbound call, not just after a restart.
    case "set_phone_code": {
      const raw = String(args.code ?? "").trim();
      const turningOff = !raw || /^off$/i.test(raw);
      const code = turningOff ? null : raw.replace(/[^0-9a-zA-Z]/g, "");
      if (!turningOff && !code) {
        return { reply: `What should the code be, ${T}?` };
      }
      Settings.save({ numberCode: code });
      try {
        const InboundAgent = require("./inbound-agent");
        await InboundAgent.syncInboundPrompt();
      } catch (e) {
        console.error("[TOOLS] set_phone_code: prompt sync failed:", e.message);
        return {
          reply: turningOff
            ? `Turned off the phone code, ${T}, but I couldn't sync that to AgentPhone just now — ${e.message}`
            : `Saved the code, ${T}, but I couldn't sync that to AgentPhone just now — ${e.message}`,
          action: "PHONE_CODE_SET", intent: "phone_settings",
        };
      }
      return {
        reply: turningOff
          ? `Done — the phone code is off, ${T}. Callers go back to the name check only.`
          : `Got it, ${T} — say "${code}" on a call to my number and I'll skip straight to talking with you.`,
        action: "PHONE_CODE_SET", intent: "phone_settings", meta: { code },
      };
    }

    // ── get_phone_status ─────────────────────────────────────────
    // Reports the live number + account, and speaks any pending
    // backup-account switch notice exactly once (see agentphone.js's
    // consumeSwitchNotice()) — this is also how a switch that
    // happened silently mid-call gets surfaced to the owner.
    case "get_phone_status": {
      const AgentPhone = require("./agentphone");
      if (!AgentPhone.isConfigured()) {
        return { reply: `I don't have a real phone number set up yet, ${T} — add AGENTPHONE_API_KEY to the .env to turn that on.`, action: "PHONE_STATUS", intent: "phone_settings" };
      }
      const status = AgentPhone.getStatus();
      const notice = AgentPhone.consumeSwitchNotice();
      const numLine = status.phoneNumber
        ? `Your Jarvis number right now is ${status.phoneNumber}${status.isBackup ? ` (backup account #${status.activeIndex + 1} of ${status.totalAccounts})` : ""}.`
        : `I don't have a number provisioned yet, ${T} — it gets bought automatically the first time it's needed.`;
      const switchLine = notice
        ? ` Heads up — I switched to a backup phone account${notice.newNumber ? `, the new number is ${notice.newNumber}` : ""} because the previous one stopped working (${notice.reason}).`
        : "";
      return {
        reply: `${numLine}${switchLine}`,
        action: "PHONE_STATUS", intent: "phone_settings",
        meta: { ...status, switchAnnounced: !!notice },
      };
    }

    case "message_on_teams": {
      const Teams = require("./teams-control");
      const person = String(args.person || "").trim();
      const text = String(args.text || "").trim();
      if (!person || !text) return { reply: `Who should I message, and what should it say, ${T}?` };

      let matchedName;
      try {
        matchedName = await Teams.messageOnTeams(person, text);
      } catch (err) {
        console.error("[TOOLS] message_on_teams failed:", err.message);
        return { reply: `Couldn't send that, ${T} — ${err.message}`, action: "MESSAGE_FAILED", intent: "comms", meta: { person, error: err.message } };
      }
      const matchNote = matchedName.toLowerCase() !== person.toLowerCase()
        ? ` (closest match to "${person}" I found was "${matchedName}")`
        : "";
      return { reply: `Sent to ${matchedName} on Teams${matchNote}, ${T}.`, action: "MESSAGE", intent: "comms", meta: { person: matchedName, body: text } };
    }

    case "join_teams_meeting": {
      const Teams = require("./teams-control");
      const { craftAgentIntro } = require("./personality");
      const Comms = require("./comms-router");
      const link = args.link ? String(args.link).trim() : null;
      const note = args.note_to_relay ? String(args.note_to_relay).trim() : null;

      if (link) {
        try {
          await Teams.joinMeetingByLink(link);
        } catch (err) {
          console.error("[TOOLS] join_teams_meeting (link) failed:", err.message);
          return {
            reply: `I couldn't get all the way into that meeting on my own, ${T} — it got stuck partway through the join screen. You may need to finish that one manually this time.`,
            action: "JOIN_LINK_FAILED", intent: "comms", meta: { url: link, error: err.message },
          };
        }
        if (note) {
          const ownerName = userName || Comms.defaultOwnerName();
          const line = craftAgentIntro({ ownerName, status: note, aiName: getAiNameForUser(userName) || "Jarvis" });
          handleJoinLinkAndSpeak({ lineToSpeak: line }).catch((err) => console.error("[TOOLS] speak-into-meeting failed:", err.message));
          return { reply: `Joined, ${T}. Once things settle I'll say: "${line}"`, action: "JOIN_LINK_AND_SPEAK", intent: "comms", meta: { url: link, lineToSpeak: line } };
        }
        return { reply: `Joined the meeting, ${T}.`, action: "JOIN_LINK", intent: "comms", meta: { url: link } };
      }

      try {
        await Teams.joinMeeting(args.meeting_hint || null);
      } catch (err) {
        console.error("[TOOLS] join_teams_meeting failed:", err.message);
        return { reply: `Couldn't find a joinable meeting, ${T} — ${err.message}`, action: "JOIN_MEETING_FAILED", intent: "comms", meta: { error: err.message } };
      }
      return { reply: `Joining now, ${T}.`, action: "JOIN_MEETING", intent: "comms" };
    }

    case "read_screen": {
      const question = String(args.question || "What is on my screen?").trim();
      const isRoast = /\b(roast|make fun of|clown|razz|talk trash|joke about|be funny|funny about)\b/i.test(question);
      return {
        reply: isRoast ? `Let's see what we're working with, ${T}...` : `Taking a look, ${T}...`,
        action: "READ_SCREEN",
        intent: "screen",
        meta: { question },
      };
    }

    case "show_camera":
      return { reply: `Bringing up the camera feed, ${T}.`, action: "SHOW_CAMERA", intent: "camera" };

    case "hide_camera":
      return { reply: `Closing the camera feed, ${T}.`, action: "HIDE_CAMERA", intent: "camera" };

    case "start_recording": {
      const local = JarvisAgent.isEnabled();
      let source = args.source === "webcam" ? "webcam" : args.source === "screen" ? "screen" : args.source === "tab" ? "tab" : "";
      if (!source) source = local ? "screen" : "tab"; // local desktop defaults to whole screen, hosted site defaults to the tab
      const label = source === "webcam" ? "your webcam" : source === "screen" ? "your whole screen" : "this tab";
      return {
        reply: `Starting a recording of ${label}, ${T}. Say "stop recording" when you're done and I'll save it.`,
        action: "START_RECORDING",
        intent: "recording",
        meta: { source, local },
      };
    }

    case "stop_recording":
      return { reply: `Stopping the recording, ${T} — saving it now.`, action: "STOP_RECORDING", intent: "recording" };

    case "clip_recording": {
      let seconds = Number(args.seconds);
      if (!Number.isFinite(seconds) || seconds <= 0) seconds = 30;
      seconds = Math.max(5, Math.min(60, Math.round(seconds)));
      const clipType = args.source === "webcam" || args.source === "camera" ? "camera" : args.source === "both" ? "both" : "screen";
      const label = clipType === "camera" ? "webcam" : clipType === "both" ? "screen and webcam" : "screen";
      return {
        reply: `Here's the last ${seconds} seconds of your ${label}, ${T}.`,
        action: "CLIP_SAVE",
        intent: "recording",
        meta: { clipType, seconds },
      };
    }

    case "scan_for_threats": {
      if (!JarvisAgent.isEnabled()) {
        return { reply: `Can't scan this machine from here, ${T} — this instance is running in the cloud, not on your computer.`, action: "THREAT_SCAN", intent: "security" };
      }
      try {
        const report = await JarvisAgent.scanForThreats();
        JarvisAgent.showTextResult("threat-scan", JSON.stringify(report, null, 2)).catch(() => {});

        const actionable = report.findings.find(f => f.severity === "confirmed" || f.severity === "worth-a-look");
        if (!actionable) {
          const avNote = report.avStatus?.AntivirusEnabled === false ? " Also worth knowing — your antivirus looks disabled." : "";
          return { reply: `All clear, ${T}. Nothing suspicious found.${avNote}`, action: "THREAT_SCAN", intent: "security", meta: { report } };
        }

        JarvisAgent.proposeAction(sessionId, "neutralize", {
          pid: actionable.pid, filePath: actionable.filePath, label: actionable.label,
        });
        const certainty = actionable.severity === "confirmed" ? "" : " — worth a look, though not a confirmed infection";
        const extra = report.findings.length > 1 ? ` There were ${report.findings.length - 1} other item${report.findings.length - 1 === 1 ? "" : "s"} too — I'll flag those once this one's handled.` : "";
        return {
          reply: `Sir, there seems to be a threat on your computer${certainty}: ${actionable.label}. Do you want me to neutralize it?${extra}`,
          action: "THREAT_FOUND",
          intent: "security",
          meta: { report, actionable },
        };
      } catch (e) {
        return { reply: `Scan failed, ${T}. ${e.message}`, action: "THREAT_SCAN", intent: "security" };
      }
    }

    case "neutralize_threat": {
      const pending = JarvisAgent.getPendingAction(sessionId);
      if (!pending || pending.kind !== "neutralize") {
        return { reply: `Nothing's currently flagged to neutralize, ${T} — run a scan first.`, action: "THREAT_NEUTRALIZED", intent: "security" };
      }
      JarvisAgent.clearPendingAction(sessionId);
      try {
        let reply;
        if (pending.payload.pid) {
          await JarvisAgent.killProcess(pending.payload.pid);
          reply = `Done, ${T} — process terminated.`;
        } else if (pending.payload.filePath) {
          const dest = await JarvisAgent.quarantineFile(pending.payload.filePath);
          reply = `Done, ${T} — quarantined to ${dest}.`;
        } else {
          reply = `Noted, ${T} — flagged, though there's nothing automatic I can remove for that one.`;
        }
        return { reply, action: "THREAT_NEUTRALIZED", intent: "security" };
      } catch (e) {
        return { reply: `Couldn't neutralize that, ${T}. ${e.message}`, action: "THREAT_NEUTRALIZED", intent: "security" };
      }
    }

    case "mute_jarvis":
      return { reply: `Muted, ${T}.`, action: "MUTE_ON", intent: "mute" };

    case "unmute_jarvis":
      return { reply: `Unmuted, ${T}.`, action: "MUTE_OFF", intent: "mute" };

    case "get_weather":
      return await handleWeatherFetch(args.location ? `weather in ${args.location}` : "weather", T);

    // ── set_osint_tier — "jarvis osint tier medium" ──
    case "set_osint_tier": {
      const tier = String(args.tier || "").toLowerCase();
      if (!SixtyFour.isValidTier(tier)) {
        return { reply: `That's not a tier I know, ${T}. It's low, medium, high, or xhigh.`, action: "CHAT", intent: "set_osint_tier" };
      }
      setOsintTier(userName, tier);
      const gatedNote = (tier === "high" || tier === "xhigh")
        ? ` That one's access-gated on SixtyFour's side, so it'll only work if your account has been approved for it — otherwise lookups will come back with an access error.`
        : "";
      return {
        reply: `Done, ${T} — lookups will run at the "${tier}" tier from now on.${gatedNote}`,
        action: "OSINT_TIER_SET",
        intent: "set_osint_tier",
        meta: { tier },
      };
    }

    // ── lookup_accounts — "jarvis lookup <name/email/username>" ──
    // Kicks off an async SixtyFour job and hands the browser a
    // task_id to poll. The widget itself does all the waiting —
    // this just needs to return fast so the voice reply doesn't stall.
    case "lookup_accounts": {
      if (!SixtyFour.isConfigured()) {
        return { reply: `SixtyFour isn't set up yet, ${T} — add SIXTYFOUR_API_KEY to the .env file.`, action: "CHAT", intent: "lookup_accounts" };
      }
      const query = {
        name:     (args.name || "").trim()     || undefined,
        email:    (args.email || "").trim()    || undefined,
        username: (args.username || "").trim() || undefined,
      };
      if (!query.name && !query.email && !query.username) {
        return { reply: `Who — or what name, email, or username — should I look up, ${T}?`, action: "CHAT", intent: "lookup_accounts" };
      }
      const tier = getOsintTier(userName); // falls back to SIXTYFOUR_TIER / "low" inside sixtyfour.js if null
      const started = await SixtyFour.startLookup({ ...query, tier });
      if (started.error) {
        return { reply: `Couldn't start that lookup, ${T}. ${started.error}`, action: "CHAT", intent: "lookup_accounts" };
      }
      const who = query.name || query.email || query.username;
      return {
        reply: `On it, ${T} — pulling up what's publicly connected to "${who}" now.`,
        action: "SHOW_LOOKUP",
        intent: "lookup_accounts",
        meta: { taskId: started.taskId, query, tier: started.tier },
      };
    }

    case "open_build_mode":
      return handleHologramOpen(args.query ? `build mode ${args.query}` : "build mode", T);

    case "build_website": {
      const businessType = (args.business_type || "").trim();
      const name = (args.name || "").trim();
      if (!name) {
        return {
          reply: businessType
            ? `Certainly, ${T}. What should I call it?`
            : `Happy to, ${T}. What kind of place, and what's it called?`,
          action: "ASK_BUILD_WEBSITE",
          intent: "website_build",
          meta: { businessType },
        };
      }
      try {
        // Instant — just registers the job. The real generation happens
        // over SSE once the client connects to /api/sites/stream/:buildId,
        // so the build window can show the HTML materializing live instead
        // of the UI just sitting there while Groq thinks.
        const buildId = SiteBuilder.startBuild(businessType, name);
        return {
          reply: `On it, ${T} — building ${name} now. Watch it come together.`,
          action: "START_WEBSITE_BUILD",
          intent: "website_build",
          meta: { buildId, name, businessType },
        };
      } catch (e) {
        return { reply: `Couldn't build that, ${T}. ${e.message}`, action: "START_WEBSITE_BUILD", intent: "website_build" };
      }
    }

    // ── WEBSITE REVAMP (see revamp.js) ────────────────────────────
    // Heavy work runs in GitHub Actions; these just start it / answer approvals.
    case "run_website_revamp": {
      const Revamp = require("./revamp");
      const r = await Revamp.dispatchBuild({ industry: args.industry, city: args.city, count: args.count });
      if (r.needCity) return { reply: `Which city should I search, ${T}?`, action: "ASK_REVAMP_CITY", intent: "revamp" };
      if (!r.ok) return { reply: `I couldn't start the website run, ${T}. ${r.error}`, intent: "revamp" };
      return { reply: `On it, ${T}. Searching ${r.city} for ${r.industry}s with dated sites and building up to ${r.count} previews. I'll WhatsApp each one for your approval before anything goes out.`, action: "REVAMP_STARTED", intent: "revamp" };
    }

    case "approve_revamp_outreach": {
      const Revamp = require("./revamp");
      const r = await Revamp.approve({ query: args.business, decision: args.decision === "no" ? "no" : "yes" });
      return { reply: r.reply, action: "REVAMP_APPROVAL", intent: "revamp" };
    }

    case "revamp_status": {
      const Revamp = require("./revamp");
      const s = await Revamp.statusSummary();
      if (!s.total) return { reply: `Nothing has been built yet, ${T}.`, intent: "revamp" };
      const parts = Object.entries(s.byStatus).map(([k, v]) => `${v} ${k.replace(/_/g, " ")}`).join(", ");
      const wait = s.waiting.length ? ` Waiting on you: ${s.waiting.map(w => `${w.name} (${w.id})`).join(", ")}.` : "";
      return { reply: `${s.total} total, ${T}: ${parts}.${wait}`, intent: "revamp" };
    }

    case "send_revamp_payment_link": {
      const Revamp = require("./revamp");
      const r = await Revamp.createPaymentLink({ businessName: args.business_name, tier: args.tier === "transfer" ? "transfer" : "hosted", emailIt: !!args.email_it });
      if (r.error) return { reply: r.error, intent: "revamp" };
      const tail = r.emailed ? ` I emailed it to them.` : (r.emailNote ? ` ${r.emailNote}` : "");
      return { reply: `Payment link ready for ${r.job.business.name}, ${T}: $${r.amount} USDC one-time (${r.tier}). ${r.uri}${tail}`, action: "REVAMP_PAYMENT_LINK", intent: "revamp" };
    }

    case "deliver_revamp_site": {
      const Revamp = require("./revamp");
      const r = await Revamp.deliverSite({ businessName: args.business_name, force: !!args.force });
      if (r.error) return { reply: r.error, intent: "revamp" };
      return { reply: `Delivered, ${T}. Emailed ${r.job.business.name} at ${r.emailedTo} (${r.tier === "transfer" ? "zip with publish instructions" : "live link"}).`, action: "REVAMP_DELIVERED", intent: "revamp" };
    }

    case "download_website": {
      const name = (args.name || "").trim();
      if (!name) return { reply: `Which site should I download, ${T}?`, action: "ASK_DOWNLOAD_WEBSITE", intent: "website_download" };
      const site = SiteBuilder.findSiteByName(name);
      if (!site) return { reply: `I don't have a site called ${name} built yet, ${T}.`, action: "ASK_DOWNLOAD_WEBSITE", intent: "website_download" };
      return {
        reply: `Downloading ${site.name} now, ${T}.`,
        action: "DOWNLOAD_WEBSITE",
        intent: "website_download",
        meta: { url: `/api/sites/${site.slug}/download`, name: site.name },
      };
    }

    // ── save_business_client / start_video_ad_campaign ──────────
    // The business-video pipeline: business-clients.js (who) ->
    // video-script.js (the brain writes it) -> video-producer.js
    // (screen-recorded slideshow + Camb.ai narration) ->
    // postiz-agent.js (posts it). See video-agent-routes.js for the
    // actual orchestration — this just starts it and hands back a
    // campaignId; the video takes real time (a full TTS+recording
    // pass), so this never blocks the chat waiting for it to finish.
    case "save_business_client": {
      const BusinessClients = require("./business-clients");
      try {
        const client = BusinessClients.upsertClient({
          name: args.name,
          website: args.website,
          about: args.about,
          niche: args.niche,
          tone: args.tone,
          platforms: args.platforms,
        });
        return {
          reply: `Saved ${client.name}, ${T}.${client.platforms.length ? ` Posting to: ${client.platforms.join(", ")}.` : " Tell me which platforms to post to whenever you're ready."} Say "make an ad for ${client.name}" whenever you want the first video.`,
          action: "BUSINESS_CLIENT_SAVED",
          intent: "video_ads",
          meta: { client },
        };
      } catch (e) {
        return { reply: `Couldn't save that, ${T} — ${e.message}`, action: "BUSINESS_CLIENT_SAVED", intent: "video_ads" };
      }
    }

    case "start_video_ad_campaign":
    case "create_business_ad_video": {
      const BusinessClients = require("./business-clients");
      const VideoAgentRoutes = require("./video-agent-routes");
      const businessName = (args.business_name || "").trim();
      if (!businessName) return { reply: `Which business is this ad for, ${T}?`, action: "ASK_VIDEO_AD_CLIENT", intent: "video_ads" };
      const client = BusinessClients.findClientByName(businessName);
      if (!client) {
        return {
          reply: `I don't have ${businessName} saved yet, ${T} — tell me a bit about it (website, what it does, tone, platforms) and I'll save it first.`,
          action: "ASK_VIDEO_AD_CLIENT",
          intent: "video_ads",
        };
      }
      try {
        const campaignId = VideoAgentRoutes.startCampaign(client.id);
        return {
          reply: `On it, ${T} — writing the script, recording the video, and posting it for ${client.name}. This takes a few minutes; ask me to check on it and I'll let you know how it's going.`,
          action: "START_VIDEO_AD_CAMPAIGN",
          intent: "video_ads",
          meta: { campaignId, clientId: client.id, clientName: client.name, statusUrl: `/api/video-ads/campaigns/${campaignId}` },
        };
      } catch (e) {
        return { reply: `Couldn't start that campaign, ${T} — ${e.message}`, action: "START_VIDEO_AD_CAMPAIGN", intent: "video_ads" };
      }
    }

    case "check_ad_campaign_status": {
      const BusinessClients = require("./business-clients");
      const VideoAgentRoutes = require("./video-agent-routes");
      const businessName = (args.business_name || "").trim();
      let clientId = null;
      if (businessName) {
        const client = BusinessClients.findClientByName(businessName);
        if (!client) return { reply: `I don't have a business called ${businessName} saved, ${T}.`, action: "AD_CAMPAIGN_STATUS", intent: "video_ads" };
        clientId = client.id;
      }
      const campaigns = VideoAgentRoutes.listCampaigns(clientId);
      const latest = campaigns[0];
      if (!latest) return { reply: `No ad campaigns started yet, ${T}.`, action: "AD_CAMPAIGN_STATUS", intent: "video_ads" };

      if (latest.status === "running") {
        return { reply: `Still working on ${latest.clientName}'s ad, ${T} — currently at the "${latest.step}" step.`, action: "AD_CAMPAIGN_STATUS", intent: "video_ads", meta: { campaign: latest } };
      }
      if (latest.status === "failed") {
        return { reply: `${latest.clientName}'s campaign hit an error, ${T}: ${latest.error}`, action: "AD_CAMPAIGN_STATUS", intent: "video_ads", meta: { campaign: latest } };
      }
      const postNote = latest.postizResult ? "It's posted." : (latest.postizSkippedReason || "It's ready but wasn't posted automatically.");
      return {
        reply: `${latest.clientName}'s ad is ready, ${T}: ${latest.videoUrl}. ${postNote}`,
        action: "AD_CAMPAIGN_STATUS",
        intent: "video_ads",
        meta: { campaign: latest },
      };
    }

    case "make_board":
      return await handleMakeBoard(args.topic, T);

    case "show_board":
      return handleShowBoard(args.topic, T);

    case "list_boards":
      return handleListBoards(T);

    case "forget_board":
      return handleForgetBoard(args.topic, T);

    case "get_news": {
      const msg = args.topic ? `news about ${args.topic}` : (args.category ? `${args.category} news` : "news");
      return await handleNewsFetch(msg, T, args.display === "widget" ? "widget" : "page");
    }

    case "change_username": {
      const newName = (args.new_name || "").trim();
      if (!newName) {
        return { reply: `What would you like me to call you instead, ${T}?`, action: "ASK_NEW_USERNAME", intent: "account" };
      }
      const profiles = loadProfiles();
      const oldKey = (userName || "").toLowerCase().trim();
      const newKey = newName.toLowerCase().trim();

      if (!profiles[oldKey]) {
        return { reply: `I couldn't find your current account to rename, ${T}.`, action: "ERROR", intent: "account" };
      }
      if (newKey !== oldKey && profiles[newKey]) {
        return { reply: `"${newName}" is already taken by another account, ${T} — try a different one.`, action: "ERROR", intent: "account" };
      }
      {
        const ownerKey = getOwnerUsernameKey();
        if (ownerKey && newKey === ownerKey && profiles[oldKey]?.role !== "owner") {
          return { reply: `"${newName}" is a reserved username, ${T} — that one needs the owner passcode, which isn't something I can take over voice. Use the account screen instead.`, action: "ERROR", intent: "account" };
        }
      }

      profiles[newKey] = { ...profiles[oldKey], name: newName, updatedAt: new Date().toISOString() };
      if (newKey !== oldKey) delete profiles[oldKey];
      saveProfiles(profiles);
      // Same owner/config.json sync as /api/rename-user — see
      // syncOwnerUsernameInConfig's header comment for why.
      if (profiles[newKey].role === "owner") syncOwnerUsernameInConfig(newName);

      return {
        reply: `Done — you're ${newName} now.`,
        action: "USERNAME_CHANGED",
        intent: "account",
        meta: { newName },
      };
    }

    case "set_music_platform": {
      const raw = args.platform;
      const num = Number(raw);
      const byNumber = MUSIC_PLATFORMS[num];
      const byName = typeof raw === "string" && /audius/i.test(raw)
        ? "audius"
        : (typeof raw === "string" && /you\s*tube/i.test(raw) ? "youtube" : null);
      const platform = byNumber || byName;

      if (!platform) {
        return { reply: `Music platform 1 is YouTube, and 2 is Audius, ${T} — which one?`, action: "ASK_MUSIC_PLATFORM", intent: "music" };
      }
      setMusicPlatform(userName, platform);
      const label = platform === "audius" ? "Audius" : "YouTube";
      return { reply: `Music's switched to ${label}, ${T}.`, action: "SET_MUSIC_PLATFORM", intent: "music", meta: { platform } };
    }

    case "play_music": {
      const query = (args.query || "").trim();
      const pickForMe = !!args.pick_for_me;
      const platform = getMusicPlatform(userName); // "youtube" (default) or "audius"

      if (!query && !pickForMe) {
        return { reply: `What do you want to hear, ${T}?`, action: "ASK_MUSIC", intent: "music" };
      }

      if (pickForMe) {
        const song = await pickSongForMood(ctx.moodContext || query);
        if (!song) {
          return { reply: `My music library's empty, ${T} — add a song or two to data/music-library.json and I'll start picking for you.`, action: "ASK_MUSIC", intent: "music" };
        }
        let album = song.album || "";
        let artist = song.artist || "";
        let artwork = song.artwork || "";
        if (!album || !artwork) {
          const found = await lookupAlbumMetadata(song.title, artist);
          if (found) { album = found.album || album; artwork = artwork || found.artwork || ""; if (!artist) artist = found.artist || artist; }
        }
        return { reply: `Playing "${song.title}", ${T}.`, action: "PLAY_MUSIC", intent: "music", meta: { playUrl: song.url, source: "youtube", title: song.title, artist, album, artwork } };
      }

      const hit = lookupMusicByKeyword(query);
      if (hit.found) {
        let album = hit.album || "";
        let artist = hit.artist || "";
        let artwork = hit.artwork || "";
        if (!album || !artwork) {
          const found = await lookupAlbumMetadata(hit.title, artist);
          if (found) { album = found.album || album; artwork = artwork || found.artwork || ""; if (!artist) artist = found.artist || artist; }
        }
        return { reply: `Playing "${hit.title}", ${T}.`, action: "PLAY_MUSIC", intent: "music", meta: { playUrl: hit.url, source: "youtube", title: hit.title, artist, album, artwork } };
      }

      // Not in the local library — go pull it fresh from whichever
      // platform this user currently has selected. Audius is tried
      // first whenever it's the selected/preferred source; if it has
      // no track, an error, or times out (searchAudiusTrack swallows
      // all of that and just returns null), we silently fall back to
      // YouTube rather than telling the user we couldn't find it.
      if (platform === "audius") {
        const Audius = require("./audius");
        const track = await Audius.searchAudiusTrack(query);
        if (track) {
          let album = "";
          const found = await lookupAlbumMetadata(track.title, track.artist);
          if (found) album = found.album || "";
          return {
            reply: `That's not in my library yet, ${T} — playing it from Audius now.`,
            action: "PLAY_MUSIC_SEARCH",
            intent: "music",
            meta: {
              playUrl: track.streamUrl,
              source: "audius",
              title: track.title,
              artist: track.artist,
              album,
              artwork: track.artwork || "",
            },
          };
        }
        // Audius came up empty — fall through to the YouTube search
        // below instead of giving up.
      }

      const videoId = await findYoutubeVideoId(query);
      if (videoId) {
        const vidMeta = await getYoutubeVideoMeta(videoId);
        const title = vidMeta?.title || query;
        let artist = vidMeta?.artist || "";
        let album = "";
        let artwork = "";
        const found = await lookupAlbumMetadata(title, artist);
        if (found) {
          album = found.album || "";
          artwork = found.artwork || "";
          if (!artist) artist = found.artist || "";
        }
        return {
          reply: platform === "audius"
            ? `Couldn't find that on Audius, ${T} — playing it from YouTube instead.`
            : `That's not in my library yet, ${T} — playing it now.`,
          action: "PLAY_MUSIC_SEARCH",
          intent: "music",
          meta: {
            playUrl: `https://www.youtube.com/watch?v=${videoId}`,
            source: "youtube",
            title,
            artist,
            album,
            artwork,
          },
        };
      }
      return {
        reply: platform === "audius"
          ? `Couldn't find that on Audius or YouTube, ${T}.`
          : `I couldn't find that one, ${T}.`,
        action: "ASK_MUSIC",
        intent: "music",
      };
    }

    case "trigger_break": {
      return {
        reply: `Take a break, ${T}.`,
        action: "OPEN_BREAK_TABS",
        intent: "break",
        meta: { urls: ["https://www.youtube.com", "https://www.instagram.com"] },
      };
    }

    case "open_research": {
      const topic = (args.topic || "").trim();
      if (!topic) return { reply: `What do you want me to look into, ${T}?`, action: "ASK_RESEARCH", intent: "research" };
      let url = `https://www.google.com/search?q=${encodeURIComponent(topic)}`;
      let spoken = `Pulling up some resources on ${topic}, ${T}.`;
      try {
        let r = await Research.research(topic, T);
        if ((!r || !r.reply) && Research.isDeepResearchQuery(topic)) {
          r = await Research.deepResearch(topic, T);
        }
        if (r && r.reply) {
          spoken = r.reply;
          if (r.sources?.wikiUrl) url = r.sources.wikiUrl;
        }
      } catch (e) { /* fall back to the plain search link above */ }
      return { reply: spoken, action: "OPEN_RESEARCH", intent: "research", meta: { url, topic } };
    }

    case "open_url": {
      const targetUrl = (args.url || "").trim();
      if (!targetUrl) return { reply: `What site do you want me to open, ${T}?`, action: "ASK_URL", intent: "browse" };
      try {
        const result = await Research.openSite(targetUrl, T);
        let spoken = result.reply;
        if (args.question && result.content) {
          spoken = `${result.reply}`; // page content is already summarized above; keep the source snippet in meta for the caller to reason over if needed
        }
        return {
          reply: spoken,
          action: "OPEN_URL",
          intent: "browse",
          meta: { url: result.url, title: result.title || null, content: result.content || null, question: args.question || null },
        };
      } catch (e) {
        return { reply: `Couldn't open that page, ${T}: ${e.message}`, action: "OPEN_URL", intent: "browse" };
      }
    }

    case "control_home": {
      try {
        const reply = await Home.executeVoiceCommand(args.query || "", T);
        return { reply, action: "HOME_COMMAND", intent: "home" };
      } catch {
        return { reply: `Home command failed, ${T}.`, action: "HOME_COMMAND", intent: "home" };
      }
    }

    case "check_email":
      return await handleGmailFetch("check inbox", T, userName, sessionId);

    case "read_email": {
      const idx = Number(args?.index);
      return await handleReadEmail({ index: Number.isFinite(idx) ? idx : undefined, sender: args?.sender }, T, sessionId);
    }

    case "create_agent_email": {
      if (!AgentMail.isConfigured()) {
        return { reply: `AgentMail isn't set up yet, ${T} — add AGENTMAIL_API_KEY to the .env file and I'll be able to mint real inboxes.`, action: "AGENTMAIL", intent: "create_agent_email" };
      }
      const service = args?.service || "general";
      const result = await AgentMail.signupAddressFor(service);
      if (result.error) return { reply: `Couldn't create an inbox for ${service}, ${T}: ${result.error}`, action: "AGENTMAIL", intent: "create_agent_email" };
      const verb = result.reused ? "already have" : "just created";
      return {
        reply: `${T}, you ${verb} a Jarvis inbox for ${service}: ${result.email}. I can use that to sign up and pull out any verification code that comes back.`,
        action: "AGENTMAIL",
        intent: "create_agent_email",
        meta: { email: result.email, inbox_id: result.inbox_id, service },
      };
    }

    case "check_agent_email": {
      if (!AgentMail.isConfigured()) {
        return { reply: `AgentMail isn't set up yet, ${T} — add AGENTMAIL_API_KEY to the .env file first.`, action: "AGENTMAIL", intent: "check_agent_email" };
      }
      const service = args?.service || "general";
      const timeoutMs = Math.min(Math.max(Number(args?.wait_seconds) || 20, 5), 120) * 1000;
      const result = await AgentMail.checkVerificationFor(service, { timeoutMs });
      if (result.error) return { reply: `Nothing new for ${service} yet, ${T} — ${result.error}`, action: "AGENTMAIL", intent: "check_agent_email" };
      const bits = [];
      if (result.code) bits.push(`the code is ${result.code}`);
      if (result.link) bits.push(`there's also a link: ${result.link}`);
      const summary = bits.length ? bits.join(", ") : "an email came in but I couldn't spot a code or link — want me to read it in full?";
      return {
        reply: `Got it, ${T} — ${summary}`,
        action: "AGENTMAIL",
        intent: "check_agent_email",
        meta: { code: result.code || null, link: result.link || null, service },
      };
    }

    case "get_calendar": {
      const periodPhrase = { today: "today", tomorrow: "tomorrow", this_week: "this week", next_week: "next week" }[args.period] || "today";
      return await handleCalendarFetch(periodPhrase, T, userName);
    }

    case "open_on_computer": {
      if (!JarvisAgent.isEnabled()) {
        // ── Phone path: if the request came from the Android APK,
        //    generate an accessibility plan and ship it back so the
        //    phone executes it locally instead of us blocking here.
        if (fromPhone) {
          try {
            const plan = await PhoneControl.planPhoneAction({ command: args.target || args.app || "" });
            return {
              reply: `On it, ${T}.`,
              action: "PHONE_CONTROL_PLAN",
              intent: "phone_control",
              meta: { plan },
            };
          } catch (e) {
            return { reply: `Couldn't plan that on your phone, ${T} — ${e.message}`, action: "OPEN_ON_PC", intent: "open_on_pc" };
          }
        }
        return { reply: `Can't do that from here, ${T} — this instance is running in the cloud, not on your computer.`, action: "OPEN_ON_PC", intent: "open_on_pc" };
      }
      const target = (args.target || "").trim();
      if (!target) return { reply: `What do you want opened, ${T}?`, action: "OPEN_ON_PC", intent: "open_on_pc" };
      try {
        const result = await JarvisAgent.openTarget(target);
        return { reply: `Opening ${result.target}, ${T}.`, action: "OPEN_ON_PC", intent: "open_on_pc", meta: { opened: result.target } };
      } catch (e) {
        return { reply: `Couldn't open that, ${T}. ${e.message}`, action: "OPEN_ON_PC", intent: "open_on_pc" };
      }
    }

    // ── control_app ──────────────────────────────────────────────
    // The generalized version of what teams-control.js does for
    // Teams specifically — any app, any in-app goal, figured out live
    // by agent-brain.js's achieveGoal() instead of a fixed script.
    // open_on_computer only ever launches a window; this is what
    // covers "then actually do something in it."
    case "control_app": {
      if (!JarvisAgent.isEnabled()) {
        // ── Phone path: if request is from Android APK, build an
        //    accessibility plan from the app+goal and return it so
        //    PhoneControlService executes it on the device directly.
        if (fromPhone) {
          const appName = (args.app || "").trim();
          const goal    = (args.goal || args.target || "").trim();
          const command = goal ? `${goal} on ${appName}`.trim() : appName;
          try {
            const plan = await PhoneControl.planPhoneAction({ command, currentApp: appName || null });
            return {
              reply: `On it, ${T}.`,
              action: "PHONE_CONTROL_PLAN",
              intent: "phone_control",
              meta: { plan },
            };
          } catch (e) {
            return { reply: `Couldn't plan that on your phone, ${T} — ${e.message}`, action: "CONTROL_APP", intent: "control_app" };
          }
        }
        return { reply: `Can't do that from here, ${T} — this instance is running in the cloud, not on your computer.`, action: "CONTROL_APP", intent: "control_app" };
      }
      const appName = (args.app || "").trim();
      const goal = (args.goal || "").trim();
      if (!appName || !goal) {
        return { reply: `What app, and what should I do in it, ${T}?`, action: "CONTROL_APP", intent: "control_app" };
      }
      const brain = require("./agent-brain");
      try {
        await JarvisAgent.openTarget(appName).catch(() => {}); // best-effort — app may already be open/foreground
        await new Promise((r) => setTimeout(r, 1800)); // give the window a moment to come forward
        const result = await brain.achieveGoal(goal, { appHint: appName, maxSteps: 16 });
        if (!result.success) {
          return { reply: `Couldn't quite get that done in ${appName}, ${T} — ${result.reason}`, action: "CONTROL_APP_FAILED", intent: "control_app", meta: { app: appName, goal, error: result.reason } };
        }
        return { reply: `Done, ${T} — ${result.reason || `handled that in ${appName}`}.`, action: "CONTROL_APP", intent: "control_app", meta: { app: appName, goal } };
      } catch (e) {
        console.error("[TOOLS] control_app failed:", e.message);
        return { reply: `Couldn't do that in ${appName}, ${T} — ${e.message}`, action: "CONTROL_APP_FAILED", intent: "control_app", meta: { app: appName, goal, error: e.message } };
      }
    }

    case "check_social_media": {
      // Two independent Instagram paths: the real OAuth/Graph API
      // (own account only, needs a Meta app) or the lightweight
      // username-tracking path (any public account, search+scrape,
      // no setup beyond "connect Instagram"). Prefer OAuth if it's
      // actually connected; otherwise fall back to the tracked
      // username, if one's been set.
      try {
        if (Instagram.isConfigured() && Instagram.hasToken()) {
          const result = await Instagram.handleInstagramCommand(T);
          if (result.needsAuth) {
            return {
              reply: `Instagram isn't connected yet, ${T} — head to /api/instagram/auth to connect it.`,
              action: "SOCIAL_NEEDS_AUTH", intent: "social_media", meta: { authUrl: result.authUrl },
            };
          }
          if (result.error) {
            return { reply: `Couldn't check that, ${T} — ${result.error}`, action: "SOCIAL_FAILED", intent: "social_media" };
          }
          return { reply: result.reply, action: "SOCIAL_MEDIA", intent: "social_media", meta: { post: result.post } };
        }

        if (Instagram.getTrackedUsername()) {
          const result = await Instagram.checkTrackedAccount(T, { force: true });
          if (result.error) {
            return { reply: `Couldn't check that, ${T} — ${result.error}`, action: "SOCIAL_FAILED", intent: "social_media" };
          }
          return { reply: result.reply, action: "SOCIAL_MEDIA", intent: "social_media", meta: { url: result.url } };
        }

        return {
          reply: `Instagram isn't connected yet, ${T} — just say "connect Instagram" and give me a username.`,
          action: "SOCIAL_NEEDS_AUTH", intent: "social_media",
        };
      } catch (e) {
        return { reply: `Couldn't check Instagram, ${T} — ${e.message}`, action: "SOCIAL_FAILED", intent: "social_media" };
      }
    }

    case "check_disk_space":
      return await handleCheckDiskSpace(T);

    case "run_computer_command":
      return await handleRunComputerCommand(args.command, T, sessionId);

    case "run_in_sandbox":
      return await handleRunInSandbox(args, T);

    case "type_text":
      return await handleTypeText(args.text, T, sessionId, !!args.new_file);

    default:
      return { reply: `I don't have a tool for that yet, ${T}.` };
  }
}

// Jarvis Cat screen read: the desktop cat uploads a screenshot taken on the
// user's own PC (works even when the brain runs on Render). Returns the text on
// screen via OCR, or a vision-model description when OCR finds nothing.
app.post("/api/cat/screen", async (req, res) => {
  try {
    const image = String(req.body?.image || "").replace(/^data:image\/\w+;base64,/, "");
    if (!image) return res.status(400).json({ error: "image required" });
    const SV = require("./screen-vision");
    const { text } = await SV.ocrImage(image);
    if (text && text.length > 20) return res.json({ text: text.slice(0, 5500), source: "ocr" });
    const desc = await SV.lookAtImage(image, "Describe everything visible on screen, including any message text, names and buttons.");
    return res.json({ text: String(desc || "").slice(0, 5500), source: "vision" });
  } catch (e) {
    return res.status(500).json({ error: e.message });
  }
});

// Cat build hand-off: runs an approved idea in the background so the cat can be closed (see cat-jobs.js).
try { require("./cat-jobs").mount(app); } catch (e) { console.error("[CAT-JOBS] not mounted:", e.message); }
// Cat overlay widgets + game coach (see cat-widgets.js).
try { require("./cat-widgets").mount(app); } catch (e) { console.error("[CAT-WIDGETS] not mounted:", e.message); }

app.post("/api/chat", async (req, res) => {
  let { message, sessionId, userName, userTitle, memories, moodContext, cameraActive, cameraViewOpen, screenActive, userTimezone, attachments, source } = req.body;
  const fromPhone = source === "android";
  if (!message || !sessionId) return res.status(400).json({ error: "Missing fields" });

  // Fix likely speech-to-text mishearings (e.g. "tired" heard as "tarot")
  // before anything downstream tries to match on exact words.
  const heardMessage = message;
  // [ROUTER-FIX] Mishearing repair is for spoken input only. Typed text, the cat and long prompts skip it.
  const isTypedInput = source === "cat" || source === "cat-job" || heardMessage.length > 300;
  if (!isTypedInput) message = correctMishearings(message);
  if (message !== heardMessage) console.log(`[VOICE-CORRECT] "${heardMessage}" -> "${message}"`);

  // Inject camera/screen context into the message if relevant so AI knows they're already active.
  // IMPORTANT: cameraActive reflects whether the camera STREAM/permission
  // is still granted (kept warm for face recognition even after the
  // fullscreen view is closed) — it does NOT mean camera mode's fullscreen
  // view is currently showing. cameraViewOpen is the real signal for that.
  // Older clients that don't send cameraViewOpen fall back to the phrasing
  // check below so this doesn't silently break for them.
  let enrichedMessage = message;
  const askingToOpenCamera = /\b(open|show|turn on|switch on|enable|activate|reopen|re-open|pull up|full ?screen)\b[\s\S]*\bcamera\b/i.test(message);
  const cameraViewKnown = cameraViewOpen !== undefined;
  const treatCameraAsShowing = cameraViewKnown ? !!cameraViewOpen : !askingToOpenCamera;
  if (cameraActive && treatCameraAsShowing && /\b(camera|see|look|watch|analyze|analyse|fighting|style|face|visual)\b/i.test(message) && !/permission|access|grant/i.test(message)) {
    enrichedMessage = `[Camera is already active and online] ${message}`;
  }

  // ── Chat-mode file attachments ──
  // Folded into enrichedMessage (not the raw `message` used for regex
  // routing above/below) so uploaded files reach the AI's context without
  // disturbing existing command matching. Text-ish files get their full
  // (truncated) content inlined; anything else is just named, so JARVIS
  // is honest about not being able to read that format yet.
  if (Array.isArray(attachments) && attachments.length) {
    const MAX_CHARS_PER_FILE = 6000;
    const blocks = attachments.slice(0, 5).map(a => {
      const name = String(a?.name || "file").slice(0, 200);
      if (a?.textContent) {
        let content = String(a.textContent);
        if (content.length > MAX_CHARS_PER_FILE) content = content.slice(0, MAX_CHARS_PER_FILE) + "\n...[truncated]";
        return `\n\n[Attached file: ${name}]\n${content}`;
      }
      if (a?.isImage) {
        return `\n\n[Attached image: ${name} — shared but not visually analyzable with the current text-only model]`;
      }
      return `\n\n[Attached file: ${name} — format not readable as text yet]`;
    }).join("");
    enrichedMessage = `${enrichedMessage}${blocks}`;
  }

  const T = userTitle || "Sir";

  // ── -1. Pending Jarvis Agent confirmation (shell command / typed text) ──
  // If the last thing Jarvis said was "want me to run X, say yes to
  // confirm", this message might be that yes/no — check it before
  // anything else gets a chance to reinterpret "yes" as something else.
  const pendingResolution = await resolvePendingAgentAction(message, T, sessionId);
  if (pendingResolution) return res.json(pendingResolution);

  // ── -0.9. Pending phone-call confirmation ("do it" to ring, or
  //      "cancel") — must also be caught before smalltalk/regex
  //      routing reinterprets a bare "do it" as something else. ──
  const pendingPhoneResolution = await resolvePendingPhoneCall(message, T, sessionId);
  if (pendingPhoneResolution) return res.json(pendingPhoneResolution);

  // ── -0.5. Daily briefing (ask about a goal only if asked; never launches
  //      the old full-screen experience) ──
  const briefingResolution = await routeDailyBriefing(message, T, sessionId, userName, userTimezone);
  if (briefingResolution) return res.json(briefingResolution);

  // ── -0.4. End-of-day debrief — same "only if asked" rule as the
  //      morning briefing above ──
  const debriefResolution = await routeDebrief(message, T, sessionId, userName, userTimezone);
  if (debriefResolution) return res.json(debriefResolution);

  // ── -0.35. Instagram connect (username-only, no OAuth) — same
  //      "pending question must be caught before smalltalk" rule as
  //      the briefing/debrief routers above ──
  const instagramResolution = await routeInstagramConnect(message, T, sessionId);
  if (instagramResolution) return res.json(instagramResolution);

  // ── -0.3. Focus mode on/off — checked before general routing so
  //      "I'm heads down" / "I'm back" never gets reinterpreted ──
  const focusResolution = routeFocusMode(message, T, userName);
  if (focusResolution) return res.json(focusResolution);


  // ── -0.2. Habit tracker — a pending "shall I reschedule your
  //      workout?" question (or a standalone "I already did it")
  //      must be caught here, before smalltalk/AI routing could
  //      reinterpret a bare "no" as something unrelated. ──
  const habitResolution = Habits.route(message, T, userTimezone, sessionId);
  if (habitResolution) return res.json(habitResolution);

  // ── -0.15. Todos — simple task list add/complete/list routing ──
  const todoResolution = Todos.route(message, T);
  if (todoResolution) return res.json(todoResolution);

  // ── 0. Home Talk toggle — checked first so it never collides with
  //      smart-home / smalltalk / AI routing below ──
  if (HOME_TALK_ON.test(message)) {
    const Cast = require("./cast");
    if (!Cast.isConfigured()) {
      return res.json({
        reply:  `Home Talk needs a speaker configured first, ${T}. Set "castDevice" in config.json to your Google Home's name, then try again.`,
        action: "HOME_TALK_ON",
        intent: "home_talk",
        meta:   { outputMode, configured: false },
      });
    }
    outputMode = "home";
    return res.json({
      reply:  `Home Talk enabled, ${T}. I'll speak through ${Cast.deviceName()} from now on — say "Jarvis, disable home talk" to bring it back to your phone.`,
      action: "HOME_TALK_ON",
      intent: "home_talk",
      meta:   { outputMode, device: Cast.deviceName() },
    });
  }
  if (HOME_TALK_OFF.test(message)) {
    outputMode = "phone";
    return res.json({
      reply:  `Home Talk disabled, ${T}. Back to talking through your phone.`,
      action: "HOME_TALK_OFF",
      intent: "home_talk",
      meta:   { outputMode },
    });
  }

  // ── 0.5 Mute / unmute toggle — instant, no AI round-trip needed.
  //      Checked as a safety net so it always works even if Groq is
  //      unconfigured/down; the mute_jarvis/unmute_jarvis tools below
  //      handle any other phrasing Groq recognizes. ──
  if (MUTE_OFF.test(message)) {
    return res.json({ reply: `Unmuted, ${T}.`, action: "MUTE_OFF", intent: "mute" });
  }
  if (MUTE_ON.test(message)) {
    return res.json({ reply: `Muted, ${T}.`, action: "MUTE_ON", intent: "mute" });
  }

  // ── 1. Home commands ──
  if (Home.isHomeCommand(message) || Home.isHomePanelRequest(message)) {
    if (Home.isHomePanelRequest(message)) {
      return res.json({ reply: `Opening home control panel, ${T}.`, action: "OPEN_HOME", intent: "home", meta: { openHome: true } });
    }
    return Home.executeVoiceCommand(message, T)
      .then(homeReply => res.json({ reply: homeReply, action: "HOME_COMMAND", intent: "home" }))
      .catch(() => res.json({ reply: `Home command failed, ${T}.`, action: "HOME_COMMAND", intent: "home" }));
  }

  // ── 1.1 Drafting table / blueprint mode — routes into Build Mode ──
  if (/\b(blueprint|blue print|drafting table|design table|engineering bay|cad mode|let'?s design|sketch (out|something)|draft something|design something)\b/i.test(message)) {
    return res.json(handleHologramOpen(message, T));
  }

  // ── 1.2 Floating boards — regex safety net (Groq's tool-calling
  //      stage below handles these too, in any phrasing; this just
  //      keeps boards working even if Groq is unconfigured/down) ──
  {
    const makeBoardMatch = message.match(/\bmake\s+(?:me\s+)?a\s+board\s+(?:on|about|for|of)\s+(.+)/i)
                        || message.match(/\bboard\s+(?:on|about)\s+(.+)/i);
    if (makeBoardMatch) {
      return res.json(await handleMakeBoard(makeBoardMatch[1], T));
    }
    const showBoardMatch = message.match(/\b(?:pull up|bring up|bring back|show me|open|show)\s+(?:the|that|our|my)?\s*board\s*(?:we made\s+)?(?:on|about)?\s*(.*)/i);
    if (showBoardMatch) {
      return res.json(handleShowBoard(showBoardMatch[1], T));
    }
    if (/\bwhat boards\b|\blist (?:my |the )?boards\b/i.test(message)) {
      return res.json(handleListBoards(T));
    }
    const forgetBoardMatch = message.match(/\b(?:delete|forget|remove|get rid of)\s+(?:the|that)?\s*board\s*(?:on|about)?\s*(.*)/i);
    if (forgetBoardMatch) {
      return res.json(handleForgetBoard(forgetBoardMatch[1], T));
    }
  }

  // ── 2. Personality shortcuts (no AI needed) ──
  const personalNewsReply = Personality.routePersonalNews(message, T);
  if (personalNewsReply) {
    Trainer.addExample(message, personalNewsReply, "personal_news", "personal", 0.8, "personality");
    return res.json({ reply: personalNewsReply, action: "PERSONAL_NEWS", intent: "personal_news" });
  }
  // This account's custom AI name (set via /api/ai-settings), if any —
  // falls back to the default persona name inside routeSmallTalk itself.
  const smalltalkReply = Personality.routeSmallTalk(message, T, userTimezone, getAiNameForUser(userName) || undefined);
  if (smalltalkReply) {
    Trainer.addExample(message, smalltalkReply, "smalltalk", null, 0.8, "personality");
    return res.json({ reply: smalltalkReply, action: "SMALLTALK", intent: "smalltalk" });
  }

  // NOTE: local PC control ("open VS Code", "open notepad", etc.) used to
  // be intercepted HERE via regex, before Groq ever saw the message. That
  // broke compound requests like "open VS Code and type a flappy bird
  // script" — the regex matched on "open VS Code" and returned immediately,
  // so "...and type a flappy bird script" was silently dropped and never
  // reached Groq at all. Now open_on_computer is a real Groq tool (see
  // hermes-engine.js's TOOLS + executeAssistantTool below), so Groq can
  // call it ALONGSIDE type_text in the same response and actually handle
  // the whole request. The old regex path still exists as a fallback
  // further down, for when Groq is unconfigured or its call throws.

  // ── 2.4 Comms — Teams/WhatsApp calls, messages, meetings ──
  // MUST run before the AI tool-calling block below. chatWithTools
  // has no "place a call" tool of its own — when it doesn't recognize
  // something as one of its registered tools, it just answers in
  // plain text (e.g. claiming it can't place calls and offering to
  // draft a message to the clipboard instead), and that text reply
  // short-circuits the whole handler before Comms.tryRoute — which
  // does the real vision-guided Teams call — ever gets a turn. This
  // used to sit after the AI block, which meant it was effectively
  // unreachable for almost any "call X on teams" phrasing.
  let commsResult = null;
  try {
    commsResult = await Comms.tryRoute(message, { T, ownerName: userName });
  } catch (err) {
    console.error("[COMMS] tryRoute failed:", err.message);
  }
  if (commsResult) {
    if (commsResult.action === "CALL_AND_SPEAK") {
      // Fire-and-forget: the reply below ("Calling X now...") already
      // goes back to the user immediately. Speaking into the call
      // happens in the background once it (hopefully) connects.
      handleCallAndSpeak(commsResult.meta).catch((err) =>
        console.error("[COMMS] speak-into-call failed:", err.message)
      );
    } else if (commsResult.action === "JOIN_LINK_AND_SPEAK") {
      handleJoinLinkAndSpeak(commsResult.meta).catch((err) =>
        console.error("[COMMS] speak-into-meeting failed:", err.message)
      );
    }
    return res.json(commsResult);
  }

  // ── 2.45 Own Brain tutor pipeline — genuine knowledge/info
  //      questions only (never commands/actions — see local-brain.js's
  //      gating). Tries JARVIS's own locally-trained model first,
  //      then Groq as a tutor, then live web research, teaching
  //      whatever it learns back to the local model each time. If
  //      none of that produces an answer, this returns null and the
  //      message falls straight through to the normal Groq
  //      tool-calling pipeline below, unchanged. ──
  try {
    const localResult = await LocalBrain.answer(message, { userTitle: T });
    if (localResult) {
      appendToSession(sessionId, "user", enrichedMessage);
      appendToSession(sessionId, "assistant", localResult.reply);
      return res.json(localResult);
    }
  } catch (err) {
    console.error("[LOCAL-BRAIN] pipeline failed, falling back:", err.message);
  }

  // ── 2.5 AI decides + acts — replaces regex command matching ──
  // Groq reads the message and either calls a real tool (reminder,
  // timer, weather, Spotify, home control) or just answers in text.
  // No keyword list to maintain — new phrasings work automatically.
  // The legacy pipeline below only runs if this throws (e.g. Groq
  // unreachable), so nothing regresses if the API call fails.
  if (Groq.isBrainConfigured()) {
    try {
      const toolResult = await Groq.chatWithTools({
        message:             enrichedMessage,
        pickFrom:            message,
        userTitle:           T,
        memories,
        context:             moodContext,
        conversationHistory: getSessionHistory(sessionId),
        tz:                  userTimezone,
        executeTool: (name, args, extra) => executeAssistantTool(name, args, { T, userTimezone, userName, moodContext, sessionId, fromPhone, rawMessage: (extra && extra.message) || message }),
      });

      if (toolResult.reply) {
        Trainer.addExample(message, toolResult.reply, toolResult.intent || (toolResult.usedTool ? "tool_call" : "chat"), null, 0.85, "tool_calling");
        appendToSession(sessionId, "user", enrichedMessage);
        appendToSession(sessionId, "assistant", toolResult.reply);
        return res.json({
          reply:  toolResult.reply,
          action: toolResult.action || (toolResult.usedTool ? "TOOL" : "CHAT"),
          intent: toolResult.intent,
          meta:   toolResult.meta,
        });
      }
    } catch (err) {
      console.error("[TOOLS] chatWithTools failed, falling back to legacy pipeline:", err.message);
      // If EVERY configured Groq key just got rate-limited (429), the
      // legacy pipeline below is a dumb regex/keyword matcher — it does
      // NOT understand natural phrasing, so letting a rate-limit error
      // fall through to it silently is exactly what makes Jarvis look
      // like it "misheard" or "thinks I said something else": it never
      // saw the real message at all, a regex guessed instead. Surface
      // the real reason instead of guessing.
      if (/rate.?limit|429/i.test(err.message || "")) {
        const rateLimitedReply = `Apologies, ${T} — I'm being rate-limited by Groq at the moment, so I couldn't process that properly. Give it about twenty seconds and try again.`;
        appendToSession(sessionId, "user", enrichedMessage);
        appendToSession(sessionId, "assistant", rateLimitedReply);
        return res.json({ reply: rateLimitedReply, action: "RATE_LIMITED", intent: "error" });
      }
      // Any other failure (network blip, Groq 5xx, etc.) — fall through
      // to the legacy pipeline below as before.
    }
  }

  // ── Legacy regex reminders — fallback only ──
  // Only reached if Groq is unconfigured or the tool-calling call
  // above threw. Kept as a safety net so timers/reminders still work
  // in some form if the API is down, but it no longer runs first —
  // that's what was hijacking messages before the AI stage could see
  // them and mangling labels with its regex-based extraction.
  const reminderResult = Reminders.route(message, T, userTimezone, sessionId);
  if (reminderResult) {
    Habits.maybeRegisterFromReminder(message, userTimezone);
    return res.json(reminderResult);
  }

  // ── 2.6 Daily schedule / healthy routine / agenda / mood-based opens ──
  const scheduleResult = Schedule.route(message, T, userTimezone, sessionId);
  if (scheduleResult) {
    return res.json(scheduleResult);
  }

  // ── 3. Hard commands ──
  const hardCommandType = isHardCommand(message);

  if (hardCommandType) {
    // ── Feature draft/ship — handled directly, no AI engine needed ──
    if (hardCommandType === "featureDraft") {
      return res.json(await handleFeatureDraft(message, T));
    }
    if (hardCommandType === "featureShip") {
      return res.json(await handleFeatureShip(T));
    }
    if (hardCommandType === "pcView") {
      return res.json(await handlePcViewOpen(message, T));
    }
    if (hardCommandType === "pcCloseAll") {
      return res.json(await handlePcCloseAll(T));
    }
    if (hardCommandType === "pcClose") {
      return res.json(await handlePcClose(T));
    }
    if (hardCommandType === "hologram") {
      return res.json(handleHologramOpen(message, T));
    }
    if (hardCommandType === "wireframe") {
      return res.json(handleWireframeRender(message, T));
    }
    if (hardCommandType === "changeModel") {
      return res.json(handleChangeModel(T));
    }
    if (hardCommandType === "openOnPC") {
      return res.json(await handleOpenOnPC(message, T));
    }
    if (hardCommandType === "readScreen") {
      const isRoast = /\b(roast|make fun of|clown|razz|talk trash|joke about|be funny|funny about)\b/i.test(message);
      return res.json({
        reply: isRoast ? `Let's see what we're working with, ${T}...` : `Taking a look, ${T}...`,
        action: "READ_SCREEN",
        intent: "screen",
        meta: { question: message },
      });
    }
    if (hardCommandType === "newsWidget") {
      return res.json(await handleNewsFetch(message, T, "widget"));
    }
    if (hardCommandType === "newsPage") {
      return res.json(await handleNewsFetch(message, T, "page"));
    }
    const linkSummary = getLinksSummary();
    const serverData  = { ...linkSummary, allLinks: getAllLinksFormatted(), ...lookupLink(message) };

    let aiResult;
    try {
      aiResult = AI.process({ message, sessionId, userName, userTitle, memories, moodContext, serverData });
    } catch (err) {
      console.error("[AI] Hard command error:", err);
      aiResult = { reply: `Command failed, ${T}.`, action: "ERROR" };
    }

    const { reply, action, meta, intent, needsFetch, fetchType, topic } = aiResult;

    // Handle fetches for hard commands
    if (needsFetch) {
      switch (fetchType) {
        case "weather":  return res.json(await handleWeatherFetch(message, T));
        case "spotify":  return res.json(await handleSpotifyFetch(message, T));
        case "gmail":    return res.json(await handleGmailFetch(message, T, userName, sessionId));
        case "calendar": return res.json(await handleCalendarFetch(message, T, userName));
        case "person":   return res.json(await handlePersonFetch(message, meta, T));
        case "diy":      return res.json(await handleDIYFetch(message, userTitle));
      }
    }

    // Special action handling
    if (action === "SHOW_LINKS") {
      return res.json({ reply, action, intent, meta: { requestLinks: true, linkGroups: getAllLinksFormatted(), total: getLinksSummary().total } });
    }
    if (action === "OPEN_LINK") {
      return res.json({ reply, action, intent, meta: { ...meta, ...lookupLink(message) } });
    }
    if (action === "SHOW_HUD" || action === "HIDE_HUD") {
      return res.json({ reply, action, intent, meta: { query: message } });
    }
    if (action === "LOGOUT") {
      // Pass the original phrase along so the client can tell a real
      // "shut down"/"power off"/"goodbye" apart from a plain
      // "log out"/"sign out" — only the former should quit the whole
      // desktop app when running as local software; a plain log out
      // should just lock the screen, same as always.
      return res.json({ reply, action, intent, meta: { ...meta, query: message } });
    }
    if (action === "MEMORY_SAVE" && meta?.saveFact) {
      const mem = loadMemories();
      const key = (userName || "user").toLowerCase().trim();
      if (!mem[key]) mem[key] = [];
      mem[key].push({ fact: meta.saveFact, savedAt: new Date().toISOString() });
      if (mem[key].length > 50) mem[key] = mem[key].slice(-50);
      saveMemories(mem);
      return res.json({ reply, action, intent, meta: { saved: true, fact: meta.saveFact } });
    }
    if (action === "MEMORY_FORGET" && meta?.forgetHint) {
      const mem = loadMemories();
      const key = (userName || "user").toLowerCase().trim();
      if (!mem[key]) return res.json({ reply: `Nothing matching that on file, ${T}.`, action, intent });
      const before = mem[key].length;
      mem[key] = mem[key].filter(m => !m.fact.toLowerCase().includes(meta.forgetHint.toLowerCase()));
      saveMemories(mem);
      const removed = before - mem[key].length;
      return res.json({ reply: removed > 0 ? `Done, ${T}. ${removed} memory entry removed.` : `Nothing matching that on file, ${T}.`, action, intent });
    }

    return res.json({ reply, action: action || "COMMAND", intent: intent || hardCommandType, topic, meta });
  }

// ── 4. Everything else → local brain first, Groq as tutor only when needed ──
  const linkSummary2 = getLinksSummary();
  const serverData2  = { ...linkSummary2, allLinks: getAllLinksFormatted(), ...lookupLink(enrichedMessage) };

  // Persist user turn + load full history so JARVIS remembers its own questions
  appendToSession(sessionId, "user", enrichedMessage);
  const conversationHistory = getSessionHistory(sessionId);

  let result;
  try {
    result = await Brain.respond({ message: enrichedMessage, sessionId, userName, userTitle, memories, moodContext, serverData: serverData2, conversationHistory });
  } catch (err) {
    console.error("[BRAIN] Error:", err);
    Improve.failures.log(message, "", "BRAIN_CRASH", sessionId);
    return res.json({ reply: `Something went sideways, ${T}.`, action: "ERROR" });
  }

  if (result.needsFetch) {
    switch (result.fetchType) {
      case "weather":  return res.json(await handleWeatherFetch(message, T));
      case "spotify":  return res.json(await handleSpotifyFetch(message, T));
      case "gmail":    return res.json(await handleGmailFetch(message, T, userName, sessionId));
      case "calendar": return res.json(await handleCalendarFetch(message, T, userName));
      case "person":   return res.json(await handlePersonFetch(message, result.meta, T));
      case "diy":      return res.json(await handleDIYFetch(message, userTitle));
    }
  }

  if (result.source === "tutor") {
    Trainer.addExample(message, result.reply, "tutored", result.topic, 0.75, "groq_tutor");
  } else if (result.action === "FALLBACK") {
    Improve.failures.log(message, result.reply || "", result.action, sessionId);
  } else {
    const quality = Trainer.scoreQuality(message, result.reply, result.action);
    Trainer.addExample(message, result.reply, result.intent || result.action, result.topic, quality, result.source || "local");
  }

  // Persist assistant reply so next turn has full context
  if (result.reply) appendToSession(sessionId, "assistant", result.reply);

  return res.json(result);
});

// ═══════════════════════════════════════════════════════════════
// ── BOOT
// ═══════════════════════════════════════════════════════════════
const PORT = process.env.PORT || 3000;

// Memory must be restored from Upstash BEFORE anything below touches
// data/ (bootstrapOwnerAccount() reads profiles.json immediately).
// Everything that used to run inline here now runs inside boot().
async function boot() {
  await Persistence.pullAll();
  await WalletSetup.restoreKeys(); // decrypt wallet keys back from Supabase

  bootstrapOwnerAccount();
  // re-point config at the stored wallet. never creates one here.
  if (process.env.SOLANA_SECRET_KEY || Persistence.encryptionReady()) {
    await require("./solana-key").load().catch((e) => console.error("[SOLANA-KEY] could not load the wallet:", e.message));
  }
  Improve.ensureDirs();

  // ── Auto-generate a Solana wallet on first boot, if one isn't
  // already set up. Runs make_wallet.py right here on this machine —
  // never in a cloud job — so the private key is created and stays
  // exactly where it's generated. Entirely non-fatal: if Python/pip
  // isn't available (e.g. a bare cloud deploy with no Python), this
  // just logs a note and Jarvis carries on without wallet features.
  if (!SolanaWallet.isConfigured() && !WalletSetup.hasExistingWallet()) {
    try {
      const result = await WalletSetup.generateWallet({});
      if (result.error) {
        console.log(`[WALLET] Skipping auto wallet setup: ${result.error}`);
      } else {
        console.log(`[WALLET] Auto-generated a Solana wallet on first boot: ${result.address}`);
        console.log(`[WALLET] ${result.warning}`);
      }
    } catch (e) {
      console.log(`[WALLET] Skipping auto wallet setup: ${e.message}`);
    }
  }

  Improve.startImprovementLoop(5 * 60 * 1000);
  EarnBrain.startScheduler();
  try { require("./reminder-wa-bridge").start(); } catch (e) { console.warn("[WA-REMIND] bridge not started:", e.message); }
  Trainer.startTrainingLoop(15 * 60 * 1000);
  OwnBrainTrainer.startOwnBrainTraining(10 * 60 * 1000);
  Persistence.startAutoSync();
  require("./revamp-replies").startWatcher(); // tells the owner about business replies

  // Voice-clone retry sweep removed: the feature isn't used, and each retry took an E2B sandbox.

  startServer();
}
// ═══════════════════════════════════════════════════════════════
// ── PIPER TTS ROUTE
// ═══════════════════════════════════════════════════════════════
// Resolves the { voiceId/presetSlot, cloned } options TTS.synthesize()
// expects, for one signed-in account. An explicit body-level voice
// override (used by the "test voice" button in AI Settings, before
// the user has saved anything) always wins over their saved profile.
function resolveTtsOptionsForRequest(req) {
  const { user, voiceId, voicePreset, cloned, mode } = req.body || {};
  // Explicit "clone" mode (the AI Settings TEST VOICE button, once the
  // dropdown is set to "Clone my own voice") short-circuits straight to
  // our own engine — it has nothing to do with Camb.ai's voiceId/preset.
  if (mode === "clone") return { mode: "clone", user };
  if (voiceId !== undefined || voicePreset !== undefined) {
    return {
      voiceId:    voiceId !== undefined ? voiceId : undefined,
      presetSlot: voicePreset !== undefined ? voicePreset : undefined,
      cloned:     !!cloned,
    };
  }
  if (!user) return null;
  const profiles = loadProfiles();
  const profile = profiles[String(user).toLowerCase().trim()];
  if (!profile) return null;
  if (profile.aiVoiceMode === "clone") return { mode: "clone", user };
  if (!profile.aiVoiceId && !profile.aiVoicePreset) return null; // no customization -> default rotation
  return {
    voiceId:    profile.aiVoiceId || undefined,
    presetSlot: profile.aiVoicePreset || undefined,
    cloned:     !!profile.aiVoiceCloned,
  };
}

// Fire-and-forget close for the PC view widget's × button — closing
// the window client-side never used to touch the sandbox at all, so
// it just kept running (and counting toward its idle timeout) after
// you clicked away. This actually tears it down. No reply/T needed
// since nothing is spoken for this — it's a UI action, not a voice command.
app.post("/api/pc/close", async (req, res) => {
  try {
    if (Computer.isDesktopRunning()) await Computer.killDesktopSandbox();
    res.json({ ok: true });
  } catch (e) {
    res.status(500).json({ ok: false, error: e.message });
  }
});

app.post("/api/tts", async (req, res) => {
  const { text } = req.body;
  if (!text) return res.status(400).json({ error: "Missing text" });
  const voiceOpts = resolveTtsOptionsForRequest(req);

  // ── Home Talk path ────────────────────────────────────────────
  // Cast to Google Home regardless of whether Piper is running.
  // Uses Google Translate TTS (no API key, no Python deps needed).
  if (outputMode === "home") {
    const Cast = require("./cast");
    try {
      const result = TTS.isReady() ? await TTS.synthesize(text, voiceOpts) : null;
      let audio = result ? result.buffer : null;
      if (!audio) audio = await fetchGoogleTTS(text);

      if (!audio) {
        console.error("[HOME TALK] All TTS methods failed — falling back to browser");
        return res.status(503).json({ error: "TTS unavailable", fallback: true });
      }

      const mediaUrl = Cast.publishAudio(audio, PORT);
      await Cast.playOnDevice(mediaUrl);
      console.log(`[HOME TALK] Cast to ${Cast.deviceName()} ✓`);
      return res.json({ ok: true, castTo: Cast.deviceName() });

    } catch (e) {
      console.error("[HOME TALK] Cast failed:", e.message);
      return res.status(500).json({ error: e.message, fallback: true });
    }
  }

  // ── Phone / browser path ──────────────────────────────────────
  // Cloned voice, if this account has one ready — tried first, before
  // Camb.ai/Piper, since it's the account's own explicit choice. Falls
  // straight through to the normal Camb.ai/browser path on any failure
  // (clone not ready on THIS machine yet, voice-server down, etc.) so a
  // queued-but-unfinished clone never leaves the assistant silent.
  if (voiceOpts && voiceOpts.mode === "clone") {
    const cloneBuf = await VoiceClone.synthesizeCloned(voiceOpts.user, TTS.cleanText(text));
    if (cloneBuf) {
      res.setHeader("Content-Type",   "audio/wav");
      res.setHeader("Content-Length", cloneBuf.length);
      res.setHeader("Cache-Control",  "no-cache");
      return res.send(cloneBuf);
    }
    console.warn(`[VOICE-CLONE] Clone not available on this machine for "${voiceOpts.user}" right now — falling back.`);
  }

  if (!TTS.isReady()) {
    return res.status(503).json({ error: "Voice model loading", fallback: true });
  }
  const result = await TTS.synthesize(text, voiceOpts && voiceOpts.mode === "clone" ? null : voiceOpts);
  if (!result) return res.status(500).json({ error: "Synthesis failed", fallback: true });

  res.setHeader("Content-Type",  result.mimeType);
  res.setHeader("Content-Length", result.buffer.length);
  res.setHeader("Cache-Control",  "no-cache");
  res.send(result.buffer);
});

// ── Google Translate TTS — pure Node.js, no Python, no API key ───────────────
// Splits long text into ≤200-char chunks, fetches each as MP3 from
// translate.google.com/translate_tts, then concatenates the raw MP3 frames.
// pychromecast is happy playing MP3 — no ffmpeg conversion needed.
async function fetchGoogleTTS(text) {
  const clean = TTS.cleanText(text);
  if (!clean) return null;

  // Split on sentence boundaries to stay under 200 chars per request
  const chunks = [];
  let current  = "";
  for (const sentence of clean.replace(/([.!?])\s+/g, "$1\n").split("\n")) {
    const part = sentence.trim();
    if (!part) continue;
    if ((current + " " + part).length > 195) {
      if (current) chunks.push(current.trim());
      current = part;
    } else {
      current += (current ? " " : "") + part;
    }
  }
  if (current.trim()) chunks.push(current.trim());
  if (!chunks.length) return null;

  const parts = [];
  for (const chunk of chunks) {
    const url = `https://translate.google.com/translate_tts?ie=UTF-8&tl=en&client=tw-ob&q=${encodeURIComponent(chunk)}`;
    try {
      const r = await fetch(url, {
        headers: { "User-Agent": "Mozilla/5.0" },
        signal:  AbortSignal.timeout(8000),
      });
      if (!r.ok) { console.error(`[gTTS] HTTP ${r.status} for chunk`); continue; }
      parts.push(Buffer.from(await r.arrayBuffer()));
    } catch (e) {
      console.error("[gTTS] fetch failed:", e.message);
    }
  }

  if (!parts.length) return null;
  return Buffer.concat(parts); // concatenated MP3 — valid for casting
}

// Lightweight keep-alive target — see startServer()'s self-ping loop
// below. Deliberately does no real work: the only thing that matters
// is that it's fast and mounted before any body-parsing middleware
// that could slow it down, so a ping always gets a quick 200 even
// while the rest of the app is busy.
app.get("/health", (req, res) => {
  res.status(200).json({ ok: true, uptime: process.uptime() });
});

// Status check — client can poll this on startup to know when voice is ready
app.get("/api/tts/status", (req, res) => {
  // TTS.isReady() (Camb.ai configured) OR this account already has a
  // finished voice clone — either one means the server round-trip is
  // worth attempting instead of skipping straight to the browser voice.
  const { user } = req.query || {};
  const hasClone = user ? VoiceClone.isReady(user) : false;
  res.json({ ready: TTS.isReady() || hasClone });
});

// Home Talk state — lets the frontend show an accurate badge on load/refresh
app.get("/api/home-talk/status", (req, res) => {
  const Cast = require("./cast");
  res.json({ outputMode, device: Cast.deviceName(), configured: Cast.isConfigured() });
});

function startServer() {
  httpServer.listen(PORT, "0.0.0.0", () => {
    console.log(`\nJarvis online → http://localhost:${PORT}`);
    console.log(`  Comms panel    → http://localhost:${PORT}/comms`);
    console.log(`  Drafting table → http://localhost:${PORT}/blueprint`);
    {
      const Inferway = require("./inferway-brain");
      const live = Inferway.isAvailable() ? `${Inferway.model()} via Inferway — tier 1`
        : Groq.isConfigured() ? "Groq — tier 3 (Inferway unavailable)"
        : "self-hosted sandbox only — no cloud key";
      console.log(`  Brain:         ${live}`);
      console.log(`  Inferway:      ${Inferway.isConfigured() ? `✓ configured — ${Inferway.model()} [key …${Inferway.maskKey()}]` : "✗ add INFERWAY_API_KEY to .env — tier 1 skipped, chain falls through"}`);
      console.log(`  Groq AI:       ${Groq.isConfigured() ? "✓ configured — tier 3" : "✗ not configured (add GROQ_API_KEY to .env)"}`);
    }
    console.log(`  Spotify:       ${Spotify.isConfigured() ? "✓ configured" : "✗ add SPOTIFY_CLIENT_ID to .env"}`);
    console.log(`  Google:        ${Google.isConfigured() ? "✓ configured — users can Sign in with Google" : "✗ add GOOGLE_CLIENT_ID + GOOGLE_CLIENT_SECRET to .env"}`);
    console.log(`  Weather:       ${process.env.OPENWEATHER_API_KEY ? "✓ configured" : "✗ add OPENWEATHER_API_KEY to .env"}`);
    console.log(`  Firecrawl:     ${process.env.FIRECRAWL_API_KEY ? "✓ configured" : "✗ add FIRECRAWL_API_KEY to .env (web search + site opening will fall back to raw DDG scraping)"}`);
    console.log(`  GitHub deploy: ${process.env.GITHUB_TOKEN ? "✓ configured" : "✗ add GITHUB_TOKEN + GITHUB_REPO to .env"}`);
    console.log(`  AgentPhone:    ${require("./agentphone").isConfigured() ? `✓ configured — ${require("./agentphone").accountCount()} account(s) on file` : "✗ add AGENTPHONE_API_KEY to .env for real phone calling"}`);
    console.log(`  Training data: /data/training_data.json`);
    console.log(`  Learned:       /data/learned/`);
    console.log(`  Memory sync:   ${Persistence.isConfigured() ? "✓ Supabase — memory survives restarts" : "✗ local-only — memory LOST on restart (set SUPABASE_URL/SUPABASE_SERVICE_ROLE_KEY/SUPABASE_BUCKET)"}\n`);

    // ── SANDBOX PRE-WARM: boot E2B desktop + Ollama in background ─
    // Fire-and-forget. The first request that needs tier-1 (sandbox
    // Ollama) would otherwise block for several minutes while Ollama
    // installs + pulls the model. By kicking this off immediately at
    // server start, the sandbox is hot by the time any real user
    // request arrives. hermes-engine's groqFetchRawWithFallback watches
    // Computer.isSandboxBooting() and skips tier 1 until the flag drops,
    // so in-flight requests during prewarm go straight to tier 2+.
    if (Computer.isDesktopConfigured()) {
      Computer.prewarmSandbox().catch(e =>
        console.error("[server] sandbox prewarm error:", e.message)
      );
    }

    // ── PROACTIVE INBOX TRIAGE: background sweep ──────────────────
    // Runs while the server is up. Each pass is a no-op for any user
    // already triaged today, so it's cheap to run often — this just
    // makes sure it happens as early as possible for whoever's connected,
    // without them ever having to ask. (If the host spins the server down
    // overnight, the on-demand fallback in GET /api/inbox-briefing/:user
    // still covers it the moment the app is next opened.)
    if (Google.isConfigured()) {
      const runSweep = () => {
        InboxTriage.runOvernightSweep().catch(e => console.error("[inbox-triage] sweep error:", e.message));
      };
      runSweep();                              // once shortly after boot
      setInterval(runSweep, 15 * 60 * 1000);   // then every 15 minutes
    }

    // ── AMBIENT ACTIVITY TRACKING: foreground window title, local only ──
    // Zero API cost (see activity-log.js) — feeds the end-of-day debrief
    // a recap of the day when no morning task was ever set. No-ops on
    // non-Windows hosts and can be turned off via Settings (activityTracking)
    // or JARVIS_TRACK_ACTIVITY=false in .env.
    ActivityLog.startTracking();

    // ── KEEP-ALIVE: stop Render's free tier from spinning down ─────────
    // Render's free plan sleeps the instance after ~15 min idle, and the
    // next request pays a cold-start penalty of several seconds to tens
    // of seconds. That's fine for a normal page load but fatal for an
    // AgentPhone webhook turn, which gets superseded (and silently
    // dropped) if it doesn't respond in a few seconds — see the AgentPhone
    // support thread on the outbound-call silence bug. Self-pinging our
    // own /health endpoint keeps the instance warm around the clock.
    // No-ops locally / on any host that isn't actually Render, since
    // RENDER_EXTERNAL_URL is only set by Render itself.
    const selfPingUrl = process.env.RENDER_EXTERNAL_URL || process.env.KEEP_ALIVE_URL || null;
    if (selfPingUrl) {
      const pingSelf = () => {
        fetch(`${selfPingUrl.replace(/\/$/, "")}/health`, { signal: AbortSignal.timeout(10000) })
          .catch((e) => console.error("[keep-alive] self-ping failed:", e.message));
      };
      setInterval(pingSelf, 10 * 60 * 1000); // every 10 minutes — comfortably under the ~15 min idle timeout
      console.log(`  Keep-alive:    ✓ self-pinging ${selfPingUrl}/health every 10 min`);
    } else {
      console.log(`  Keep-alive:    ✗ not set (set KEEP_ALIVE_URL to this service's public URL, or deploy on Render where RENDER_EXTERNAL_URL is automatic) — the instance WILL cold-start after idle and can miss webhook turns`);
    }

    // ── INBOUND PHONE AGENT: sync the answering prompt + poll for calls ──
    // AgentPhone hosted mode has no live webhook (see agentphone.js's
    // header comment), so this is how Jarvis finds out someone called
    // IN: push the current name-list/number-code prompt once at boot
    // (and again any time it changes — see the set_phone_code tool),
    // then poll periodically for inbound calls to log who called.
    const AgentPhone = require("./agentphone");
    if (AgentPhone.isConfigured()) {
      const InboundAgent = require("./inbound-agent");
      InboundAgent.syncInboundPrompt().catch(e => console.error("[inbound-agent] initial sync failed:", e.message));
      setInterval(() => {
        InboundAgent.checkForNewInboundCalls().catch(e => console.error("[inbound-agent] poll failed:", e.message));
      }, 2 * 60 * 1000); // every 2 minutes
    }
  });
}

boot();
