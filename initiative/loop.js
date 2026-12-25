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

const TICK_MS = Number(process.env.INITIATIVE_MS || 6 * 60 * 60 * 1000);

let timer = null;
let send = null;
let busy = null;
let ctxFn = null;

const setBusy = (fn) => { busy = fn; };
const setContext = (fn) => { ctxFn = fn; };
const setSender = (fn) => { send = fn; };

async function tick() {
  if (state.earned()) return { ok: false, why: 'already earned' };
  if (busy && busy()) return { ok: false, why: 'earn job in flight' };

  let ctx = {};
  try { ctx = ctxFn ? await ctxFn() : {}; } catch { ctx = {}; }

  return publish.propose({ ctx, send });
}

function start({ everyMs = TICK_MS, sender = null } = {}) {
  stop();
  if (sender) send = sender;
  timer = setInterval(() => { tick().catch(() => {}); }, everyMs);
  if (timer.unref) timer.unref();
  return { ok: true, everyMs };
}

function stop() { if (timer) clearInterval(timer); timer = null; }

module.exports = { tick, start, stop, setBusy, setContext, setSender, TICK_MS };
