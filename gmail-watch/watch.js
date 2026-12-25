'use strict';
/**
 * gmail-watch/watch.js — the poller.
 *
 * Reads unread inbox over the existing gmail.readonly path, drops anything
 * already seen by message id, and asks the gate to open a record for anything
 * security-shaped. The seen map is the dedupe: Gmail returns the same unread
 * message on every poll until you open it, so without it one sign-in email
 * would be texted every two minutes forever.
 *
 * A per-day ceiling stops a mail flood becoming a WhatsApp flood. Messages
 * over the ceiling are still marked seen, so they don't arrive late in a burst
 * when the day rolls over.
 */

const fs = require('fs');
const path = require('path');
const scope = require('./scope');
const extract = require('./extract');

const POLL_MS = Number(process.env.GMAIL_WATCH_MS || 120_000);
const MAX_PER_DAY = Number(process.env.GMAIL_WATCH_MAX || 12);
const SEEN_KEEP = 400;

const STATE = path.join(__dirname, '..', 'data', 'gmail-watch.json');

function read() {
  try { return JSON.parse(fs.readFileSync(STATE, 'utf8')); }
  catch { return { seen: {}, day: '', sent: 0, lastAt: '' }; }
}
function write(s) {
  fs.mkdirSync(path.dirname(STATE), { recursive: true });
  try { fs.writeFileSync(STATE, JSON.stringify(s, null, 2)); } catch { /* non-fatal */ }
}

const today = () => new Date().toISOString().slice(0, 10);

function roll(s) {
  const d = today();
  if (s.day !== d) { s.day = d; s.sent = 0; }
  return s;
}

function seenAlready(s, id) { return Object.prototype.hasOwnProperty.call(s.seen, id); }

function remember(s, id) {
  s.seen[id] = new Date().toISOString();
  const ids = Object.keys(s.seen);
  if (ids.length > SEEN_KEEP) {
    for (const old of ids.slice(0, ids.length - SEEN_KEEP)) delete s.seen[old];
  }
}

/**
 * scan({ gmail, gate, userKey })
 * → { ok, needsAuth?, told: [rec], skipped: n, atCeiling? }
 * Everything is injected so the tests never touch a network.
 */
async function scan({ gmail, gate, userKey } = {}) {
  const s = roll(read());
  const list = await gmail.getInbox(userKey, 15);
  if (!list || list.needsAuth) { write(s); return { ok: false, needsAuth: true }; }
  if (list.error) { write(s); return { ok: false, error: list.error }; }

  const told = [];
  let skipped = 0;

  for (const msg of list.messages || []) {
    if (seenAlready(s, msg.id)) { skipped++; continue; }

    const verdict = scope.classify(msg);
    if (verdict.kind === 'routine') { remember(s, msg.id); skipped++; continue; }

    let body = '';
    try {
      const full = await gmail.getMessageBody(userKey, msg.id);
      body = full && !full.error ? full.body : '';
    } catch { body = ''; }

    const found = extract.extractCode(msg.subject, body, msg.snippet);
    // A "code" with no code in it is not worth a message; a security alert is.
    if (!found && verdict.kind === 'code') { remember(s, msg.id); skipped++; continue; }

    if (s.sent >= MAX_PER_DAY) { write(s); return { ok: true, told, skipped, atCeiling: true }; }

    const rec = gate.requestSecurity({
      code: found ? found.code : '',
      sender: msg.fromEmail || msg.from || '',
      subject: msg.subject || '',
      at: new Date().toISOString(),
      messageId: msg.id,
    });
    remember(s, msg.id);
    if (rec && rec.ok) { s.sent++; told.push(rec.request); }
    else skipped++;
  }

  s.lastAt = new Date().toISOString();
  write(s);
  return { ok: true, told, skipped };
}

function markSeen(ids = []) {
  const s = roll(read());
  for (const id of ids) remember(s, id);
  write(s);
  return Object.keys(s.seen).length;
}

function state() { const s = roll(read()); return { day: s.day, sent: s.sent, max: MAX_PER_DAY, seen: Object.keys(s.seen).length }; }

module.exports = { scan, markSeen, state, POLL_MS, MAX_PER_DAY, STATE };
