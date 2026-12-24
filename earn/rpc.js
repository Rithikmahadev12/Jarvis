'use strict';
/**
 * earn/rpc.js — the only thing that talks to Solana.
 *
 * Read-only: balance. Endpoint from SOLANA_RPC_URL, defaulting to the public
 * mainnet-beta host (throttled, fine for a balance read).
 */

const DEFAULT_RPC = 'https://api.mainnet-beta.solana.com';
const LAMPORTS_PER_SOL = 1e9;

const rpcUrl = () => (process.env.SOLANA_RPC_URL || DEFAULT_RPC).replace(/\/+$/, '');

async function call(method, params) {
  const r = await fetch(rpcUrl(), {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ jsonrpc: '2.0', id: 1, method, params }),
  });
  if (!r.ok) throw new Error(`solana rpc ${method} -> HTTP ${r.status}`);
  const j = await r.json();
  if (j.error) throw new Error('solana rpc ' + j.error.message);
  return j.result;
}

/** Balance in SOL, or null when the RPC is unreachable. */
async function balanceSol(address, { fetchImpl = fetch } = {}) {
  try {
    const r = await fetchImpl(rpcUrl(), {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'getBalance', params: [address, { commitment: 'confirmed' }] }),
    });
    if (!r.ok) return null;
    const j = await r.json();
    return ((j && j.result && j.result.value) || 0) / LAMPORTS_PER_SOL;
  } catch { return null; }
}

const lamportsToSol = (n) => Number(n) / LAMPORTS_PER_SOL;
const solToLamports = (n) => Math.round(Number(n) * LAMPORTS_PER_SOL);

module.exports = { rpcUrl, call, balanceSol, lamportsToSol, solToLamports, LAMPORTS_PER_SOL };
