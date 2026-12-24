"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — MAIL: one send() for everything
//
// Both the enquiry form and the cold outreach go through here, so
// there is one place that knows about delivery, queueing and bounce.
//
// Providers, in order:
//   1. AgentMail  — already used by the revamp pipeline (AGENTMAIL_API_KEY)
//   2. Resend    — RESEND_API_KEY + MAIL_FROM
//   3. queue      — no provider configured: the mail is stored, not lost
//
// A send that fails for a reason that means "this address is dead" sets
// the bounce flag on that address, and callers can check isBounced()
// before pretending a lead still has a working email.
// ═══════════════════════════════════════════════════════════════

const fs   = require("fs");
const path = require("path");
const crypto = require("crypto");

const DATA_DIR  = path.join(__dirname, "..", "data");
const QUEUE     = path.join(DATA_DIR, "mail-queue.json");
const BOUNCES   = path.join(DATA_DIR, "mail-bounces.json");
const LOG       = path.join(DATA_DIR, "mail-log.json");

function readJson(file, fallback) {
  try { return JSON.parse(fs.readFileSync(file, "utf8")); } catch { return fallback; }
}
function writeJson(file, value) {
  fs.mkdirSync(DATA_DIR, { recursive: true });
  try { fs.writeFileSync(file, JSON.stringify(value, null, 2)); } catch { /* non-fatal */ }
}

const norm = (a) => String(a || "").trim().toLowerCase();

// ── BOUNCE LEDGER ───────────────────────────────────────────────
function markBounce(address, reason) {
  const all = readJson(BOUNCES, {});
  const key = norm(address);
  if (!key) return;
  all[key] = { at: new Date().toISOString(), reason: String(reason || "bounced") };
  writeJson(BOUNCES, all);
}
function isBounced(address) {
  const key = norm(address);
  return !!readJson(BOUNCES, {})[key];
}
function bounceReason(address) {
  const rec = readJson(BOUNCES, {})[norm(address)];
  return rec ? rec.reason : "";
}
function clearBounce(address) {
  const all = readJson(BOUNCES, {});
  delete all[norm(address)];
  writeJson(BOUNCES, all);
}

// ── PROVIDERS ───────────────────────────────────────────────────
/** Dead-address signals: these mean the mailbox is gone, not that we were throttled. */
function looksLikeBounce(status, body) {
  if (status === 550 || status === 551 || status === 553) return true;
  if (status === 422 || status === 400) return /recipient|address|mailbox|domain/i.test(body);
  return /mailbox (not found|unavailable)|no such user|recipient address rejected|does not exist/i.test(body);
}

async function viaAgentMail(msg) {
  const Mail = require("../agent-mail");
  if (!Mail.isConfigured()) return { skip: true };
  const inbox = await Mail.getOrCreateInbox("site-enquiries", { displayName: "Jarvis - Site enquiries" });
  if (!inbox || inbox.error) return { skip: true };
  const r = await Mail.sendMessage(inbox.inbox_id, {
    to: msg.to, subject: msg.subject, text: msg.text, html: msg.html, cc: msg.cc,
  });
  if (r && r.error) return { ok: false, status: 0, body: String(r.error), provider: "agentmail" };
  return { ok: true, provider: "agentmail", id: (r && (r.message_id || r.id)) || "" };
}

async function viaResend(msg) {
  const key = String(process.env.RESEND_API_KEY || "").trim();
  const from = String(process.env.MAIL_FROM || "").trim();
  if (!key || !from) return { skip: true };
  const res = await fetch("https://api.resend.com/emails", {
    method: "POST",
    headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
    body: JSON.stringify({ from, to: [msg.to], cc: msg.cc ? [msg.cc] : undefined, subject: msg.subject, text: msg.text, html: msg.html }),
  });
  const body = await res.text().catch(() => "");
  if (res.ok) {
    let id = "";
    try { id = JSON.parse(body).id || ""; } catch { /* ignore */ }
    return { ok: true, provider: "resend", id };
  }
  return { ok: false, status: res.status, body, provider: "resend" };
}

// ── SEND ────────────────────────────────────────────────────────
/**
 * send({ to, subject, text, html, cc, leadId, kind })
 * → { ok, id, provider } or { ok:false, queued:true, id, error }
 * Never throws. A failure is queued and logged, and a bounce marks the address.
 */
async function send(msg = {}) {
  const to = String(msg.to || "").trim();
  if (!to) return { ok: false, error: "no recipient" };
  if (!msg.subject || (!msg.text && !msg.html)) return { ok: false, error: "subject and text are required" };

  const record = {
    id: crypto.randomBytes(6).toString("hex"),
    to, cc: msg.cc || "", subject: msg.subject,
    text: msg.text || "", html: msg.html || "",
    leadId: msg.leadId || "", kind: msg.kind || "outreach",
    at: new Date().toISOString(),
  };

  let result = { skip: true };
  try { result = await viaAgentMail(record); } catch (e) { result = { ok: false, error: e.message }; }
  if (result.skip) {
    try { result = await viaResend(record); } catch (e) { result = { ok: false, error: e.message }; }
  }

  if (result.ok) {
    const log = readJson(LOG, []);
    log.push({ ...record, ok: true, provider: result.provider, messageId: result.id });
    writeJson(LOG, log.slice(-500));
    return { ok: true, id: record.id, provider: result.provider };
  }

  // Nothing configured at all is not a bounce, just a queue.
  const noProvider = !!result.skip;
  if (!noProvider && result.status && looksLikeBounce(result.status, result.body || "")) markBounce(to, result.body || `HTTP ${result.status}`);

  const queue = readJson(QUEUE, []);
  queue.push({ ...record, error: noProvider ? "no mail provider configured" : String(result.body || result.error || "send failed").slice(0, 300) });
  writeJson(QUEUE, queue.slice(-200));
  return { ok: false, queued: true, id: record.id, error: queue[queue.length - 1].error };
}

function queued() { return readJson(QUEUE, []); }
function log() { return readJson(LOG, []); }
function clearQueue() { writeJson(QUEUE, []); return true; }

module.exports = { send, markBounce, isBounced, bounceReason, clearBounce, queued, clearQueue, log, looksLikeBounce };
