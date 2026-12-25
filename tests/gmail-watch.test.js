'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');

const gate = require('../approval-gate');
const scope = require('../gmail-watch/scope');
const extract = require('../gmail-watch/extract');
const notify = require('../gmail-watch/notify');
const watch = require('../gmail-watch/watch');
const password = require('../gmail-watch/password');
const oauth = require('../routes/oauth-nonce');

const DATA = path.join(__dirname, '..', 'data');
const clean = () => {
  for (const f of ['security.json', 'gmail-watch.json']) {
    try { fs.unlinkSync(path.join(DATA, f)); } catch { /* absent is fine */ }
  }
};

test.beforeEach(clean);
test.afterEach(clean);

// ── classification ────────────────────────────────────────────
test('a google security sender is security, a newsletter is routine', () => {
  const sec = scope.classify({ fromEmail: 'no-reply@accounts.google.com', subject: 'Security alert' });
  assert.equal(sec.kind, 'security');
  const noise = scope.classify({ fromEmail: 'news@shop.example', subject: 'Weekend deals' });
  assert.equal(noise.kind, 'routine');
});

test('a sign-in subject counts even from an unfamiliar sender', () => {
  const r = scope.classify({ fromEmail: 'alerts@somewhere.example', subject: 'New sign-in on Chrome' });
  assert.equal(r.kind, 'security');
});

// ── extraction ────────────────────────────────────────────────
test('a G- code comes out of an html body', () => {
  const body = '<p>Your code is</p><h1>G-482913</h1><p>Do not share it.</p>';
  assert.deepEqual(extract.extractCode('Gmail: 2-Step Verification', body), { code: 'G-482913', kind: 'prefixed' });
});

test('a bare six-digit code comes out of a plain body', () => {
  assert.equal(extract.extractCode('', 'Your verification code is 204815. It expires soon.').code, '204815');
});

test('a reference number far down the body does not beat the code near the top', () => {
  const body = 'Code 771204\n' + 'x'.repeat(700) + ' order 99348211';
  assert.equal(extract.extractCode('', body).code, '771204');
});

test('a split code is rejoined', () => {
  assert.equal(extract.extractCode('', 'your code: 123 456').code, '123456');
});

test('no digits means no code', () => {
  assert.equal(extract.extractCode('Security alert', 'a new device signed in'), null);
});

// ── the block ──────────────���─────────────────────────────────
test('the block carries the code and all three reply words', () => {
  const id = 'ab12cd34ef';
  const text = notify.block({ id, code: 'G-482913', subject: 'Security alert', sender: 'no-reply@accounts.google.com', at: new Date().toISOString() });
  assert.match(text, /G-482913/);
  assert.match(text, new RegExp(`lock ${id}`));
  assert.match(text, new RegExp(`change ${id}`));
  assert.match(text, new RegExp(`ignore ${id}`));
  assert.match(text, /wasn't you/);
});

// ── one message id, one text ──────────────────────────────────
const fakeGmail = (msgs) => ({
  getInbox: async () => ({ unread: msgs.length, messages: msgs }),
  getMessageBody: async (_u, id) => ({ id, body: msgs.find((m) => m.id === id).body }),
});

const SEC_MSG = {
  id: 'm1',
  from: 'Google',
  fromEmail: 'no-reply@accounts.google.com',
  subject: 'Gmail: 2-Step Verification',
  snippet: '',
  body: 'Your verification code is G-482913',
};

test('two polls of the same message text exactly once', async () => {
  const gmail = fakeGmail([SEC_MSG]);
  const first = await watch.scan({ gmail, gate, userKey: 'owner' });
  const second = await watch.scan({ gmail, gate, userKey: 'owner' });
  assert.equal(first.told.length, 1);
  assert.equal(second.told.length, 0);
  assert.equal(gate.pendingSecurity().length, 1);
});

test('a routine mail produces nothing and is remembered', async () => {
  const gmail = fakeGmail([{ id: 'n1', from: 'Shop', fromEmail: 'news@shop.example', subject: 'Weekend deals', snippet: '' }]);
  const out = await watch.scan({ gmail, gate, userKey: 'owner' });
  assert.equal(out.told.length, 0);
  assert.equal(watch.state().seen, 1);
});

// ── vocabulary separation ─────────────────────────────────────
test('the three gate vocabularies do not parse each other', () => {
  // a live security record is what gives the id meaning
  const rec = gate.requestSecurity({ messageId: 'mv1', code: 'G-1', subject: 'Security alert' });
  const id = rec.id;
  assert.equal(gate.parseSecurity(`call ${id}`), null, 'call is not a security word');
  assert.equal(gate.parseSecurity(`lock ${id}`).choice, 'lock');
  assert.equal(gate.parseSecurity(`yes ${id}`), null, 'yes belongs to the face watcher');
  assert.equal(gate.parseChoice(`lock ${id}`), null, 'lock is not a lead word');
  assert.equal(gate.parseChoice(`call ${id}`).choice, 'call');
  assert.equal(gate.parseWatch(`lock ${id}`), null);
  assert.equal(gate.parseWatch(`yes ${id}`).choice, 'yes');
});

test('a security word with no live record is not claimed', () => {
  assert.equal(gate.parseSecurity('lock ab12cd34'), null);
});

// ── password ──────────���───────────────────────────────────────
test('a short password is refused before any browser runs', () => {
  const r = password.check('abc123');
  assert.equal(r.ok, false);
  assert.match(r.why, /too short/);
});

test('a password with two classes is refused', () => {
  assert.equal(password.check('lowercaseonly').ok, false);
});

test('a long mixed password passes', () => {
  assert.equal(password.check('Rithik-Tries-2026x').ok, true);
});

test('the current password is refused as the new one', () => {
  const pw = 'Rithik-Tries-2026x';
  assert.match(password.check(pw, { previous: pw }).why, /same as the current/);
});

// ── oauth nonce ───────���───────────────────────────────────────
test('a nonce spends once and a spent one cannot exchange twice', () => {
  const n = oauth.mint('owner', 'https://x');
  assert.equal(oauth.spend(n).userKey, 'owner');
  assert.equal(oauth.spend(n), null);
});

test('a forged nonce is refused', () => {
  assert.equal(oauth.spend('deadbeef'), null);
});
