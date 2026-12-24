"use strict";
/**
 * face/match.js — is this frame the same person?
 *
 * Weighted overlap of the descriptor fields. Clothing and hair carry the most
 * because they are what actually changes between frames of a stranger walking;
 * build and age band carry least because everyone reads them the same way.
 *
 * Three verdicts, not two. "unsure" exists so a soft read does not cry wolf.
 */

const WEIGHTS = { clothing: 4, hair: 3, accessories: 2, marks: 2, colours: 2, build: 2, ageBand: 1 };
const HIT    = Number(process.env.FACE_HIT_THRESHOLD) || 0.62;
const FLOOR  = Number(process.env.FACE_MISS_THRESHOLD) || 0.38;

const STOP = new Set(["a", "an", "the", "and", "with", "in", "of", "on", "is", "looks", "like", "wearing", "has", "some", "very"]);

function tokens(s) {
  return new Set(String(s || "").toLowerCase().replace(/[^a-z0-9\s-]/g, " ").split(/\s+/)
    .filter((w) => w.length > 2 && !STOP.has(w)));
}

/** Jaccard plus a small bigram bonus, so word order does not decide a match. */
function overlap(a, b) {
  const A = tokens(a), B = tokens(b);
  if (!A.size && !B.size) return 0;
  if (!A.size || !B.size) return 0;
  let shared = 0;
  for (const w of A) if (B.has(w)) shared++;
  const jac = shared / (A.size + B.size - shared);
  let bigrams = 0, total = 0;
  for (const w of A) {
    if (w.length < 5) continue;
    total++;
    for (const v of B) if (v.length >= 5 && v.slice(0, 4) === w.slice(0, 4)) { bigrams++; break; }
  }
  return Math.min(1, jac + (total ? (bigrams / total) * 0.25 : 0));
}

/** score(target, candidate) → 0..1 over the fields both descriptors filled. */
function score(target, candidate) {
  if (!target || !candidate) return 0;
  let got = 0, weight = 0;
  for (const [field, w] of Object.entries(WEIGHTS)) {
    const a = target[field], b = candidate[field];
    if (!a || !b) continue;
    weight += w;
    got += w * overlap(a, b);
  }
  return weight ? Math.round((got / weight) * 1000) / 1000 : 0;
}

/** verdict(score, hit, floor) → "hit" | "unsure" | "no". */
function verdict(s, hit = HIT, floor = FLOOR) {
  const n = Number(s) || 0;
  if (n >= hit) return "hit";
  if (n >= floor) return "unsure";
  return "no";
}

/**
 * compare(target, candidate) → { score, verdict, matched, missed }.
 * matched/missed name the fields, so the message can say why it is unsure.
 */
function compare(target, candidate) {
  const s = score(target, candidate);
  const matched = [], missed = [];
  for (const field of Object.keys(WEIGHTS)) {
    if (!target?.[field] || !candidate?.[field]) continue;
    (overlap(target[field], candidate[field]) >= 0.4 ? matched : missed).push(field);
  }
  return { score: s, verdict: verdict(s), matched, missed };
}

module.exports = { compare, score, verdict, HIT, FLOOR, WEIGHTS };
