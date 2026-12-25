'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');

const gate = require('../approval-gate');
const state = require('../initiative/state');
const ideas = require('../initiative/ideas');
const propose = require('../initiative/propose');
const execute = require('../initiative/execute');

const DATA = path.join(__dirname, '..', 'data');
const clean = () => {
  for (const f of ['initiative.json', 'idea-approvals.json', 'self-heal-log.json']) {
    try { fs.unlinkSync(path.join(DATA, f)); } catch { /* absent is fine */ }
  }
};
test.beforeEach(clean);
test.afterEach(clean);

// ── candidates ────────────────────────────────────────────────
test('candidates lean on real state, not a model', () => {
  const rich = ideas.candidates({ sol: 1, sold: true, bounties: 2 });
  assert.equal(rich.length, 2, 'a funded, selling, bounty-loaded bot gets only the two generic ideas');
  const poor = ideas.candidates({ sol: 0, sold: false, bounties: 0 });
  assert.ok(poor.length > rich.length);
});

test('every candidate carries at least one patch target', () => {
  for (const idea of ideas.candidates({})) {
    assert.ok(idea.targets.length > 0, `${idea.key} has no target`);
    assert.ok(idea.targets.every((t) => typeof t.relFilePath === 'string' && t.relFilePath.length));
  }
});

test('an idea already in the ledger is not picked again', () => {
  const first = ideas.candidates({})[0];
  state.record({ id: 'aaaaaaaaaa', title: first.title });
  const picked = ideas.pick({});
  assert.notEqual(picked.title, first.title);
});

// ── ceiling and one-at-a-time ─────────────────────────────────
test('a second idea will not go out while one is still pending', async () => {
  const a = await propose.propose({ ctx: {} });
  assert.equal(a.ok, true);
  const b = await propose.propose({ ctx: {} });
  assert.equal(b.ok, false);
  assert.match(b.why, /outstanding/);
});

test('the daily ceiling stops a fourth proposal', async () => {
  for (let i = 0; i < state.MAX_PER_DAY; i++) {
    const r = await propose.propose({ ctx: {} });
    assert.equal(r.ok, true, `proposal ${i + 1} should have gone out`);
    gate.decideIdea({ id: r.record.id, choice: 'skip' });
  }
  const over = await propose.propose({ ctx: {} });
  assert.equal(over.ok, false);
  assert.match(over.why, /ceiling/);
});

test('once anything has been earned the loop stands down', () => {
  state.markEarned();
  assert.equal(state.earned(), true);
});

// ── nothing runs without a recorded do ────────────────────────
const stubDeploy = (result) => ({ runSafeSelfHeal: async () => result });

test('execute refuses a record that is still pending', async () => {
  const r = await propose.propose({ ctx: {} });
  const out = await execute.run(r.record.id, { safeDeploy: stubDeploy({ success: true }) });
  assert.equal(out.ok, false);
  assert.match(out.why, /needs a "do"/);
});

test('execute refuses a record that was skipped', async () => {
  const r = await propose.propose({ ctx: {} });
  gate.decideIdea({ id: r.record.id, choice: 'skip' });
  const out = await execute.run(r.record.id, { safeDeploy: stubDeploy({ success: true }) });
  assert.equal(out.ok, false);
  assert.match(out.why, /already skip/);
});

// ── the guards are the only thing between an idea and main ────
test('a passing patch ships and the record is marked shipped', async () => {
  const r = await propose.propose({ ctx: {} });
  gate.decideIdea({ id: r.record.id, choice: 'do' });
  const out = await execute.run(r.record.id, { safeDeploy: stubDeploy({ success: true, ship: { pr: { number: 7 } } }) });
  assert.equal(out.ok, true);
  assert.equal(gate.getIdea(r.record.id).status, 'shipped');
  assert.equal(state.read().ideas.at(-1).outcome, 'shipped');
  assert.match(out.report, /through the guards and shipped/);
});

test('a patch that dies at the removal guard stops and says where', async () => {
  const r = await propose.propose({ ctx: {} });
  gate.decideIdea({ id: r.record.id, choice: 'do' });
  const out = await execute.run(r.record.id, {
    safeDeploy: stubDeploy({
      success: false,
      failedAt: 'staticFeatureGuard',
      reason: 'Fix appears to remove existing code: sendPreview',
      backup: { zipPath: 'data/self-heal-backups/backup-x.zip' },
    }),
  });
  assert.equal(out.ok, false);
  assert.equal(out.results[0].failedAt, 'staticFeatureGuard');
  assert.match(out.report, /stopped at staticFeatureGuard/);
  assert.match(out.report, /Main is untouched/);
  assert.match(out.report, /backup-x\.zip/);
  assert.equal(gate.getIdea(r.record.id).status, 'failed');
});

test('a throwing deploy is caught, not left to take the loop down', async () => {
  const r = await propose.propose({ ctx: {} });
  gate.decideIdea({ id: r.record.id, choice: 'do' });
  const out = await execute.run(r.record.id, {
    safeDeploy: { runSafeSelfHeal: async () => { throw new Error('git exploded'); } },
  });
  assert.equal(out.ok, false);
  assert.equal(out.results[0].reason, 'git exploded');
});

// ── vocabulary ────────────────────────────────────────────────
test('"do" and "skip" only claim live idea ids', () => {
  assert.equal(gate.parseIdea('do ab12cd34ef'), null, 'no live idea, so not ours');
});

test('a live idea is parseable and a lead skip falls through', async () => {
  const r = await propose.propose({ ctx: {} });
  const hit = gate.parseIdea(`do ${r.record.id}`);
  assert.equal(hit.choice, 'do');
  assert.deepEqual(hit.ids, [r.record.id]);
  // a lead id that is not a live idea is not claimed
  assert.equal(gate.parseIdea('skip 11223344'), null);
  // but a real lead still parses on its own gate
  assert.equal(gate.parseChoice('skip 11223344').choice, 'skip');
});

test('an idea record keeps what it needs to be rebuilt later', async () => {
  const r = await propose.propose({ ctx: {} });
  const rec = gate.getIdea(r.record.id);
  assert.ok(rec.title);
  assert.ok(rec.why);
  assert.ok(Array.isArray(rec.targets) && rec.targets.length);
});
