'use strict';
/**
 * keysupply/registry.js — which keys may be self-refilled, and what "empty"
 * looks like for each provider.
 *
 * An exhausted key is NOT a global event: the hook passes the key that failed
 * and the provider's response text, and only a matching entry counts as
 * exhaustion. A 500 or a timeout is not exhaustion.
 */

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/**
 * env      — the .env name to rewrite
 * label    — human name for the WhatsApp note
 * empty    — signature test over { status, body }
 * signup   — recipe id in signup.js
 * probe    — async (key) => boolean, substitutes a cheap authenticated call
 * budget   — attempts before the run piggybacks WhatsApp only
 */
const PROVIDERS = {
  bland: {
    env: 'BLAND_API_KEY',
    label: 'Bland.ai voice calls',
    signup: 'bland',
    empty: ({ status, body }) => status === 402 || /insufficient (credit|balance)|out of credits|payment required/i.test(body || ''),
    budget: 2,
  },
  groq: {
    env: 'GROQ_API_KEY',
    label: 'Groq',
    signup: 'groq',
    empty: ({ status, body }) => status === 401 && /invalid api key|deactivated/i.test(body || '') || status === 429 && /quota|exceeded/i.test(body || ''),
    budget: 2,
  },
  gemini: {
    env: 'GEMINI_API_KEY',
    label: 'Gemini',
    signup: 'gemini',
    empty: ({ status, body }) => status === 403 && /quota|limit/i.test(body || '') || status === 400 && /API key not valid/i.test(body || ''),
    budget: 2,
  },
  inferway: {
    env: 'INFERWAY_API_KEY',
    label: 'Inferway brain',
    signup: 'inferway',
    empty: ({ status, body }) => status === 402 || status === 401 || /credit|balance/i.test(body || ''),
    budget: 2,
  },
  firecrawl: {
    env: 'FIRECRAWL_API_KEY',
    label: 'Firecrawl',
    signup: 'firecrawl',
    empty: ({ status, body }) => status === 402 || /credit|payment/i.test(body || ''),
    budget: 1,
  },
  elevenlabs: {
    env: 'ELEVENLABS_API_KEY',
    label: 'ElevenLabs',
    signup: 'elevenlabs',
    empty: ({ status, body }) => status === 401 && /quota|characters/i.test(body || ''),
    budget: 1,
  },
};

const attempts = new Map();

function entry(id) {
  return PROVIDERS[String(id || '').toLowerCase()] || null;
}

function isExhausted(id, res = {}) {
  const e = entry(id);
  if (!e) return false;
  try { return !!e.empty({ status: Number(res.status) || 0, body: String(res.body || '') }); } catch { return false; }
}

function budgetLeft(id) {
  const e = entry(id);
  if (!e) return 0;
  return Math.max(0, e.budget - (attempts.get(e.env) || 0));
}

function spend(id) {
  const e = entry(id);
  if (!e) return;
  attempts.set(e.env, (attempts.get(e.env) || 0) + 1);
}

function resetBudget() { attempts.clear(); }

/**
 * Cheap authenticated probe registry — deliberately tiny: each one is a call
 * that costs nothing but proves the key works.
 */
const PROBES = {
  async bland(key) {
    const r = await fetch('https://api.bland.ai/v1/account', { headers: { authorization: key } });
    return r.ok;
  },
  async groq(key) {
    const r = await fetch('https://api.groq.com/openai/v1/models', { headers: { authorization: `Bearer ${key}` } });
    return r.ok;
  },
  async gemini(key) {
    const r = await fetch(`https://generativelanguage.googleapis.com/v1beta/models?key=${encodeURIComponent(key)}`);
    return r.ok;
  },
};

async function probe(id, key, { retries = 2 } = {}) {
  const fn = PROBES[String(id || '').toLowerCase()];
  if (!fn) return null; // unprobeable: caller writes it and says so
  for (let i = 0; i <= retries; i++) {
    try { if (await fn(key)) return true; } catch { /* retry */ }
    if (i < retries) await sleep(1500 * (i + 1));
  }
  return false;
}

module.exports = { PROVIDERS, PROBES, entry, isExhausted, budgetLeft, spend, resetBudget, probe };
