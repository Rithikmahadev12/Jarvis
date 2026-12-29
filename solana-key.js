"use strict";
// the owner's solana key. order: SOLANA_SECRET_KEY env, then the sealed
// copy in the bucket, then (only if the bucket says "not there") a new one.
// the key is never written to data/, because data/ is synced unencrypted.
const fs = require("fs");
const path = require("path");
const crypto = require("crypto");
const Persistence = require("./persistence");
const SolanaWallet = require("./solana-wallet");
const { base58Encode, base58Decode } = require("./earn/wallet");

// not ".enc", so wallet-setup's restoreKeys() never copies it to disk
const NAME = "jarvis-solana.sealed";
const HISTORY = path.join(__dirname, "data", "wallet-history.json");
const LEGACY = path.join(__dirname, "data", "wallet-config.json");

let _key = null;
let _pending = null;

function fromSeed(seed) {
  const der = Buffer.concat([Buffer.from("302e020100300506032b657004220420", "hex"), seed]);
  const priv = crypto.createPrivateKey({ key: der, format: "der", type: "pkcs8" });
  const pub = crypto.createPublicKey(priv).export({ type: "spki", format: "der" }).subarray(-32);
  const secret = Buffer.concat([seed, pub]); // 64 bytes, what phantom imports
  return { address: base58Encode(pub), secretArray: [...secret], secretBase58: base58Encode(secret) };
}

function parseSecret(str) {
  const b = base58Decode(String(str).trim());
  if (b.length !== 64) throw new Error("SOLANA_SECRET_KEY must be a 64-byte base58 private key.");
  const k = fromSeed(b.subarray(0, 32));
  if (!Buffer.from(k.secretArray).equals(b)) throw new Error("SOLANA_SECRET_KEY halves don't match.");
  return k;
}

function readJson(file, fallback) {
  try { return JSON.parse(fs.readFileSync(file, "utf8")); }
  catch (e) { if (e.code === "ENOENT") return fallback; throw e; }
}

function pointAt(address) {
  const old = [SolanaWallet.getAddress(), readJson(LEGACY, {}).address]
    .filter((a) => a && a !== address);
  fs.mkdirSync(path.dirname(HISTORY), { recursive: true });
  if (old.length) {
    const hist = readJson(HISTORY, []);
    for (const a of old) if (!hist.some((h) => h.address === a)) hist.push({ address: a, retiredAt: new Date().toISOString() });
    fs.writeFileSync(HISTORY, JSON.stringify(hist, null, 2));
  }
  const linked = SolanaWallet.setOwnerWallet(address);
  if (linked.error) throw new Error(linked.error);
  fs.writeFileSync(LEGACY, JSON.stringify({ address, createdAt: new Date().toISOString() }, null, 2));
}

// writes the key, reads it back, and only then trusts it
async function store(k, name = NAME) {
  await Persistence.putSealed(name, Buffer.from(k.secretBase58));
  const back = await Persistence.getSealed(name);
  if (!back || back.toString() !== k.secretBase58) throw new Error("The bucket did not return the key just written. Nothing was changed.");
}

async function resolve(create) {
  if (process.env.SOLANA_SECRET_KEY) return parseSecret(process.env.SOLANA_SECRET_KEY);
  const sealed = await Persistence.getSealed(NAME); // throws on any error except "not found"
  if (sealed) return parseSecret(sealed.toString());
  if (!create) return null;
  const k = fromSeed(crypto.randomBytes(32));
  await store(k);
  return k;
}

async function load({ create = false } = {}) {
  if (_key) return _key;
  if (_pending) await _pending.catch(() => {});
  if (_key) return _key;
  _pending = resolve(create);
  try {
    const k = await _pending;
    if (k) { pointAt(k.address); _key = k; }
    return k;
  } finally { _pending = null; }
}

const current = () => _key;

async function rotate() {
  if (process.env.SOLANA_SECRET_KEY) throw new Error("SOLANA_SECRET_KEY is set, so it wins. Remove it before rotating.");
  const old = await load();
  if (old) await store(old, `jarvis-solana-retired-${old.address}.sealed`);
  const k = fromSeed(crypto.randomBytes(32));
  await store(k);
  pointAt(k.address);
  _key = k;
  return k;
}

// returns null when the text isn't a wallet command. owner check is the caller's job.
async function handleCommand(text, send) {
  const m = String(text || "").trim().toLowerCase().match(/^wallet (address|key|rotate confirm|rotate)$/);
  if (!m) return null;
  if (process.env.WALLET_WHATSAPP !== "1") return "Wallet commands over WhatsApp are off. Set WALLET_WHATSAPP=1 on the server once your leaked keys are replaced.";
  if (m[1] === "rotate") return "That makes a new wallet. Move any funds first, then send: wallet rotate confirm";
  try {
    const k = m[1] === "rotate confirm" ? await rotate() : await load({ create: true });
    if (m[1] !== "key") return `Wallet address:\n${k.address}`;
    await send(`Private key for ${k.address}. Import it into Phantom, then delete this chat message. Anyone who has it can take the funds. The key is the next message.`);
    return k.secretBase58; // alone, so long-press copies only the key
  } catch (e) {
    console.warn("[SOLANA-KEY]", e.message);
    return `Wallet command failed: ${e.message}`;
  }
}

module.exports = { load, current, rotate, handleCommand, parseSecret };
