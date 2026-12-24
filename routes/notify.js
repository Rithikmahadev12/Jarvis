/**
 * /api/notify — WhatsApp from the server, so no token rides inside the exe.
 *
 * Mount (one line, in server.js, after body parsing):
 *     app.use(require('./routes/notify')(process.env));
 *
 * Env: CALLMEBOT_KEY + JARVIS_WHATSAPP_TO (default), or TWILIO_SID/TOKEN/FROM.
 * Deliberately boring: four events, a dedupe window, and it never throws back
 * into the caller — a dead pager must not take the task loop down with it.
 */
const express = require('express');
const Mutes   = require('../mutes');

const EVENTS = ['blocked', 'cause_confirmed', 'done', 'capped'];
// Stable notice ids so "don't text me about this" reaches this route too.
const EVENT_NOTICE = { blocked: 'proactive', cause_confirmed: 'deploys', done: 'proactive', capped: 'proactive' };
const DEDUPE_MS = 90_000;
const seen = new Map();

function tooSoon(event) {
  const last = seen.get(event) || 0;
  if (Date.now() - last < DEDUPE_MS) return true;
  seen.set(event, Date.now());
  return false;
}

async function callmebot(env, to, text) {
  const key = env.CALLMEBOT_KEY;
  if (!key || !to) throw new Error('CALLMEBOT_KEY or JARVIS_WHATSAPP_TO missing');
  const url = `https://api.callmebot.com/whatsapp.php?phone=${encodeURIComponent(to)}&apikey=${encodeURIComponent(key)}&text=${encodeURIComponent(text)}`;
  const res = await fetch(url);
  if (!res.ok) throw new Error(`callmebot ${res.status}`);
}

async function twilio(env, to, text) {
  const { TWILIO_SID: sid, TWILIO_TOKEN: token, TWILIO_FROM: from } = env;
  if (!sid || !token || !from || !to) throw new Error('twilio credentials incomplete');
  const body = new URLSearchParams({ To: `whatsapp:${to}`, From: `whatsapp:${from}`, Body: text });
  const res = await fetch(`https://api.twilio.com/2010-04-01/Accounts/${sid}/Messages.json`, {
    method: 'POST',
    headers: {
      Authorization: 'Basic ' + Buffer.from(`${sid}:${token}`).toString('base64'),
      'Content-Type': 'application/x-www-form-urlencoded',
    },
    body,
  });
  if (!res.ok) throw new Error(`twilio ${res.status}`);
}

module.exports = (env = process.env) => {
  const router = express.Router();

  router.post('/api/notify', express.json({ limit: '32kb' }), async (req, res) => {
    const { event, text, meta } = req.body || {};
    if (!EVENTS.includes(event)) {
      return res.status(400).json({ ok: false, error: `unknown event ${event}` });
    }
    if (!text || typeof text !== 'string') {
      return res.status(400).json({ ok: false, error: 'text required' });
    }
    const noticeId = req.body.notice || EVENT_NOTICE[event];
    if (noticeId && Mutes.isMuted(noticeId)) {
      return res.json({ ok: true, muted: true, notice: noticeId });
    }
    if (tooSoon(event)) {
      return res.json({ ok: true, deduped: true });
    }

    const line = meta && meta.profile ? `${text}\n(${meta.profile})` : text;
    const to = req.body.to || env.JARVIS_WHATSAPP_TO || '';
    const channel = env.NOTIFY_CHANNEL || 'callmebot';

    try {
      if (channel === 'twilio') await twilio(env, to, line);
      else await callmebot(env, to, line);
      res.json({ ok: true });
    } catch (err) {
      res.status(502).json({ ok: false, error: String(err.message || err) });
    }
  });

  router.get('/api/notify/health', (_req, res) => {
    res.json({
      ok: true,
      channel: env.NOTIFY_CHANNEL || 'callmebot',
      hasKey: Boolean(env.CALLMEBOT_KEY || env.TWILIO_TOKEN),
      hasTo: Boolean(env.JARVIS_WHATSAPP_TO),
    });
  });

  return router;
};
