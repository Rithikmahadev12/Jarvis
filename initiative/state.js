'use strict';
/**
 * initiative/state.js — the ledger.
 *
 * Every idea that was ever formed goes here with what happened to it, because
 * the two failure modes of an idea loop are repeating itself and forgetting a
 * rejection. The same file also carries the ceiling counters, so one file
 * answers both "have we already suggested this" and "how many today".
 */

const fs = require('fs');
const path = require('path');

const STORE = path.join(__dirname, '..', 'data', 'initiative.json');
const KEEP = 200;
const MAX_PER_DAY = Number(process.env.INITIATIVE_MAX_PER_DAY || 3);

const today = () => new Date().toISOString().slice(0, 10);

function read() {
  try {
    const s = JSON.parse(fs.readFileSync(STORE, 'utf8'));
    return { ideas: Array.isArray(s.ideas) ? s.ideas : [], day: s.day || '', proposed: Number(s.proposed || 0), earnedAt: s.earnedAt || '' };
  } catch { return { ideas: [], day: '', proposed: 0, earnedAt: '' }; }
}

function write(s) {
  fs.mkdirSync(path.dirname(STORE), { recursive: true });
  try {
    s.ideas = s.ideas.slice(-KEEP);
    fs.writeFileSync(STORE, JSON.stringify(s, null, 2));
  } catch { /* non-fatal */ }
}

function roll(s) {
  const d = today();
  if (s.day !== d) { s.day = d; s.proposed = 0; }
  return s;
}

const strip = (t) => String(t || '').toLowerCase().replace(/\s+/g, ' ').trim().slice(0, 200);

/** Was this idea (or one worded almost the same) already put to him? */
function alreadyTried(title) {
  const t = strip(title);
  if (!t) return false;
  return read().ideas.some((i) => strip(i.title) === t);
}

function record(idea) {
  const s = roll(read());
  const row = {
    id: idea.id,
    title: String(idea.title || '').slice(0, 200),
    why: String(idea.why || '').slice(0, 600),
    targets: idea.targets || [],
    proposedAt: new Date().toISOString(),
    outcome: 'proposed',
    detail: '',
  };
  s.ideas.push(row);
  s.proposed++;
  write(s);
  return row;
}

function outcome(id, verdict, detail = '') {
  const s = read();
  const row = s.ideas.find((i) => i.id === id);
  if (!row) return false;
  row.outcome = verdict;
  row.detail = String(detail || '').slice(0, 800);
  row.decidedAt = new Date().toISOString();
  write(s);
  return true;
}

function markEarned(at = new Date().toISOString()) {
  const s = read();
  s.earnedAt = at;
  write(s);
  return s.earnedAt;
}

const last = () => read().ideas.slice(-1)[0] || null;
const countToday = () => roll(read()).proposed;
const atCeiling = () => countToday() >= MAX_PER_DAY;
const earned = () => Boolean(read().earnedAt);

module.exports = { read, record, outcome, alreadyTried, last, countToday, atCeiling, earned, markEarned, MAX_PER_DAY, STORE };
