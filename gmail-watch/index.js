'use strict';
/**
 * gmail-watch/index.js — the one surface the rest of Jarvis touches.
 *
 *   gmailWatch.setSender(fn)         once at boot
 *   gmailWatch.start()               begin polling
 *   gmailWatch.handleReply(text)     "lock ab12" / "change ab12" / "ignore ab12"
 *   gmailWatch.lock(id) / .beginPassword(id) / .submitPassword(pw)
 *
 * Two gates are involved and both are separate vocabularies from call/email/
 * skip and from yes/no, so nothing cross-fires.
 */

const gate = require('../approval-gate');
const notify = require('./notify');
const watch = require('./watch');
const password = require('./password');
const lockout = require('./lockout');
const rae = require('./rae');

let sender = null;
let timer = null;
let userKey = 'owner';
let gmail = null;
let driverFactory = () => { try { return require('../keysupply/driver'); } catch { return null; } };
let pending = null; // { id } while we are waiting for a new password

const say = async (text) => { if (sender) { try { await sender(text); } catch { /* message loss is not fatal */ } } };

function setSender(fn) { sender = fn; }
function setGmail(g) { gmail = g || require('../google'); }
function setDriver(fn) { driverFactory = fn; }

/** Answer a lock/change/ignore. Returns the reply text, or null when not ours. */
async function handleReply(text) {
  if (pending && pending.id) {
    // A bare password line only counts while we are asking for one.
    const asSecurity = gate.parseSecurity(text);
    if (!asSecurity) {
      const rec = gate.getSecurity(pending.id);
      if (rec && rec.status === 'changing') {
        const verdict = password.check(text);
        if (!verdict.ok) return password.refusal(verdict.why);
        return submitPassword(text);
      }
    }
  }

  const cmd = gate.parseSecurity(text);
  if (!cmd) return null;

  const ids = cmd.all ? gate.pendingSecurity().map((r) => r.id) : cmd.ids;
  if (!ids.length) return null;

  const done = [];
  for (const id of ids) {
    if (cmd.choice === 'ignore') {
      const d = gate.decideSecurity({ id, choice: 'ignore' });
      if (d.ok) done.push(d.record);
      continue;
    }
    if (cmd.choice === 'lock') {
      const d = gate.decideSecurity({ id, choice: 'lock' });
      if (!d.ok) continue;
      const r = await lock(id);
      if (r.ok) done.push({ ...d.record, result: r });
      continue;
    }
    if (cmd.choice === 'change') {
      const d = gate.decideSecurity({ id, choice: 'change' });
      if (d.ok) { pending = { id }; return `New password for the account, sir — send it and I'll set it. 12 characters or more, and not something you've used before. Say "cancel" to leave it.`; }
    }
  }

  if (!done.length) return `Nothing pending under that code — it may already be answered. (${rakeIds(cmd)})`;

  const lines = [];
  for (const rec of done) {
    if (cmd.choice === 'ignore') lines.push(`👍 Noted — ${rec.subject || 'that one'} ignored.`);
    if (cmd.choice === 'lock' && rec.result) {
      lines.push(rec.result.ok
        ? `🔒 Signed ${rec.result.revoked} session${rec.result.revoked === 1 ? '' : 's'} out. Change the password too if you're unsure — "change ${rec.id}".`
        : `🔒 Couldn't sign them out: ${rec.result.why}.`);
    }
  }
  return lines.join('\n');
}

const rakeIds = (cmd) => (cmd.ids.length ? cmd.ids.join(', ') : 'none');

/** Sign sessions out for a record. */
async function lock(id) {
  const rec = gate.getSecurity(id);
  if (!rec) return { ok: false, why: 'no such record', revoked: 0 };
  const driver = driverFactory();
  const r = await lockout.revoke({ driver });
  gate.markSecurity(id, { action: 'lock', result: r.ok ? `${r.revoked} revoked` : r.why, at: new Date().toISOString() });
  if (!r.ok) await say(`🔒 Lockout for ${id} failed: ${r.why}. If the session has expired, sign in once at myaccount.google.com and tell me again.`);
  return r;
}

function beginPassword(id) { pending = { id }; return true; }

async function submitPassword(pw) {
  const id = pending && pending.id;
  if (!id) return null;
  const rec = gate.getSecurity(id);
  if (!rec) { pending = null; return 'That record is gone — nothing changed.'; }

  const driver = driverFactory();
  const r = await password.change({ driver, next: pw });
  gate.markSecurity(id, { action: 'change', result: r.ok ? 'changed' : r.why, at: new Date().toISOString() });
  pending = null;

  if (r.ok) {
    gate.decideSecurity({ id, choice: 'changed' });
    return `🔑 Password changed. Two things that follow: every session is out already, and the Gmail token died with it — say "connect gmail" and I'll send a fresh sign-in link.`;
  }
  return `Password change failed at the page: ${r.why}. The sessions may still be out — say "lock ${id}" to be sure.`;
}

async function tick() {
  if (!gmail) setGmail();
  if (!gmail || !gmail.isConfigured || !gmail.isConfigured()) return { ok: false, why: 'google not configured' };
  if (!gmail.hasTokenForUser(userKey)) return { ok: false, why: 'no google token' };

  const out = await watch.scan({ gmail, gate, userKey });
  for (const rec of out.told || []) {
    const text = notify.block(rec);
    await say(text);
    gate.markSecurity(rec.id, { sentAt: new Date().toISOString() });
  }
  return out;
}

function start({ everyMs = watch.POLL_MS, key = 'owner' } = {}) {
  userKey = key;
  stop();
  timer = setInterval(() => { tick().catch(() => {}); }, everyMs);
  if (timer.unref) timer.unref();
  return { ok: true, everyMs };
}

function stop() { if (timer) clearInterval(timer); timer = null; }

async function authLink({ reqHost }) {
  const url = require('../google').getAuthUrl(userKey, reqHost);
  if (!url) return { ok: false, why: 'GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET are not set' };
  await say(`Tap to connect your Gmail, sir:\n${url}\n\nThis is read-only, and it is how I watch for security mail.`);
  return { ok: true, url };
}

function status() { return { running: Boolean(timer), day: watch.state(), route: rae.route(), pending }; }

module.exports = {
  setSender, setGmail, setDriver, start, stop, tick, status, authLink,
  handleReply, lock, beginPassword, submitPassword, rae, password, lockout, watch, notify,
};
