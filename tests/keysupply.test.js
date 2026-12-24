'use strict';
/**
 * tests/keysupply.test.js — offline, fixture-driven.
 *
 * Proves, without a network or a browser:
 *   the Gmail alias types are the ones asked for
 *   activation pins the session and the code is pulled out of the mailbox
 *   .env is replaced in place, backed up, never duplicated, other keys intact
 *   a stubbed 402 fires ONE resupply and ONE owner message carrying the new key
 *   a burnt budget does not spin
 */
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');

const { Mailbox, GMAIL_TYPES, CaptchaError } = require('../keysupply/mailbox');
const envWrite = require('../keysupply/env-write');
const registry = require('../keysupply/registry');
const ks = require('../keysupply');

function res(body, { status = 200, cookies = [] } = {}) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { getSetCookie: () => cookies },
    text: async () => (typeof body === 'string' ? body : JSON.stringify(body)),
  };
}

function fakeFetch(handler) {
  const calls = [];
  const fn = async (url, init = {}) => {
    calls.push({ url, init, body: init.body ? JSON.parse(init.body) : null });
    return handler(url, init, calls.length);
  };
  fn.calls = calls;
  return fn;
}

test('asks mailticking for the Gmail alias types, not throwaway domains', async () => {
  const f = fakeFetch((url) => {
    if (url.endsWith('/get-mailbox')) {
      return res({ emails: [
        { email: 'abc+smith@gmail.com' },
        { email: 'rn42@swagpapa.com' },
        { email: 'a.b.c@gmail.com' },
      ] }, { cookies: ['active_mailbox=abc@gmail.com; Path=/'] });
    }
    return res({ ok: true });
  });
  const mb = new Mailbox({ fetch: f, base: 'https://mt.test' });
  const got = await mb.resolve({ browserFallback: false });
  const create = f.calls.find((c) => c.url.endsWith('/get-mailbox'));
  assert.deepStrictEqual(create.body.types, GMAIL_TYPES);
  assert.deepStrictEqual(GMAIL_TYPES, [1, 2, 3]);
  assert.strictEqual(got.email, 'a.b.c@gmail.com', 'dot alias wins, throwaway domain dropped');
  assert.ok(f.calls.some((c) => c.url.endsWith('/activate-email')), 'alias activated');
  assert.strictEqual(mb._cookies.get('active_mailbox'), 'a.b.c@gmail.com');
});

test('429 becomes a captcha signal, not a plain failure', async () => {
  const f = fakeFetch(() => res('Just a moment...', { status: 429 }));
  const mb = new Mailbox({ fetch: f, base: 'https://mt.test' });
  await assert.rejects(() => mb.create(), (e) => e instanceof CaptchaError);
});

test('the code comes out of the inbox, skipping non-code mail', async () => {
  const f = fakeFetch((url) => {
    if (url.endsWith('/activate-email')) return res({ ok: true });
    return res({ emails: [
      { subject: 'Welcome', body: 'no numbers here but 2026' },
      { subject: 'Verify your email', body: 'Your code is 481920' },
    ] });
  });
  const mb = new Mailbox({ fetch: f, base: 'https://mt.test' });
  await mb.activate('a.b.c@gmail.com');
  const got = await mb.waitForCode({ timeoutMs: 2000, intervalMs: 50 });
  assert.strictEqual(got.code, '481920');
});

// ── env-write ──────────────────────────────────────────────────────────────

function envFixture() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ks-'));
  const file = path.join(dir, '.env');
  fs.writeFileSync(file, 'FOO=1\nBLAND_API_KEY=old_key\nGROQ_API_KEY=g\nBAR=2\n');
  return file;
}

test('env is replaced in place: one copy, backup kept, other keys intact', () => {
  const file = envFixture();
  const r = envWrite.setKey('BLAND_API_KEY', 'new_key', { file });
  const after = fs.readFileSync(file, 'utf8');
  assert.strictEqual(r.changed, true);
  assert.strictEqual(r.previous, 'BLAND_API_KEY=old_key');
  assert.strictEqual((after.match(/^BLAND_API_KEY=/gm) || []).length, 1);
  assert.match(after, /^BLAND_API_KEY=new_key$/m);
  assert.match(after, /^FOO=1$/m);
  assert.match(after, /^BAR=2$/m);
  assert.match(fs.readFileSync(file + '.bak', 'utf8'), /BLAND_API_KEY=old_key/);
});

test('env appends once when the key is absent, never duplicating', () => {
  const file = envFixture();
  envWrite.setKey('NEW_KEY', 'x', { file });
  envWrite.setKey('NEW_KEY', 'y', { file });
  const after = fs.readFileSync(file, 'utf8');
  assert.strictEqual((after.match(/^NEW_KEY=/gm) || []).length, 1);
  assert.match(after, /^NEW_KEY=y$/m);
});

// ── exhaustion → resupply → one message ───────────────────────────────────

test('a 402 refills exactly once and texts one key, not a thread', async () => {
  registry.resetBudget();
  const file = envFixture();
  const messages = [];
  ks.setNotifier(async (t) => messages.push(t));

  const drv = {
    async open() { return { page: 1 }; },
    async fill() { return true; },
    async submit() { return true; },
    async fillCode() { return true; },
    async goto() {},
    async scrape() { return 'gsk_' + 'a'.repeat(44); },
    async waitCode() { return '123456'; },
    async close() {},
  };
  const mailbox = {
    async resolve() { return { email: 'a.b.c@gmail.com', via: 'json', mailbox: { closeBrowser: async () => {} } }; },
  };
  registry.PROBES.groq = async () => true;

  const r = await ks.handleExhaustion('groq', { status: 401, body: 'Invalid API Key' }, { drv, mailbox, envFile: file, dryRun: true });
  assert.strictEqual(r.ok, true);
  assert.strictEqual(messages.length, 1);
  assert.match(messages[0], /gsk_/);
  assert.match(messages[0], /GROQ_API_KEY/);

  // Second identical event: budget for groq is 2, so one more is allowed, then the floor.
  await ks.handleExhaustion('groq', { status: 401, body: 'Invalid API Key' }, { drv, mailbox, envFile: file, dryRun: true });
  assert.strictEqual(registry.budgetLeft('groq'), 0);
  const before = messages.length;
  await ks.handleExhaustion('groq', { status: 401, body: 'Invalid API Key' }, { drv, mailbox, envFile: file, dryRun: true });
  assert.strictEqual(messages.length, before + 1, 'budget spent → one "do it yourself" note, no infinite loop');
  assert.match(messages[messages.length - 1], /out of refill attempts/);
});

test('a 500 is not exhaustion', async () => {
  registry.resetBudget();
  const r = await ks.handleExhaustion('bland', { status: 500, body: 'boom' }, {});
  assert.strictEqual(r.ok, false);
  assert.strictEqual(r.why, 'not exhaustion');
});
