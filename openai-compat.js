// OpenAI-compatible front door so the Jarvis Android app can use this server as its AI.
// Forwards the latest user message to the normal /api/chat brain.
const crypto = require("crypto");

module.exports = function openaiCompat(app, port) {
  const allowed = (req, res) => {
    const key = process.env.JARVIS_APP_KEY;
    if (!key || req.get("authorization") === `Bearer ${key}`) return true;
    res.status(401).json({ error: { message: "Bad API key" } });
    return false;
  };
  const textOf = (c) =>
    Array.isArray(c) ? c.filter((p) => p.type === "text").map((p) => p.text).join("\n") : String(c || "");

  app.get("/v1/models", (req, res) => {
    if (!allowed(req, res)) return;
    res.json({ object: "list", data: [{ id: "jarvis", object: "model", owned_by: "jarvis" }] });
  });

  app.post("/v1/chat/completions", async (req, res) => {
    if (!allowed(req, res)) return;
    try {
      const { messages = [], stream } = req.body || {};
      const last = [...messages].reverse().find((m) => m.role === "user");
      const message = textOf(last && last.content).trim();
      if (!message) return res.status(400).json({ error: { message: "No user message" } });

      const r = await fetch(`http://127.0.0.1:${port}/api/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message,
          sessionId: "jarvis-app",
          userName: process.env.JARVIS_APP_USER || undefined,
          userTitle: "Sir",
          source: "android",
        }),
      });
      const data = await r.json();
      if (!r.ok) return res.status(r.status).json({ error: { message: data.error || "Jarvis error" } });

      const content = data.reply || data.response || data.message || "";
      const base = { id: "chatcmpl-" + crypto.randomUUID(), created: Math.floor(Date.now() / 1000), model: "jarvis" };
      if (stream) {
        res.set({ "Content-Type": "text/event-stream", "Cache-Control": "no-cache" });
        const chunk = (delta, finish_reason) =>
          res.write(`data: ${JSON.stringify({ ...base, object: "chat.completion.chunk", choices: [{ index: 0, delta, finish_reason }] })}\n\n`);
        chunk({ role: "assistant", content }, null);
        chunk({}, "stop");
        return res.end("data: [DONE]\n\n");
      }
      res.json({ ...base, object: "chat.completion", choices: [{ index: 0, message: { role: "assistant", content }, finish_reason: "stop" }] });
    } catch (e) {
      res.status(500).json({ error: { message: e.message } });
    }
  });
};
