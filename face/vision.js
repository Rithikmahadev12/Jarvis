"use strict";
/**
 * face/vision.js — picture in, description out.
 *
 * Gemini vision writes a fixed-width descriptor; the abliterated sandbox does
 * the same job through moondream when Gemini is out of keys or refusing.
 *
 * It is a descriptor, not an embedding: there is no face index here, and the
 * thing cannot name somebody it has never seen. What it can do is say "tall,
 * dark coat, round glasses, grey beanie" twice from two different frames, and
 * that is what matching is built on.
 */

const MODEL       = process.env.FACE_VISION_MODEL || "gemini-2.5-flash";
const GEMINI_BASE = process.env.GEMINI_BASE || "https://generativelanguage.googleapis.com/v1beta";
const OLLAMA_URL  = process.env.OLLAMA_URL || "http://127.0.0.1:11434";
const OLLAMA_MODEL = process.env.OLLAMA_VISION_MODEL || process.env.OLLAMA_MODEL || "moondream";
const TIMEOUT_MS  = Number(process.env.FACE_VISION_TIMEOUT_MS) || 30000;

// Width caps. Anything not on this list is dropped, so a chatty model cannot
// smuggle prose into the comparison.
const FIELDS = {
  build: 60, hair: 80, clothing: 160, accessories: 120,
  ageBand: 24, marks: 160, colours: 80, phrase: 140,
};

const PROMPT = [
  "Describe the main person in this photo for a later re-identification check.",
  "Reply with JSON only, no prose, no code fence, exactly these keys:",
  '{"build":"","hair":"","clothing":"","accessories":"","ageBand":"","marks":"","colours":"","phrase":""}',
  "build: height and build. hair: colour, length, style. clothing: garments top to bottom.",
  "accessories: glasses, hat, bag, headphones, jewellery, watch.",
  "ageBand: like '20s'. marks: scars, tattoos, beard, limp, anything steady.",
  "colours: dominant colours of what they wear. Use empty string when unsure.",
  "phrase: one line you could hand a person to look for them in a crowd.",
].join("\n");

async function withTimeout(run) {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), TIMEOUT_MS);
  try { return await run(ctl.signal); } finally { clearTimeout(t); }
}

/** Pull the first JSON object out of whatever the model wrapped it in. */
function extractJson(text) {
  const s = String(text || "").replace(/```(?:json)?/gi, "");
  const a = s.indexOf("{");
  const b = s.lastIndexOf("}");
  if (a < 0 || b <= a) return null;
  try { return JSON.parse(s.slice(a, b + 1)); } catch { return null; }
}

/** Keep only known keys, trim, and require enough of them to be worth a look. */
function parseDescriptor(raw) {
  const obj = typeof raw === "string" ? extractJson(raw) : raw;
  if (!obj || typeof obj !== "object") return null;
  const out = {};
  for (const [k, max] of Object.entries(FIELDS)) {
    const v = String(obj[k] == null ? "" : obj[k]).replace(/\s+/g, " ").trim().slice(0, max);
    if (v && !/^(unknown|n\/?a|none visible)$/i.test(v)) out[k] = v;
  }
  return Object.keys(out).length >= 3 ? out : null;
}

async function gemini(rec, opts) {
  const key = opts.geminiKey || process.env.GEMINI_API_KEY;
  if (!key) return { ok: false, reason: "no GEMINI_API_KEY" };
  const doFetch = opts.fetch || fetch;
  const url = `${GEMINI_BASE}/models/${MODEL}:generateContent?key=${encodeURIComponent(key)}`;
  const body = {
    contents: [{ parts: [{ text: PROMPT }, { inline_data: { mime_type: rec.mime, data: rec.base64 } }] }],
    generationConfig: { temperature: 0.1, maxOutputTokens: 400 },
  };
  const r = await withTimeout((signal) => doFetch(url, {
    method: "POST", signal, headers: { "content-type": "application/json" }, body: JSON.stringify(body),
  }));
  if (!r.ok) return { ok: false, reason: `gemini ${r.status}` };
  const j = await r.json();
  const text = j?.candidates?.[0]?.content?.parts?.map((p) => p.text).join("") || "";
  const d = parseDescriptor(text);
  return d ? { ok: true, descriptor: d, engine: "gemini" } : { ok: false, reason: "gemini gave no usable descriptor" };
}

async function moondream(rec, opts) {
  const doFetch = opts.fetch || fetch;
  if (opts.offline) return { ok: false, reason: "offline" };
  const r = await withTimeout((signal) => doFetch(`${OLLAMA_URL}/api/generate`, {
    method: "POST", signal, headers: { "content-type": "application/json" },
    body: JSON.stringify({ model: OLLAMA_MODEL, prompt: PROMPT, images: [rec.base64], stream: false, format: "json" }),
  }));
  if (!r.ok) return { ok: false, reason: `ollama ${r.status}` };
  const j = await r.json();
  const d = parseDescriptor(j?.response || "");
  return d ? { ok: true, descriptor: d, engine: "moondream" } : { ok: false, reason: "moondream gave no usable descriptor" };
}

/**
 * describe(rec, opts) → { ok, descriptor, engine } or { ok:false, reason }.
 * Gemini first, sandbox second. Both failing is a plain miss, never a throw.
 */
async function describe(rec, opts = {}) {
  if (!rec || !rec.base64) return { ok: false, reason: "no image" };
  const tried = [];
  for (const engine of [gemini, moondream]) {
    try {
      const out = await engine(rec, opts);
      if (out.ok) return out;
      tried.push(out.reason);
    } catch (e) {
      tried.push(`${engine.name}: ${e.name === "AbortError" ? "timed out" : e.message}`);
    }
  }
  return { ok: false, reason: tried.join("; ") };
}

module.exports = { describe, parseDescriptor, extractJson, PROMPT, FIELDS };
