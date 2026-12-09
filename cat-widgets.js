"use strict";
// Server half of the cat's on-demand overlay widgets and the game coach.
//
//   POST /api/cat/widget  { text }                                   -> { ok, spec }
//        Designs a widget for a request the cat's local parser could not read. The reply is DATA ONLY: one of
//        five kinds (counter, timer, stopwatch, checklist, note). The cat re-validates it before drawing, so a
//        model can pick a layout but can never make a window run anything.
//
//   POST /api/cat/coach   { image, game?, question?, recent?[], trigger?, activity? }  -> { ok, tip }
//        One frame of the player's screen in, at most one short callout out ("PASS" means say nothing).
//        The cat only sends a frame when something is worth asking about (a question, a scene change that
//        settled, a taught cue, or a check-in while the action is live). trigger and activity say which.
//        Nothing is stored. The frame is held in memory for the length of the request.
//
//   POST /api/cat/coach/session  {}  -> { ok, ready, url?, model?, error? }
//        FAST coach. Boots (first time: installs and pulls) the sandbox Ollama and exposes it, then hands the
//        cat a direct URL so it can stream small frames at about 2 fps without relaying through this server.
//        Never blocks: a cold sandbox answers { ready:false } immediately and the cat polls until ready.
//   POST /api/cat/coach/keepalive {} -> { ok, alive }
//        The cat pings this every minute while coaching so the sandbox is not reaped as idle mid-match.

const GroqJSON = require("./groq-json");

const WIDGET_SYSTEM = `You design tiny on-screen overlay widgets for a gamer's desktop companion.
Reply with ONLY one JSON object, no prose, in exactly one of these shapes:
{"kind":"counter","title":"Chests opened","goal":null,"step":1}
{"kind":"timer","title":"Storm timer","seconds":150}
{"kind":"stopwatch","title":"Match time"}
{"kind":"checklist","title":"Landing plan","items":["Land","Loot","Rotate"]}
{"kind":"note","title":"Reminder","text":"Rotate before storm 3"}
Rules: pick the single closest kind. Titles are 1 to 4 words, no emoji. A "scoreboard", "tracker" or "tally" is a counter.
Something that must be counted by hand is a counter. A countdown is a timer. Never invent other kinds or extra keys.
If the request cannot be shown as one of these, reply {"kind":"note","title":"Note","text":"<one short helpful line>"}.`;

function coachPrompt({ game, question, recent, trigger, activity }) {
  const g = (game || "").trim().slice(0, 40) || "the game on screen";
  const seen = (Array.isArray(recent) ? recent : []).slice(-4).map(s => `- ${String(s).slice(0, 160)}`).join("\n");
  const base = `You are a sharp, calm esports coach watching a live frame of the player's screen. The game is ${g}.
Small overlay windows (a COACH panel, counters, timers) may sit on top of the game. Ignore them.
Why you were shown this frame: ${String(trigger || "routine check").slice(0, 120)}. How much the screen was moving lately: ${String(activity || "unknown").slice(0, 20)}.
A sharp scene change that settled often means a death screen, a new area, a match start or a loading screen: if it is a menu or a spectate view, reply PASS.`;
  if (question) {
    return `${base}
The player asks: "${String(question).slice(0, 300)}"
Answer in at most two short sentences, grounded in what is visible. If the frame does not show enough, say what you would need to see.`;
  }
  return `${base}
Give ONE short callout (max 20 words) that would change what the player does in the next ten seconds: storm or zone position,
low health or shield, low materials, a better position, an item or weapon to swap, a threat they have not reacted to.
Do not describe the screen. Do not repeat these earlier callouts:
${seen || "(none yet)"}
If the frame is a menu, loading screen, lobby, spectating, or nothing useful can be said, reply exactly: PASS`;
}

function mount(app) {
  app.post("/api/cat/widget", async (req, res) => {
    try {
      const text = String(req.body?.text || "").trim().slice(0, 400);
      if (!text) return res.status(400).json({ error: "text required" });
      const out = await GroqJSON.askGroqForJSON({
        systemPrompt: WIDGET_SYSTEM,
        userContent: text,
        fallback: {},
        temperature: 0,
      });
      if (!out || !out.kind) return res.status(502).json({ error: "no widget designed" });
      const { _groqConfigured, _parseFailed, _raw, ...spec } = out;
      return res.json({ ok: true, spec });
    } catch (e) {
      return res.status(500).json({ error: e.message });
    }
  });

  app.post("/api/cat/coach", async (req, res) => {
    try {
      const image = String(req.body?.image || "").replace(/^data:image\/\w+;base64,/, "");
      if (!image) return res.status(400).json({ error: "image required" });
      if (image.length > 12 * 1024 * 1024) return res.status(413).json({ error: "frame too large" });
      const SV = require("./screen-vision");
      const tip = await SV.askVision(image, coachPrompt(req.body || {}));
      return res.json({ ok: true, tip: String(tip || "").trim().slice(0, 600) });
    } catch (e) {
      return res.status(500).json({ error: e.message });
    }
  });

  // ---- fast coach: sandbox Ollama, streamed to directly ----------------------------------------------------
  let coachBoot = null, coachInfo = null, coachErr = null;
  const Computer = () => require("./computer");

  app.post("/api/cat/coach/session", async (req, res) => {
    try {
      const C = Computer();
      if (!C.isDesktopConfigured()) {
        return res.status(503).json({ ok: false, error: "Jarvis's sandbox PC isn't set up (E2B_API_KEY missing)." });
      }
      if (!C.isDesktopRunning()) coachInfo = null;               // sandbox was reaped since last time
      if (coachInfo) return res.json({ ok: true, ready: true, ...coachInfo });
      if (coachErr) {
        const error = coachErr; coachErr = null;
        return res.status(502).json({ ok: false, error });
      }
      if (!coachBoot) {
        coachBoot = C.ensureCoachEndpoint()
          .then(info => { coachInfo = info; })
          .catch(e => { coachErr = e.message || String(e); })
          .finally(() => { coachBoot = null; });
      }
      return res.json({ ok: true, ready: false });
    } catch (e) {
      return res.status(500).json({ ok: false, error: e.message });
    }
  });

  app.post("/api/cat/coach/keepalive", async (_req, res) => {
    try {
      const alive = await Computer().touchDesktop();
      if (!alive) coachInfo = null;
      return res.json({ ok: true, alive });
    } catch (e) {
      return res.status(500).json({ ok: false, alive: false, error: e.message });
    }
  });
}

module.exports = { mount, coachPrompt, WIDGET_SYSTEM };
