'use strict';
/**
 * initiative/loop.js — the tick.
 *
 * Conditional on three things, all of which have to be true:
 *   - nothing earned yet (once money lands, the loop stands down)
 *   - no idea already waiting on him
 *   - under the daily ceiling
 *
 * It also stands back when earn/ has a job in flight, because proposing a new
 * idea while a bounty is building is noise on top of an answer that is already
 * coming.
 */

const publish = require('./propose');
const state = require('./state');
const gate = require('../approval-gate');
const brain = require('./brain');

const TICK_MS = Number(process.env.INITIATIVE_MS || 6 * 60 * 60 * 1000);

let timer = null;
let first = null;
let send = null;
let busy = null;
let ctxFn = null;

const setBusy = (fn) => { busy = fn; };
const setContext = (fn) => { ctxFn = fn; };
const setSender = (fn) => { send = fn; };

const STALE_MS = 24 * 60 * 60 * 1000;

async function tick({ think = null } = {}) {
  if (think) {
    for (const r of gate.pendingIdeas()) {          // unanswered for a day: drop it and move on
      if (Date.now() - Date.parse(r.createdAt) < STALE_MS) continue;
      gate.decideIdea({ id: r.id, choice: 'skip' });
      state.outcome(r.id, 'skipped', 'no answer');
    }
  } else if (state.earned()) return { ok: false, why: 'already earned' };
  if (busy && busy()) return { ok: false, why: 'earn job in flight' };

  let ctx = {};
  try { ctx = ctxFn ? await ctxFn() : {}; } catch { ctx = {}; }

  return publish.propose({ ctx, send, think });
}

function start({ everyMs = TICK_MS, sender = null } = {}) {
  stop();
  if (sender) send = sender;
  const run = () => {                              // at most one unprompted text a day
    const prev = state.last();
    if (prev && Date.now() - Date.parse(prev.proposedAt) < STALE_MS) return;
    tick({ think: brain.think })
    .then((r) => console.log(`[INITIATIVE] ${r.ok ? 'sent an idea' : r.why}`))
    .catch((e) => console.warn(`[INITIATIVE] ${e.message}`));
  };
  timer = setInterval(run, everyMs);
  if (timer.unref) timer.unref();
  first = setTimeout(run, 2 * 60 * 1000);           // shortly after the server starts
  if (first.unref) first.unref();
  return { ok: true, everyMs };
}

function stop() { if (timer) clearInterval(timer); clearTimeout(first); timer = null; }

module.exports = { tick, start, stop, setBusy, setContext, setSender, TICK_MS };
