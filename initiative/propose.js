'use strict';
/**
 * initiative/propose.js — turn a candidate into a message, and a gate record.
 *
 * One idea outstanding at a time: while a record is still pending there is
 * nothing to propose, because two open questions is how a thread gets ignored.
 */

const crypto = require('crypto');
const gate = require('../approval-gate');
const state = require('./state');
const ideas = require('./ideas');

function message(rec) {
  const lines = [];
  lines.push('💡 I had an idea, sir. May I go ahead?');
  lines.push('');
  lines.push(`Idea: ${rec.title}`);
  if (rec.why) lines.push('', rec.why);
  if ((rec.targets || []).length) {
    lines.push('', `Touches: ${rec.targets.map((t) => t.relFilePath).join(', ')}`);
  }
  lines.push('');
  lines.push((rec.targets || []).length
    ? 'It goes through the guards before anything ships — syntax, no dropped exports, boots clean, else it stops and main is untouched.'
    : 'Nothing happens unless you say yes. On a yes I build it and send you the finished page.');
  lines.push('');
  lines.push(`"do ${rec.id}" goes ahead. "skip ${rec.id}" drops it and I'll think of another.`);
  return lines.join('\n');
}

/**
 * propose({ ctx, send })
 * → { ok, record, sent } or { ok:false, why }
 */
async function propose({ ctx = {}, send = null, think = null } = {}) {
  if (gate.pendingIdeas().length) return { ok: false, why: 'one idea already outstanding' };
  if (state.atCeiling()) return { ok: false, why: 'daily ceiling' };

  const idea = think
    ? await think({ ctx, past: state.read().ideas.slice(-30).map((i) => i.title) })
    : ideas.pick(ctx);
  if (idea && think && !String(idea.key).startsWith('workflow:') && state.alreadyTried(idea.title)) return { ok: false, why: 'the AI repeated an old idea' };
  if (!idea) return { ok: false, why: 'nothing untried left' };

  const id = crypto.randomBytes(5).toString('hex');
  const rec = gate.requestIdea({
    id,
    title: idea.title,
    why: idea.why,
    targets: idea.targets || [],
    key: idea.key,
  });

  if (rec && rec.ok) {
    state.record({ id: rec.id, title: idea.title, why: idea.why, targets: idea.targets });
    if (send) { try { await send(message(rec.request)); } catch { /* loss is not fatal */ } }
  }

  return rec && rec.ok
    ? { ok: true, record: rec.request, sent: Boolean(send) }
    : { ok: false, why: (rec && rec.reason) || 'gate refused' };
}

module.exports = { propose, message };
