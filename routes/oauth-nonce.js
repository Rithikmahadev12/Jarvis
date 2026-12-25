"use strict";
/**
 * routes/oauth-nonce.js — the single-use state token, on its own so it can be
 * tested without pulling express in.
 *
 * In memory on purpose: a nonce that survives a restart is a nonce that can be
 * replayed after one. Ten minutes, spent before the code is exchanged, so a
 * refresh of the callback page cannot exchange twice.
 */

const crypto = require("crypto");

const TTL_MS = 10 * 60 * 1000;
const store = new Map();

function mint(userKey, host) {
  const nonce = crypto.randomBytes(16).toString("hex");
  store.set(nonce, { userKey, host, at: Date.now() });
  for (const [k, v] of store) if (Date.now() - v.at > TTL_MS) store.delete(k);
  return nonce;
}

/** → { userKey, host } once, then null forever. */
function spend(nonce) {
  const rec = store.get(nonce);
  if (!rec) return null;
  store.delete(nonce);
  if (Date.now() - rec.at > TTL_MS) return null;
  return rec;
}

const size = () => store.size;
const clear = () => store.clear();

module.exports = { mint, spend, size, clear, TTL_MS };
