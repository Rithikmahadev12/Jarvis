'use strict';
/**
 * keysupply/index.js — the one call the rest of Jarvis makes.
 *
 *   const ks = require('./keysupply');
 *   const r = await ks.resupply('bland', { reason: '402 at dial' });
 *   if (!r.ok) -> agent texts the owner
 *
 * Order of work: is this even refillable → do we have budget → mint + verify +
 * write .env → tell the owner once. WhatsApp is the FALLBACK, never the first
 * move, which is the whole point of the module.
 */

const registry = require('./registry');
const signup = require('./signup');
const { setKey } = require('./env-write');

const history = [];
let notifyFn = null;

/** Wire the owner channel once at boot (function (text) => Promise). */
function setNotifier(fn) { notifyFn = fn; }

function describe(r, id) {
  const e = registry.entry(id);
  const where = `Set it in Render → Environment and anywhere else (${e ? e.env : id}).`;
  if (r.ok) {
    return `🔑 ${r.label || id}: key ran dry, so I minted a new one myself from a temp gmail (${r.email}).\n` +
      `Wrote it to .env as ${r.env}${r.verified ? ' and probed it — works' : ' (unprobed)'}.\n` +
      `New key: ${r.key}\n${where}`;
  }
  return `🔑 ${id}: key ran dry and I couldn't refill it myself (${r.why}).\n${where}\nWant me to retry, or will you do it?`;
}

/**
 * @param {string} id  provider id
 * @param {object} [opts] { reason, dryRun, envFile, useSms }
 * @returns {Promise<{ok:boolean, key?:string, env?:string, why?:string, notified:boolean}>}
 */
async function resupply(id, opts = {}) {
  const e = registry.entry(id);
  if (!e) return { ok: false, why: 'provider not refillable', notified: false };

  let result;
  try { result = await signup.run(id, opts); }
  catch (err) { result = { ok: false, why: err.message }; }

  const record = Object.assign({ id, at: new Date().toISOString(), reason: opts.reason || '' }, result);
  history.push(record);

  // Exactly one message per event, and only when we got the key.
  let notified = false;
  if (notifyFn && (result.ok || opts.notifyOnFail)) {
    try { await notifyFn(describe(result, id)); notified = true; } catch { /* message loss is not fatal */ }
  }
  return Object.assign({ notified }, result);
}

/** Provider-agnostic guard: call at the top of a fetch that just came back dry. */
async function handleExhaustion(id, res, opts = {}) {
  if (!registry.isExhausted(id, res)) return { ok: false, why: 'not exhaustion' };
  const e = registry.entry(id);
  if (registry.budgetLeft(id) <= 0) {
    if (notifyFn) await notifyFn(`🔑 ${id}: out of credits and out of refill attempts. Set ${e ? e.env : id} yourself.`).catch(() => {});
    return { ok: false, why: 'budget spent', notified: Boolean(notifyFn) };
  }
  return resupply(id, Object.assign({ reason: `HTTP ${res.status}` }, opts));
}

/** Apply a key the owner pasted back in the chat. */
function adopt(id, key, opts = {}) {
  const e = registry.entry(id);
  if (!e) throw new Error('unknown provider ' + id);
  setKey(e.env, key, { file: opts.envFile });
  registry.resetBudget();
  return { ok: true, env: e.env };
}

module.exports = { resupply, handleExhaustion, adopt, setNotifier, history, registry };
