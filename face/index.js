"use strict";
/**
 * face/index.js — one photo in, one question out.
 *
 * The order is deliberate and fixed:
 *   intake → describe → gate (ask) → [owner says yes] → background watch
 * Nothing starts watching before the owner's answer is on the record, even when
 * the answer is obviously going to be yes.
 */

const intake   = require("./intake");
const vision   = require("./vision");
const match    = require("./match");
const gev      = require("./gev");
const gate     = require("../approval-gate");
const background = require("./background");
const { Sender } = require("../whatsapp-send");

const SURFACES = new Set(["whatsapp", "exe", "ride", "api"]);

/**"find them", "who is this", "look for her" — the ask that starts it. */
function isLook(text) {
  const t = String(text || "").toLowerCase();
  return /\b(find|look for|look up|track|spot|identify|who is|who's)\b/.test(t) || /\bfind (them|him|her|this person|this guy|this girl)\b/.test(t);
}

/**
 * start({ image, source, text, point, to, apiKey, userKey }, opts)
 * → { ok, id, message, card } or { ok:false, reason }.
 * Sends the question itself when a number and key are given.
 */
async function start(input = {}, opts = {}) {
  const source = SURFACES.has(input.source) ? input.source : "api";
  const rec = intake.accept({ image: input.image, source, note: input.text });
  if (!rec.ok) return { ok: false, reason: rec.reason };

  const seen = await vision.describe(rec, opts);
  if (!seen.ok) return { ok: false, reason: `could not read the photo: ${seen.reason}`, intake: rec };

  const place = input.point ? await gev.card(input.point, opts) : { ok: false, reason: "no location on the photo" };

  const asked = gate.requestWatch({
    subjectId: rec.hash,
    phrase: seen.descriptor.phrase || "",
    descriptor: seen.descriptor,
    place: place.ok ? place.place : "",
    point: input.point || null,
    source,
  });
  if (!asked.ok) return { ok: false, reason: asked.reason, intake: rec };

  const message = gate.watchMessage(asked.request);
  if (input.to && input.apiKey && opts.send !== false) {
    await Sender.sendText(input.apiKey, message, input.to).catch(() => {});
  }
  return { ok: true, id: asked.id, request: asked.request, message, card: place.ok ? place : null, intake: rec, engine: seen.engine };
}

/**
 * answer({ text, frame, point }, opts) → what the poller should do next.
 * Handles "yes"/"no" for a pending watch, and "stop watching" for a running one.
 */
async function answer(input = {}, opts = {}) {
  if (background.parseStop(input.text)) {
    const job = background.running();
    if (!job) return { handled: true, reply: "Nothing is being watched right now." };
    background.stop(job.id);
    return { handled: true, reply: `Stopped watching (${job.ticks} frames checked).` };
  }

  const parsed = gate.parseWatch(input.text);
  if (!parsed) return { handled: false };

  const target = parsed.ids.length ? null : gate.latestWatch();
  const id = parsed.ids[0] || target?.id;
  if (!id) return { handled: false };

  const decided = gate.decideWatch({ id, choice: parsed.choice });
  if (!decided.ok) return { handled: true, reply: decided.error };
  if (decided.twice) return { handled: true, reply: "" };

  if (parsed.choice === "no") return { handled: true, reply: "Fine, one look only. Nothing is watching." };

  const rec = decided.record;
  const started = background.start({
    targetId: rec.subjectId, descriptor: rec.descriptor, point: rec.point, consentId: rec.id,
  }, opts);
  if (!started.ok) return { handled: true, reply: `Could not start watching: ${started.reason}` };

  return {
    handled: true,
    job: started.job,
    reply: `Watching in the background. ${rec.place ? `${rec.place}. ` : ""}Capped at ${Math.round(background.runtimeMs(started.job.cfg) / 60000)} minutes, every ${started.job.cfg.intervalS}s. Say "stop watching" to end it.`,
  };
}

/** report(job, outcome) — the progress/result line for WhatsApp. */
function report(job, outcome) {
  if (outcome?.hit) {
    const lines = [`Possible match (${Math.round(outcome.hit.score * 100)}%) after ${job.ticks} frames.`];
    if (outcome.hit.descriptor?.phrase) lines.push(outcome.hit.descriptor.phrase);
    if (job.point) lines.push(`Open: ${gev.base({})}/#${job.point.lat},${job.point.lon}`);
    return lines.join("\n");
  }
  if (job.status === "expired") return `Stopped at the ${Math.round(background.runtimeMs(job.cfg) / 60000)} minute cap, no match. Best was ${Math.round(job.best * 100)}%.`;
  if (job.status === "stopped") return `Stopped. Best was ${Math.round(job.best * 100)}% over ${job.ticks} frames.`;
  return "";
}

module.exports = { start, answer, report, isLook, match, background, gev, vision, intake };
