'use strict';
/**
 * gmail-watch/rae.js — the bridge to reverse-api-engineer.
 *
 * RAE turns a recorded HAR into a typed client. It cannot invent an endpoint it
 * has never seen, so this module has two jobs: report whether a generated client
 * exists, and generate one from a HAR when the owner has recorded it.
 *
 * The HARs worth recording are exactly two: a session revoke and a password
 * change, both on myaccount.google.com, because those are the only two calls in
 * this feature that are not on the Gmail API.
 */

const fs = require('fs');
const path = require('path');

const OUT = path.join(__dirname, 'generated');
const CLIENT = path.join(OUT, 'myaccount.js');
const HARS = ['myaccount.har', 'password.har', 'lockout.har'];

function client() {
  try { if (!fs.existsSync(CLIENT)) return null; return require(CLIENT); }
  catch { return null; }
}

function missingHar() {
  return {
    ok: false,
    why: 'no HAR recorded for the myaccount endpoints',
    how: 'Sign in to myaccount.google.com in the browser once, record the device-activity sign-out and the password change into data/rae/myaccount.har, then run this again.',
    looked: HARS,
    client: CLIENT,
  };
}

/** Generate the client from a HAR, if one is on disk. */
async function generate({ harPath = null, name = 'myaccount' } = {}) {
  const found = harPath || HARS.map((h) => path.join(__dirname, '..', 'data', 'rae', h)).find((p) => fs.existsSync(p));
  if (!found) return missingHar();

  let rae;
  try { rae = require('../earn/rae'); } catch { return { ok: false, why: 'the reverse-api-engineer bridge is not loaded' }; }

  fs.mkdirSync(OUT, { recursive: true });
  const made = await rae.fromHar(found, { name, outDir: OUT });
  if (!made || !made.ok) return { ok: false, why: (made && made.why) || 'generation failed', har: found };
  return { ok: true, dir: made.dir, har: found, client: CLIENT };
}

/** Which route to use for the next action: generated client if present, else the browser. */
function route() {
  return client() ? 'client' : 'browser';
}

module.exports = { generate, client, route, missingHar, CLIENT, OUT };
