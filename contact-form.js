"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — SITE ENQUIRY FORM
//
// The "Schedule service online" promise needs something behind it.
// A submission here:
//   1. is spam-checked with a honeypot and a time trap (no captcha, no
//      external service, works with JavaScript off except for the trap)
//   2. is STORED first, before any mail leaves, so a dead business
//      address never loses the message
//   3. is mailed to the business and CC'd to the owner
//
// If the business address has already bounced, the mail is skipped and
// the submission is flagged, and the owner is told to forward it.
// ═══════════════════════════════════════════════════════════════

const fs   = require("fs");
const path = require("path");
const crypto = require("crypto");

const DATA_DIR = path.join(__dirname, "data");
const STORE    = path.join(DATA_DIR, "form-submissions.json");
const MIN_MS   = 2500;          // faster than this is a bot
const MAX_MS   = 1000 * 60 * 60 * 8;

function readAll() {
  try { return JSON.parse(fs.readFileSync(STORE, "utf8")); } catch { return []; }
}
function writeAll(list) {
  fs.mkdirSync(DATA_DIR, { recursive: true });
  try { fs.writeFileSync(STORE, JSON.stringify(list, null, 2)); } catch { /* non-fatal */ }
}

const clean = (v, max) => String(v == null ? "" : v).replace(/[\u0000-\u001f]/g, " ").replace(/\s+/g, " ").trim().slice(0, max);

/**
 * checkSpam(fields) → { ok, reason }
 * honeypot: the "website" input is hidden, a human never fills it.
 * time trap: the "t" hidden input carries the render timestamp.
 */
function checkSpam(fields) {
  if (String(fields.website || "").trim()) return { ok: false, reason: "honeypot" };
  const t = Number(fields.t || 0);
  if (!t) return { ok: true, reason: "no-timestamp" };       // JS off: allow it
  const age = Date.now() - t;
  if (age < MIN_MS) return { ok: false, reason: "too-fast" };
  if (age > MAX_MS) return { ok: false, reason: "stale" };
  return { ok: true, reason: "" };
}

/** Validate the human fields. Returns { ok, value } or { ok:false, error }. */
function validate(fields) {
  const name = clean(fields.name, 120);
  const contact = clean(fields.contact, 160);
  const message = clean(fields.message, 2000);
  if (!name) return { ok: false, error: "Please add your name." };
  if (!contact) return { ok: false, error: "Please add a phone number or email." };
  if (message.length < 4) return { ok: false, error: "Please say what you need." };
  const isEmail = /@/.test(contact);
  return { ok: true, value: { name, contact, message, contactIsEmail: isEmail } };
}

/**
 * submit({ business, leadId, fields }) → { ok, id, mailed, skipped, error }
 * stores first, mails second. Never throws.
 */
async function submit({ business = {}, leadId = "", fields = {}, deps = {} } = {}) {
  const spam = checkSpam(fields);
  if (!spam.ok) return { ok: false, dropped: spam.reason };
  const v = validate(fields);
  if (!v.ok) return { ok: false, error: v.error };

  const entry = {
    id: crypto.randomBytes(6).toString("hex"),
    leadId, business: business.name || "", at: new Date().toISOString(),
    ip: clean(fields.ip, 60), ...v.value, mailed: false, why: "",
  };
  const all = readAll();
  all.push(entry);
  writeAll(all.slice(-500));

  const Mail = deps.mail || require("./mail/send");
  const to = String(business.email || "").trim();
  if (!to || Mail.isBounced(to)) {
    entry.why = !to ? "no business address" : `address bounced: ${Mail.bounceReason(to)}`;
    entry.mailed = false;
    writeAll(all);
    return { ok: true, id: entry.id, mailed: false, why: entry.why };
  }

  const r = await Mail.send({
    to,
    cc: String(process.env.REVAMP_OWNER_EMAIL || "").trim() || undefined,
    subject: `Website enquiry from ${v.value.name}`,
    text: [
      `New enquiry through ${business.name || "the site"}${business.city ? ` (${business.city})` : ""}.`,
      "",
      `Name: ${v.value.name}`,
      `Contact: ${v.value.contact}`,
      "",
      v.value.message,
      "",
      `Received ${entry.at}`,
    ].join("\n"),
    leadId, kind: "enquiry",
  });
  entry.mailed = !!r.ok;
  entry.why = r.ok ? "" : String(r.error || "send failed");
  writeAll(all);
  return { ok: true, id: entry.id, mailed: entry.mailed, why: entry.why };
}

function list({ leadId } = {}) {
  const all = readAll();
  return leadId ? all.filter((s) => s.leadId === leadId) : all;
}

module.exports = { submit, checkSpam, validate, list, readAll };
