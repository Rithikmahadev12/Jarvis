"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — APPROVAL GATE
//
// ONE store. TWO ways in:
//   source "lead"   — a new prospect was found and a preview was built
//   source "reply"  — a business answered and asked us to call
//
// Both produce the same record and both wait for the same three words:
//   call | email | skip
//
// Nothing dials and nothing sends until a choice is on the record. A second
// "call" cannot dial twice: decide() takes the record out of "pending" the
// moment it writes, so the second reply finds nothing to fire.
//
// When a business asks a question, the question rides in the same record and
// is put into the dialled brief, so the call opens by answering it.
// ═══════════════════════════════════════════════════════════════

const fs   = require("fs");
const path = require("path");
const crypto = require("crypto");

const DATA_DIR = path.join(__dirname, "data");
const STORE    = path.join(DATA_DIR, "approvals.json");
const CHOICES  = new Set(["call", "email", "skip"]);

function readAll() {
  try { return JSON.parse(fs.readFileSync(STORE, "utf8")); } catch { return []; }
}
function writeAll(list) {
  fs.mkdirSync(DATA_DIR, { recursive: true });
  try { fs.writeFileSync(STORE, JSON.stringify(list.slice(-300), null, 2)); } catch { /* non-fatal */ }
}

const clean = (v, max) => String(v == null ? "" : v).replace(/\s+/g, " ").trim().slice(0, max || 400);

/**
 * request({ leadId, source, business, previewUrl, question, said, suggested, number })
 * → { ok, id, request } on success, or { ok:false, skipped:true, reasons }.
 * A lead is refused without a preview (there is nothing to show the business);
 * either source is refused when nothing can reach the business at all.
 */
function request(input = {}) {
  const leadId = clean(input.leadId, 40);
  if (!leadId) return { ok: false, skipped: true, reasons: ["no lead id"] };

  const source = input.source === "reply" ? "reply" : "lead";
  const b = input.business || {};
  const phone = clean(b.phone || input.number, 40);
  const email = clean(b.email, 160);
  const previewUrl = clean(input.previewUrl, 400);

  if (!phone && !email) return { ok: false, skipped: true, reasons: ["unreachable: no phone and no email"] };
  if (source === "lead" && !previewUrl) return { ok: false, skipped: true, reasons: ["no preview published"] };

  const reasons = [];
  if (!phone) reasons.push("call only not possible: no phone");
  if (!email) reasons.push("call only: no email");

  const all = readAll();
  const open = all.find((r) => r.leadId === leadId && r.status === "pending");
  const rec = open || {
    id: crypto.randomBytes(5).toString("hex"), leadId, status: "pending",
    chosen: "", decidedAt: "", createdAt: new Date().toISOString(),
  };
  Object.assign(rec, {
    source,
    business: clean(b.name, 160),
    phone, email, previewUrl,
    question: clean(input.question, 600),
    said: clean(input.said, 900),
    suggested: clean(input.suggested, 600),
    canCall: !!phone, canEmail: !!email,
    reasons: reasons.join("; "),
    updatedAt: new Date().toISOString(),
  });
  if (!open) all.push(rec);
  writeAll(all);
  return { ok: true, id: rec.id, request: rec };
}

/** The WhatsApp block the owner sees. Same layout for both sources. */
function message(rec) {
  const lines = [];
  if (rec.source === "reply") {
    lines.push(`${rec.business || "A business"} replied and asked to be called.`);
  } else {
    lines.push(`New lead: ${rec.business || "untitled"}`);
  }
  lines.push("");
  if (rec.phone) lines.push(`Number: ${rec.phone}`);
  if (rec.email) lines.push(`Email: ${rec.email}`);
  if (rec.said) lines.push(``, `They said: "${rec.said}"`);
  if (rec.question) lines.push(``, `They asked: ${rec.question}`);
  if (rec.suggested) lines.push(`Suggested answer: ${rec.suggested}`);
  if (rec.previewUrl) lines.push(``, `Preview: ${rec.previewUrl}`);
  lines.push("");
  const options = [];
  if (rec.canCall) options.push(`"call ${rec.id}"`);
  if (rec.canEmail) options.push(`"email ${rec.id}"`);
  options.push(`"skip ${rec.id}"`);
  lines.push(`Reply ${options.slice(0, -1).join(", ")}${options.length > 1 ? ` or ${options[options.length - 1]}` : options[0]}.`);
  if (rec.reasons) lines.push(`(${rec.reasons})`);
  return lines.join("\n");
}

/**
 * Parse "call ab12", "email ab12", "skip ab12" (also "call all").
 * → { choice, ids } or null.
 */
function parseChoice(text) {
  const t = String(text || "").trim().toLowerCase().replace(/[.!]+$/, "");
  const m = t.match(/^(call|email|skip)\b[\s,:-]*(.*)$/);
  if (!m) return null;
  const choice = m[1];
  const tokens = (m[2] || "").replace(/[,.!&]/g, " ").split(/\s+/).filter(Boolean);
  if (!tokens.length) return null;
  const ids = [];
  let all = false;
  for (const tok of tokens) {
    if (tok === "all") all = true;
    else if (/^[0-9a-f]{6,10}$/.test(tok)) ids.push(tok);
    else if (/^(it|them|both|please|pls|thanks)$/.test(tok)) continue;
    else return null;
  }
  if (!all && !ids.length) return null;
  return { choice, ids, all };
}

function pending() { return readAll().filter((r) => r.status === "pending"); }
function get(id) { return readAll().find((r) => r.id === id) || null; }
function byLead(leadId) {
  return readAll().filter((r) => r.leadId === leadId).sort((a, b) => String(b.createdAt).localeCompare(String(a.createdAt)))[0] || null;
}

/**
 * decide({ id, choice }) → { ok, record, twice } or { ok:false, error }.
 * "twice" is set when the record was already decided: the caller must not fire again.
 */
function decide({ id, choice } = {}) {
  if (!CHOICES.has(String(choice))) return { ok: false, error: `choice must be one of ${[...CHOICES].join("/")}` };
  const all = readAll();
  const rec = all.find((r) => r.id === id);
  if (!rec) return { ok: false, error: "no such approval" };
  if (rec.status !== "pending") return { ok: true, record: rec, twice: true, ok_previous: rec.chosen };
  if (choice === "call" && !rec.canCall) return { ok: false, error: "this lead has no phone number" };
  if (choice === "email" && !rec.canEmail) return { ok: false, error: "this lead has no valid email" };
  rec.status = choice === "skip" ? "parked" : "decided";
  rec.chosen = choice;
  rec.decidedAt = new Date().toISOString();
  writeAll(all);
  return { ok: true, record: rec };
}

function noteEnquiry(leadId, submissionId) {
  const all = readAll();
  const rec = all.find((r) => r.leadId === leadId && r.status === "pending");
  if (!rec) return false;
  rec.enquiryIds = [...(rec.enquiryIds || []), submissionId].slice(-20);
  rec.updatedAt = new Date().toISOString();
  writeAll(all);
  return true;
}

function markDialled(id, callId) {
  const all = readAll();
  const rec = all.find((r) => r.id === id);
  if (!rec) return false;
  rec.callId = callId || "";
  rec.dialledAt = new Date().toISOString();
  writeAll(all);
  return true;
}

// ═══════════════════════════════════════════════════════════════
// FACE WATCH — a third kind, kept in its own store
//
// source "face": a photo came in and a descriptor was written from it. The
// question is yes/no, not call/email/skip, so the store is separate and the
// two vocabularies cannot parse each other's words. Nothing watches until a
// yes is on the record.
// ═══════════════════════════════════════════════════════════════

const WATCH_STORE = path.join(DATA_DIR, "face-approvals.json");

function readWatches() {
  try { return JSON.parse(fs.readFileSync(WATCH_STORE, "utf8")); } catch { return []; }
}
function writeWatches(list) {
  fs.mkdirSync(DATA_DIR, { recursive: true });
  try { fs.writeFileSync(WATCH_STORE, JSON.stringify(list.slice(-200), null, 2)); } catch { /* non-fatal */ }
}

/** requestWatch({ subjectId, descriptor, phrase, place, point, source }) */
function requestWatch(input = {}) {
  const subjectId = clean(input.subjectId, 64);
  if (!subjectId) return { ok: false, reason: "no subject" };
  if (!input.descriptor || typeof input.descriptor !== "object") return { ok: false, reason: "no descriptor" };

  const all = readWatches();
  const open = all.find((r) => r.subjectId === subjectId && r.status === "pending");
  const rec = open || {
    id: crypto.randomBytes(5).toString("hex"), subjectId, status: "pending",
    chosen: "", createdAt: new Date().toISOString(),
  };
  Object.assign(rec, {
    phrase: clean(input.phrase, 200),
    descriptor: input.descriptor,
    place: clean(input.place, 200),
    point: input.point && Number.isFinite(Number(input.point.lat))
      ? { lat: Number(input.point.lat), lon: Number(input.point.lon) } : null,
    source: clean(input.source, 24),
    updatedAt: new Date().toISOString(),
  });
  if (!open) all.push(rec);
  writeWatches(all);
  return { ok: true, id: rec.id, request: rec };
}

/** The WhatsApp question. Same shape for every surface. */
function watchMessage(rec) {
  const lines = ["Picked someone up in that photo."];
  if (rec.phrase) lines.push("", `Looking for: ${rec.phrase}`);
  if (rec.place) lines.push("", `Place: ${rec.place}`);
  lines.push("", `Keep watching in the background? Reply "yes ${rec.id}" or "no ${rec.id}".`);
  if (rec.place) lines.push(`(yes runs it until a match, the runtime cap, or "stop watching".)`);
  return lines.join("\n");
}

/** "yes ab12cd34" / "no" / "keep watching" → { choice, ids, all } or null. */
function parseWatch(text) {
  const t = String(text || "").trim().toLowerCase().replace(/[.!]+$/, "");
  const m = t.match(/^(yes|y|yeah|yep|sure|ok|okay|keep watching|go|do it|no|n|nope|nah|one look(?: only)?)(?:\s|[,:-]|$)(.*)$/);
  if (!m) return null;
  const choice = /^(no|n|nope|nah|one look)/.test(m[1]) ? "no" : "yes";
  const ids = (m[2] || "").replace(/[,.&]/g, " ").split(/\s+/)
    .filter((tok) => /^[0-9a-f]{6,10}$/.test(tok));
  return { choice, ids, all: !ids.length };
}

function pendingWatches() { return readWatches().filter((r) => r.status === "pending"); }
function latestWatch() { const all = pendingWatches(); return all[all.length - 1] || null; }

/** decideWatch({ id, choice }) → { ok, record, twice } or { ok:false, error }. */
function decideWatch({ id, choice } = {}) {
  if (!["yes", "no"].includes(String(choice))) return { ok: false, error: "answer yes or no" };
  const all = readWatches();
  const rec = all.find((r) => r.id === id);
  if (!rec) return { ok: false, error: "no watch request with that id" };
  if (rec.status !== "pending") return { ok: true, record: rec, twice: true };
  rec.status = choice === "yes" ? "approved" : "declined";
  rec.chosen = choice;
  rec.decidedAt = new Date().toISOString();
  writeWatches(all);
  return { ok: true, record: rec };
}

module.exports = {
  request, message, parseChoice, decide, pending, get, byLead, noteEnquiry, markDialled, CHOICES,
  requestWatch, watchMessage, parseWatch, decideWatch, pendingWatches, latestWatch,
};
