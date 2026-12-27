"use strict";
// ─────────────────────────────────────────────────────────────────
// Skydive allow prompts over WhatsApp.
//
// The app posts a prompt here (token gated), which is sent to the owner
// on WhatsApp. A reply of "allow <id>" / "deny <id>" — or bare
// allow/deny while exactly one prompt is open — is stored, and the app
// polls that prompt until it has an answer or is closed.
//
// Mount from server.js with: require("./skydive-ask-routes").mount(app);
// The WhatsApp poller calls handleReply(text) before anything else.
// ─────────────────────────────────────────────────────────────────

const Send = require("./whatsapp-send");

const OPEN_MS = 120_000;     // a prompt older than this is forgotten
const pending = new Map();   // id -> { at, answer, closed }

token = () => process.env.SKYDIVE_ASK_TOKEN || "";

function gate(req, res) {
  if (!token()) { res.status(503).json({ ok: false, error: "SKYDIVE_ASK_TOKEN is not set" }); return false; }
  if ((req.get("x-jarvis-token") || "") !== token()) { res.status(401).json({ ok: false, error: "bad token" }); return false; }
  return true;
}

function sweep() {
  const now = Date.now();
  for (const [id, row] of pending) if (now - row.at > OPEN_MS) pending.delete(id);
}

function mount(app) {
  // The app creates a prompt; it is sent to the owner on WhatsApp.
  app.post("/api/skydive/ask", async (req, res) => {
    if (!gate(req, res)) return;
    const id = String(req.body && req.body.id || "").trim();
    const text = String(req.body && req.body.text || "").trim();
    if (!id || !text) return res.status(400).json({ ok: false, error: "id and text are required" });
    sweep();
    pending.set(id, { at: Date.now(), answer: null, closed: false });
    try {
      const key = process.env.WHATSAPP_OWNER_API_KEY;
      if (key) await Send.sendText(key, text);
    } catch (e) {
      console.warn("[SKYDIVE-ASK] send failed:", e.message);
    }
    res.json({ ok: true, id });
  });

  // The app reads its answer here.
  app.get("/api/skydive/ask/:id", (req, res) => {
    if (!gate(req, res)) return;
    sweep();
    const row = pending.get(req.params.id);
    if (!row) return res.json({ ok: true, missing: true, closed: true, answer: null });
    res.json({ ok: true, answer: row.answer, closed: row.closed });
  });

  // Answered in the terminal or on the notch: nothing to read here any more.
  app.post("/api/skydive/ask/:id/close", (req, res) => {
    if (!gate(req, res)) return;
    const row = pending.get(req.params.id);
    if (row) row.closed = true;
    res.json({ ok: true });
  });

  console.log("[SKYDIVE-ASK] mounted");
}

// Called from the WhatsApp poller before any other handling.
// Returns a short reply when the message was an answer, else null.
function handleReply(text) {
  const raw = String(text || "").trim();
  if (!raw) return null;
  const named = raw.match(/^(allow|deny)\s+([0-9a-f]{4,16})[.!]?$/i);
  const bare = raw.match(/^(allow|deny)[.!]?$/i);
  if (!named && !bare) return null;
  sweep();
  const ok = (named ? named[1] : bare[1]).toLowerCase() === "allow";
  if (named) {
    const row = pending.get(named[2].toLowerCase());
    if (!row) return `No prompt with id ${named[2]} is open.`;
    if (row.answer !== null) return `Prompt ${named[2]} was already answered ${row.answer ? "allow" : "deny"}.`;
    row.answer = ok; row.closed = true;
    return `Got it: ${ok ? "allow" : "deny"} ${named[2]}.`;
  }
  const open = [...pending.entries()].filter(([, r]) => r.answer === null && !r.closed);
  if (open.length === 1) {
    const [id, row] = open[0];
    row.answer = ok; row.closed = true;
    return `Got it: ${ok ? "allow" : "deny"} ${id}.`;
  }
  if (!open.length) return "Nothing is waiting for an allow.";
  return `More than one is open (${open.map(([id]) => id).join(", ")}); say "allow <id>" or "deny <id>".`;
}

module.exports = { mount, handleReply, pending };
