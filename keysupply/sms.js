'use strict';
/**
 * keysupply/sms.js — one interface over free temp-SMS endpoints.
 *
 * Free numbers get rejected by a chunk of signup forms, so every call returns
 * a number AND a reader; signup.js retries once on a burned identity and then
 * hands back to WhatsApp. Nothing here is allowed to hang a caller: every wait
 * is bounded.
 */

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** Provider shapes, tried in order until one answers. */
const PROVIDERS = [
  {
    id: 'sms24',
    async acquire() {
      const r = await fetch('https://sms24.me/api/getnumbers', { headers: { accept: 'application/json' } });
      if (!r.ok) throw new Error('sms24 ' + r.status);
      const j = await r.json();
      const list = [].concat(j?.numbers || j?.data || []);
      const hit = list.find((n) => /^\(?\+?\d{6,}/.test(String(n.number || n.phone || '')));
      if (!hit) throw new Error('sms24 returned no numbers');
      return { number: String(hit.number || hit.phone).replace(/[^\d+]/g, ''), provider: 'sms24', raw: hit };
    },
    async read(num, since) {
      const r = await fetch('https://sms24.me/api/messages/' + encodeURIComponent(num), { headers: { accept: 'application/json' } });
      if (!r.ok) return [];
      const j = await r.json();
      return [].concat(j?.messages || j || []).map((m) => ({ body: String(m.text || m.body || m.message || ''), at: m.at || m.created_at || '' }));
    },
  },
]

async function acquire({ prefer = null } = {}) {
  const order = prefer ? PROVIDERS.filter((p) => p.id === prefer).concat(PROVIDERS.filter((p) => p.id !== prefer)) : PROVIDERS;
  const errors = [];
  for (const p of order) {
    try { return await p.acquire(); } catch (e) { errors.push(`${p.id}: ${e.message}`); }
  }
  const err = new Error('no temp-SMS provider answered — ' + errors.join(' | '));
  err.code = 'NO_SMS';
  throw err;
}

function providerFor(id) {
  return PROVIDERS.find((p) => p.id === id) || null;
}

/** Wait for a text matching `match`. Bounded; returns the matched body. */
async function waitFor(num, provider, { match = /\d{4,8}/, timeoutMs = 120000, intervalMs = 5000, since = null } = {}) {
  const p = providerFor(provider);
  if (!p) throw new Error('unknown sms provider: ' + provider);
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    let msgs = [];
    try { msgs = await p.read(num, since); } catch { /* keep waiting */ }
    for (const m of msgs) if (match.test(m.body)) return m.body;
    await sleep(intervalMs);
  }
  const err = new Error('no sms arrived');
  err.code = 'NO_SMS_CODE';
  throw err;
}

module.exports = { acquire, waitFor, providerFor, PROVIDERS };
