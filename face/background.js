"use strict";
/**
 * face/background.js — the watcher.
 *
 * Runs as the existing background job type, so chat, tasks and screen control
 * carry on while it looks. Three ways it stops, and only three: a match, the
 * runtime cap, or the owner saying stop.
 *
 * Neither the interval nor the cap is decoration. Every frame is a paid vision
 * call, so the cap is the spend cap.
 */

const crypto = require("crypto");
const fs     = require("fs");
const path   = require("path");

const match = require("./match");
const vision = require("./vision");

const DATA = path.join(__dirname, "..", "data");
const JOBS = path.join(DATA, "face-jobs.json");

const INTERVAL_S = Number(process.env.FACE_POLL_SECONDS) || 60;
const MAX_RUN_S  = Number(process.env.FACE_MAX_RUNTIME_S) || 1800;
const HARD_INTERVAL_S = 10;   // never poll faster than this, however low it is set

function readAll() {
  try { return JSON.parse(fs.readFileSync(JOBS, "utf8")); } catch { return []; }
}
function writeAll(list) {
  fs.mkdirSync(DATA, { recursive: true });
  try { fs.writeFileSync(JOBS, JSON.stringify(list.slice(-100), null, 2)); } catch { /* non-fatal */ }
}

const now = (opts) => (opts.now ? opts.now() : Date.now());

/** intervalMs(cfg) — clamped, so a 5 second setting does not hammer Gemini. */
function intervalMs(cfg = {}) {
  const s = Number(cfg.intervalS) || INTERVAL_S;
  return Math.max(HARD_INTERVAL_S, s) * 1000;
}
function runtimeMs(cfg = {}) {
  return (Number(cfg.maxRuntimeS) || MAX_RUN_S) * 1000;
}

/**
 * start({ targetId, descriptor, point, consentId, cfg })
 * → { ok, job } or { ok:false, reason }. Refuses without a consent id: the
 * gate is what the owner answered, and nothing watches without one.
 */
function start(input = {}, opts = {}) {
  if (!input.consentId) return { ok: false, reason: "no consent on the record" };
  if (!input.targetId) return { ok: false, reason: "no target" };
  if (!input.descriptor) return { ok: false, reason: "no descriptor" };
  const all = readAll();
  const open = all.find((j) => j.status === "running");
  if (open) return { ok: false, reason: `already watching ${open.id}` };

  const t = now(opts);
  const job = {
    id: crypto.randomBytes(4).toString("hex"),
    targetId: input.targetId,
    consentId: input.consentId,
    descriptor: input.descriptor,
    point: input.point || null,
    cfg: { intervalS: Number(input.cfg?.intervalS) || INTERVAL_S, maxRuntimeS: Number(input.cfg?.maxRuntimeS) || MAX_RUN_S },
    status: "running",
    startedAt: new Date(t).toISOString(),
    endsAt: new Date(t + runtimeMs(input.cfg)).toISOString(),
    ticks: 0, best: 0, verdict: "", reason: "",
  };
  all.push(job);
  writeAll(all);
  return { ok: true, job };
}

function get(id) { return readAll().find((j) => j.id === id) || null; }
function running() { return readAll().find((j) => j.status === "running") || null; }

function close(id, status, reason) {
  const all = readAll();
  const job = all.find((j) => j.id === id);
  if (!job) return null;
  job.status = status;
  job.reason = reason || "";
  job.closedAt = new Date().toISOString();
  writeAll(all);
  return job;
}

function stop(id, reason = "stopped by owner") { return close(id, "stopped", reason); }

/** "stop watching", "stop the face thing", "that's enough" → the running job. */
function parseStop(text) {
  const t = String(text || "").trim().toLowerCase().replace(/[.!]+$/, "");
  if (/^(stop|quit|cancel|enough)\b/.test(t) && /watch|look|find|face|search|track/.test(t)) return true;
  return /^(stop watching|stop looking|stop the (face|search|watch)|that'?s enough|give up)\b/.test(t);
}

/**
 * tick(id, { frame, opts }) → the job after this round.
 * job.status stays "running" unless it hit, ran out of time, or had no frame.
 * "no frame" is not a stop: ride may reconnect, WhatsApp may send another.
 */
async function tick(id, input = {}, opts = {}) {
  const job = get(id);
  if (!job) return { ok: false, reason: "no such job" };
  if (job.status !== "running") return { ok: true, job };

  const t = now(opts);
  if (t >= Date.parse(job.endsAt)) return { ok: true, job: close(id, "expired", "runtime cap reached") };

  const frame = input.frame || null;
  if (!frame) { job.ticks += 1; writeAll(readAll()); return { ok: true, job, skipped: "no frame" } }

  const seen = await vision.describe(frame, opts);
  job.ticks += 1;
  if (!seen.ok) { writeAll(readAll()); return { ok: true, job, skipped: seen.reason } }

  const cmp = match.compare(job.descriptor, seen.descriptor);
  job.best = Math.max(job.best, cmp.score);
  job.verdict = cmp.verdict;
  if (cmp.verdict === "hit") {
    const done = close(id, "hit", `matched ${cmp.score}`);
    return { ok: true, job: done, hit: { score: cmp.score, descriptor: seen.descriptor, matched: cmp.matched } };
  }
  writeAll(readAll());
  return { ok: true, job, unsure: cmp.verdict === "unsure" ? cmp : null };
}

/** notes(job) — the WhatsApp progress lines, kept short. */
function note(job, extra) {
  const left = Math.max(0, Math.round((Date.parse(job.endsAt) - Date.now()) / 60000));
  const lines = [`Watching. ${job.ticks} frames checked, best ${job.best ? Math.round(job.best * 100) + "%" : "—"}, ${left} min left.`];
  if (extra) lines.push(extra);
  return lines.join("\n");
}

module.exports = {
  start, stop, get, running, tick, note, parseStop,
  intervalMs, runtimeMs, INTERVAL_S, MAX_RUN_S, HARD_INTERVAL_S, JOBS,
};
