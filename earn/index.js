'use strict';
/**
 * earn/index.js — the initiative loop.
 *
 * Bounded and interruptible: one job per tick, guardrails before any spend, a
 * WhatsApp only on a real outcome (paid / blocked), never running commentary.
 * Earnings are claimed, not assumed — a job sits in `submitted` until something
 * confirms it.
 */

const wallet = require('./wallet');
const rpc = require('./rpc');
const rae = require('./rae');
const bounties = require('./bounties');
const guardrails = require('./guardrails');

let notifyFn = null;
const setNotifier = (fn) => { notifyFn = fn; };

async function status() {
  const { address, created } = wallet.ensure();
  const sol = await rpc.balanceSol(address);
  return { address, created, sol, guard: guardrails.check({ balanceSol: sol }) };
}

/** Extract candidate bounties out of a listing payload. */
function fromListing(payload, { minRewardSol = 0 } = {}) {
  const rows = [].concat(payload?.bounties || payload?.data || payload || []);
  const seen = new Set(bounties.load().jobs.map((j) => j.url));
  let added = 0;
  for (const r of rows) {
    const url = r && (r.url || r.link || r.href);
    const title = r && (r.title || r.name);
    const reward = Number((r && (r.rewardSol ?? r.reward)) || 0) || 0;
    if (!url || !title || seen.has(url) || reward < minRewardSol) continue;
    seen.add(url);
    bounties.add({ title, url, rewardSol: reward, source: 'listing' });
    added++;
  }
  return { added };
}

async function build(jobId, harPath) {
  const job = bounties.load().jobs.find((j) => j.id === jobId);
  if (!job) return { ok: false, why: 'no job ' + jobId };
  const guard = guardrails.check({ balanceSol: await rpc.balanceSol(wallet.address()) });
  if (!guard.ok) {
    bounties.move(jobId, 'failed', { reason: guard.why });
    if (notifyFn) await notifyFn(`\ud83d\udcb8 Stalled on "${job.title}": ${guard.why}. Top the wallet up and I'll carry on.`).catch(() => {});
    return { ok: false, why: guard.why };
  }
  bounties.move(jobId, 'building', { reason: harPath || 'no har yet' });
  if (!harPath) return { ok: true, status: 'building' };
  const made = await rae.fromHar(harPath, { name: job.id });
  if (!made.ok) {
    bounties.move(jobId, 'failed', { reason: made.why });
    if (notifyFn) await notifyFn(`\ud83d\udcb8 Client build failed on "${job.title}": ${made.why}`).catch(() => {});
    return made;
  }
  bounties.move(jobId, 'built', { reason: 'client generated', artifact: made.dir });
  return { ok: true, dir: made.dir };
}

async function tick({ har = null } = {}) {
  const job = bounties.next();
  if (!job) return { ok: true, idle: true };
  return build(job.id, har);
}

module.exports = { setNotifier, status, fromListing, build, tick, wallet, rpc, rae, bounties, guardrails };
