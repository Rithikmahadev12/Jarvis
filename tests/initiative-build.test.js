'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const brain = require('../initiative/brain');

test('an approved idea becomes a saved page with scripts blocked', async () => {
  const chat = async () => ({ content: '```html\n<!doctype html><html lang="en"><head><title>x</title></head><body>hi</body></html>\n```' });
  const html = await brain.build({ title: 't', why: 'w' }, chat);
  assert.match(html, /<head><meta charset="utf-8">.*default-src 'none'/);
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'idea-'));
  process.env.PUBLIC_BASE_URL = 'https://example.test/';
  assert.strictEqual(brain.save('ab12', html, dir), 'https://example.test/sites/idea-ab12/');
  assert.strictEqual(fs.readFileSync(path.join(dir, 'idea-ab12', 'index.html'), 'utf8'), html);
});

test('a reply with no page is an error, not a success', async () => {
  await assert.rejects(brain.build({ title: 't', why: 'w' }, async () => ({ content: 'sure!' })));
});
