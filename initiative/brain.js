'use strict';
/** Fresh ideas and next steps from Inferway, so nobody has to feed the loop. */
const inferway = require('../inferway-brain');

const ask = async (system, user, chat = inferway.chat) =>
  String((await chat([{ role: 'system', content: system }, { role: 'user', content: user }],
    { maxTokens: 1200, temperature: 0.9, timeoutMs: 90000 })).content || '');

async function think({ ctx = {}, past = [], chat } = {}) {
  const text = await ask(
    'You are Jarvis, looking for ways your owner can earn money. Think of ONE new, legal, honest idea that costs nothing to start. '
    + 'No spam, gambling, token trading or anything that deceives people. Do not promise earnings. '
    + 'Reply with only JSON: {"title": "...", "why": "...", "firstStep": "..."}',
    `Situation: ${JSON.stringify(ctx)}\nAlready suggested, do not repeat:\n${past.join('\n') || 'nothing'}`, chat);
  const j = JSON.parse((text.match(/\{[\s\S]*\}/) || ['null'])[0]);
  if (!j || !j.title) throw new Error('the AI did not return an idea');
  const why = `${String(j.why || '').slice(0, 300)} First step: ${String(j.firstStep || '').slice(0, 250)}`;
  return { key: 'ai', title: String(j.title).slice(0, 180), why, targets: [] };
}

const plan = (rec, chat) => ask(
  'The owner approved this idea. Write a short, concrete plan of at most 8 steps, saying which steps need him. '
  + 'Do not claim anything is already done.', `${rec.title}\n${rec.why}`, chat);

module.exports = { think, plan };
