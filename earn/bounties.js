'use strict';
/**
 * earn/bounties.js — the scan → build → submit queue on disk.
 *
 * A job is a record, not a promise: it survives restarts and nothing advances
 * without a recorded reason. Statuses: found → building → built → submitted →
 * paid | failed.
 */

const fs = require('fs');
const path = require('path');

const file = () => path.resolve(process.env.EARN_QUEUE || path.join(process.env.JARVIS_ROOT || process.cwd(), 'data', 'earn', 'queue.json'));

function load(f = file()) {
  try { return JSON.parse(fs.readFileSync(f, 'utf8')); } catch { return { jobs: [] }; }
}

function save(state, f = file()) {
  fs.mkdirSync(path.dirname(f), { recursive: true });
  const tmp = f + '.tmp';
  fs.writeFileSync(tmp, JSON.stringify(state, null, 2));
  fs.renameSync(tmp, f);
}

let seq = 0;
const id = () => 'j' + Date.now().toString(36) + (seq++).toString(36);

function add({ title, url, rewardSol = 0, source = 'scan', notes = '' } = {}, f = file()) {
  if (!title || !url) throw new Error('job needs a title and a url');
  const state = load(f);
  const job = { id: id(), title, url, rewardSol: Number(rewardSol) || 0, source, notes, status: 'found', at: new Date().toISOString() };
  state.jobs.push(job);
  save(state, f);
  return job;
}

const ORDER = ['found', 'building', 'built', 'submitted', 'paid', 'failed'];

/** Forward-only. A backwards move needs force. */
function move(jobId, status, { force = false, reason = '', artifact = null } = {}, f = file()) {
  if (!ORDER.includes(status)) throw new Error('bad status ' + status);
  const state = load(f);
  const job = state.jobs.find((j) => j.id === jobId);
  if (!job) throw new Error('no job ' + jobId);
  const from = ORDER.indexOf(job.status);
  const to = ORDER.indexOf(status);
  if (!force && to <= from) throw new Error(`${job.status} -> ${status} is not forward`);
  job.status = status;
  job.at = new Date().toISOString();
  job.log = [].concat(job.log || [], { status, reason, at: job.at });
  if (artifact) job.artifact = artifact;
  save(state, f);
  return job;
}

const byStatus = (...statuses) => load().jobs.filter((j) => statuses.includes(j.status));
const next = () => byStatus('found')[0] || null;
const totalRewardSol = () => load().jobs.filter((j) => j.status === 'paid').reduce((n, j) => n + (j.rewardSol || 0), 0);

module.exports = { add, move, load, save, byStatus, next, totalRewardSol, ORDER, file };
