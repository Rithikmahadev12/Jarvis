'use strict';
const test = require('node:test');
const assert = require('node:assert');
const scout = require('../revamp-scout');

test("chrome's saved-page label is never taken as a business email", () => {
  const junk = 'frame-635A80ADD52374DD143F35670C4B32D4@mhtml.blink';
  const html = `<a href="mailto:${junk}">x</a><p>${junk}</p>`;
  assert.strictEqual(scout.extractContact(html).email, '');
  assert.strictEqual(scout.extractContact(html + '<p>info@joesplumbing.com</p>').email, 'info@joesplumbing.com');
});
