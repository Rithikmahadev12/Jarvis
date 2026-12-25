'use strict';
/**
 * initiative/index.js — the owner-facing surface.
 *
 *   initiative.handleReply(text)   "do ab12" / "skip ab12"
 *   initiative.start({ send, ctx }) start the loop
 *   initiative.run(id)             execute an approved idea
 *
 * "do"/"skip" were picked over "yes" deliberately: a stray yes from the Gmail
 * security gate or the face watcher must never launch a code change.
 */

const gate = require('../approval-gate');
const loop = require('./loop');
const execute = require('./execute');
const state = require('./state');
const publish = require('./propose');

let send = null;

const setSender = (fn) => { send = fn; };

async function handleReply(text) {
  const cmd = gate.parseIdea(text);
  if (!cmd) return null;

  const ids = cmd.all ? gate.pendingIdeas().map((r) => r.id) : cmd.ids;
  if (!ids.length) return null;

  const lines = [];
  const kick = [];

  for (const id of ids) {
    const rec = gate.getIdea(id);
    if (!rec) { lines.push(`No idea under ${id}.`); continue; }
    if (rec.status !== 'pending') { lines.push(`"${rec.title}" was already ${rec.chosen}.`); continue; }

    if (cmd.choice === 'skip') {
      gate.decideIdea({ id, choice: 'skip' });
      state.outcome(id, 'skipped');
      lines.push(`Dropped: ${rec.title}. Ledger noted, I won't bring it back.`);
      continue;
    }

    gate.decideIdea({ id, choice: 'do' });
    kick.push(id);
    lines.push(`On it: ${rec.title}. Guards first, then it ships.`);
  }

  const reply = lines.join('\n');
  if (send) { try { await send(reply); } catch { /* loss is not fatal */ } }

  // Kick the approved ones off the reply path so chat stays responsive.
  for (const id of kick) execute.run(id, { send }).catch(() => {});

  return reply;
}

function start({ everyMs, ctx, sender } = {}) {
  if (ctx) loop.setContext(ctx);
  return loop.start({ everyMs, sender: sender || send });
}

const stop = () => loop.stop();
const run = (id) => execute.run(id, { send });
const status = () => ({ today: state.countToday(), max: state.MAX_PER_DAY, pending: gate.pendingIdeas().length, earned: state.earned() });

module.exports = { setSender, handleReply, start, stop, run, status, state, loop, execute, propose: publish.propose };
