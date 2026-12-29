"use strict";
// fake bucket in memory, temp copy of the config writes. no network.
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const Persistence = require("../persistence");
const SolanaWallet = require("../solana-wallet");

const bucket = new Map();
let broken = false;
Persistence.getSealed = async (n) => { if (broken) throw new Error("bucket down"); return bucket.get(n) || null; };
Persistence.putSealed = async (n, b) => { if (broken) throw new Error("bucket down"); bucket.set(n, Buffer.from(b)); };
SolanaWallet.setOwnerWallet = () => ({ success: true });
const write = fs.writeFileSync;
fs.writeFileSync = (f, ...a) => (/wallet-(config|history)\.json$/.test(String(f)) ? undefined : write(f, ...a));

const Key = require("../solana-key");

test("off by default", async () => {
  delete process.env.WALLET_WHATSAPP;
  assert.match(await Key.handleCommand("wallet key"), /are off/);
  assert.strictEqual(bucket.size, 0);
  assert.strictEqual(await Key.handleCommand("what's my address"), null);
});

test("a bucket error never creates a wallet", async () => {
  process.env.WALLET_WHATSAPP = "1";
  broken = true;
  assert.match(await Key.handleCommand("wallet address"), /failed: bucket down/);
  broken = false;
  assert.strictEqual(bucket.size, 0);
});

test("creates once, exports an importable key, rotates and keeps the old one", async () => {
  const [a, b] = await Promise.all([Key.load({ create: true }), Key.load({ create: true })]);
  assert.strictEqual(a.address, b.address);
  assert.strictEqual(bucket.size, 1);
  assert.strictEqual(Key.parseSecret(a.secretBase58).address, a.address);
  const sent = [];
  assert.strictEqual(await Key.handleCommand("Wallet Key", async (m) => sent.push(m)), a.secretBase58);
  assert.ok(!sent[0].includes(a.secretBase58));
  assert.match(await Key.handleCommand("wallet rotate"), /confirm/);
  const c = await Key.rotate();
  assert.notStrictEqual(c.address, a.address);
  assert.ok(bucket.has(`jarvis-solana-retired-${a.address}.sealed`));
});
