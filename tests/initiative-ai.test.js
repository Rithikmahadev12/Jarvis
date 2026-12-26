'use strict';
const test = require('node:test');
const assert = require('node:assert');
const brain = require('../initiative/brain');

test('an AI reply becomes an idea with no code targets', async () => {
  const chat = async () => ({ content: 'Sure: {"title":"Fix docs bounties","why":"free","firstStep":"search"}' });
  const idea = await brain.think({ chat });
  assert.strictEqual(idea.title, 'Fix docs bounties');
  assert.deepStrictEqual(idea.targets, []);
});

test('a reply with no idea is an error, not a silent blank', async () => {
  await assert.rejects(brain.think({ chat: async () => ({ content: 'no' }) }));
});

test('it can pick an earning job, and only an approved one', async () => {
  const pick = async () => ({ content: '{"workflow":"earn-cycle.yml","why":"nothing else to do"}' });
  assert.strictEqual((await brain.think({ chat: pick })).key, 'workflow:earn-cycle.yml');
  await assert.rejects(brain.runWorkflow('outreach-run.yml'));
});
