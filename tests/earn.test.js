'use strict';
/**
 * tests/earn.test.js — offline.
 *
 * Base58 vectors against the published ones, a real ed25519 keypair written at
 * 0600, guardrails refusing past the cap and at the reserve, a listing payload
 * deduping, and a forward-only queue that survives a reload.
 */
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');

const wallet = require('../earn/wallet');
const guard = require('../earn/guardrails');
const bounties = require('../earn/bounties');
const earn = require('../earn');

const tmp = (p) => fs.mkdtempSync(path.join(os.tmpdir(), p));

test('base58 matches the published vectors and round-trips', () => {
  assert.strictEqual(wallet.base58Encode(Buffer.from('')), '');
  assert.strictEqual(wallet.base58Encode(Buffer.from([0])), '1');
  assert.strictEqual(wallet.base58Encode(Buffer.from('Hello World!')), '2NEpo7TZRRrLZSi2U');
  assert.strictEqual(wallet.base58Decode('2NEpo7TZRRrLZSi2U').toString(), 'Hello World!');
  assert.strictEqual(wallet.base58Encode(Buffer.alloc(4, 0)), '1111');
});

test('a wallet is created once, at 0600, with a 32-byte base58 address', () => {
  const dir = tmp('wallet-');
  const file = path.join(dir, 'solana.json');
  const first = wallet.ensure(file);
  assert.strictEqual(first.created, true);
  assert.ok(wallet.isAddress(first.address), 'address decodes to 32 bytes');
  assert.strictEqual(fs.statSync(file).mode & 0o777, 0o600);
  const second = wallet.ensure(file);
  assert.strictEqual(second.created, false);
  assert.strictEqual(second.address, first.address);
  assert.ok(JSON.parse(fs.readFileSync(file, 'utf8')).secretKeyBase58);
});

test('guardrails refuse at the reserve and past the cap', () => {
  const env = { EARN_CAP_SOL: '0.02', EARN_RESERVE_SOL: '0.01' };
  assert.strictEqual(guard.check({ balanceSol: 0.01 }, env).ok, false);
  assert.match(guard.check({ balanceSol: 0.005 }, env).why, /reserve/);
  assert.strictEqual(guard.check({ spentSol: 0.02, balanceSol: 5 }, env).ok, false);
  assert.match(guard.check({ spentSol: 0.02, balanceSol: 5 }, env).why, /cap/);
  const ok = guard.check({ spentSol: 0.005, balanceSol: 0.05 }, env);
  assert.strictEqual(ok.ok, true);
  assert.ok(ok.headroomSol > 0 && ok.headroomSol <= 0.015);
  assert.strictEqual(guard.check({ balanceSol: null }, env).readOnly, true);
});

test('a listing dedupes on url and honours the reward floor', () => {
  const f = path.join(tmp('queue-'), 'queue.json');
  process.env.EARN_QUEUE = f;
  const payload = { bounties: [
    { title: 'Build a scraper', url: 'https://x/1', rewardSol: 0.3 },
    { title: 'Build a scraper again', url: 'https://x/1', rewardSol: 0.3 },
    { title: 'Tiny job', url: 'https://x/2', rewardSol: 0.001 },
  ] };
  const r = earn.fromListing(payload, { minRewardSol: 0.05 });
  assert.strictEqual(r.added, 1);
  assert.strictEqual(bounties.load(f).jobs.length, 1);
});

test('the queue is forward-only and survives a reload', () => {
  const f = path.join(tmp('queue2-'), 'queue.json');
  const job = bounties.add({ title: 'T', url: 'https://y/1' }, f);
  bounties.move(job.id, 'building', { reason: 'har' }, f);
  assert.strictEqual(bounties.load(f).jobs[0].status, 'building');
  assert.throws(() => bounties.move(job.id, 'found', {}, f), /not forward/);
  bounties.move(job.id, 'built', { reason: 'ok' }, f);
  bounties.move(job.id, 'submitted', { reason: 'pr' }, f);
  bounties.move(job.id, 'paid', { reason: '0.3 SOL' }, f);
  assert.strictEqual(bounties.totalRewardSol(), 0);
  bounties.load(f).jobs[0].rewardSol = 0.3;
  assert.ok(bounties.load(f).jobs[0].log.length === 4);
});

test('status reads the RPC and reports a guard verdict without spending', async () => {
  const dir = tmp('status-');
  const realKey = process.env.SOLANA_KEY_FILE;
  process.env.SOLANA_KEY_FILE = path.join(dir, 'solana.json');
  const realFetch = global.fetch;
  global.fetch = async () => ({ ok: true, json: async () => ({ result: { value: 12345678 } }) });
  try {
    const s = await earn.status();
    assert.ok(earn.wallet.isAddress(s.address));
    assert.ok(Math.abs(s.sol - 0.012345678) < 1e-12);
    assert.strictEqual(s.guard.ok, true);
  } finally {
    global.fetch = realFetch;
    process.env.SOLANA_KEY_FILE = realKey;
  }
});
