"use strict";
/**
 * routes/oauth.js — the Google sign-in, started from WhatsApp.
 *
 * Two steps, because a datacenter browser is the failiest place to hold a
 * Google login:
 *   GET /api/oauth/google/start      → build the URL, text it, reply "sent"
 *   GET /api/google/callback?code=… → verify the state, exchange, done page
 *
 * google.js sets state to the bare userKey, so any caller hitting the callback
 * can bind a code to a name. The state is replaced here with a random single-use
 * nonce, and the userKey travels alongside it — never in the URL where a caller
 * could edit it.
 */

const express = require("express");
const { mint, spend, size } = require("./oauth-nonce");

const router = express.Router();

let sender = null;
const setSender = (fn) => { sender = fn; };

const page = (title, body, tone = "ok") => `<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>${title}</title>
<style>
 body{font:16px/1.5 system-ui,sans-serif;margin:0;display:grid;place-items:center;min-height:100vh;background:#111;color:#eee}
 .card{max-width:32rem;padding:2rem;border-radius:14px;background:#1b1b1b;border:1px solid #333}
 h1{font-size:1.3rem;margin:0 0 .6rem;color:${tone === "ok" ? "#7ee787" : "#ff7b72"}}
 p{margin:.4rem 0;color:#bbb}
</style>
<div class="card"><h1>${title}</h1><p>${body}</p></div>`;

router.get("/oauth/google/start", async (req, res) => {
  const google = require("../google");
  if (!google.isConfigured()) {
    return res.status(400).json({ ok: false, error: "GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET are not set" });
  }
  const host = req.query.host || `${req.protocol}://${req.get("host")}`.replace(/^http:/, "https:");
  const userKey = String(req.query.user || "owner").slice(0, 40);

  const url = google.getAuthUrl(userKey, host);
  if (!url) return res.status(400).json({ ok: false, error: "could not build an auth url" });

  const nonce = mint(userKey, host);
  const signed = url.replace(/state=[^&]*/, `state=${nonce}`);

  let sent = false;
  if (sender) {
    try {
      await sender(`Tap to sign your Gmail in, sir:\n${signed}\n\nRead-only. This is how I watch for security mail — say "cancel" if it wasn't you.`);
      sent = true;
    } catch { /* reported below */ }
  }
  res.json({ ok: sent, sent, url: signed, nonce });
});

router.get("/google/callback", async (req, res) => {
  const { code, state, error } = req.query;
  if (error) return res.status(400).send(page("Sign-in cancelled", String(error), "bad"));
  if (!code) return res.status(400).send(page("No code came back", "Google returned nothing to exchange.", "bad"));

  const rec = spend(String(state || ""));
  if (!rec) {
    return res.status(400).send(page("That link is stale", "The sign-in link was already used or timed out. Ask me for a fresh one.", "bad"));
  }

  const google = require("../google");
  const out = await google.exchangeCode(String(code), rec.userKey, rec.host);
  if (out.error) return res.status(400).send(page("Google refused it", String(out.error), "bad"));

  if (sender) {
    try { await sender("✅ Gmail connected. I'll text you when a security mail lands, and nothing before that."); } catch { /* non-fatal */ }
  }
  res.send(page("Gmail connected", "You can close this tab. Nothing else happens until a security mail arrives."));
});

module.exports = router;
module.exports.setSender = setSender;
module.exports.mint = mint;
module.exports.spend = spend;
module.exports.size = size;
module.exports.page = page;
