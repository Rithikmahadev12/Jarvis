'use strict';
/**
 * earn/wallet.js — the Solana receive wallet.
 *
 * Only ever needs to RECEIVE, so the secret key is ed25519 PKCS8 on disk at
 * 0600 and the public key (base58) is all anything public sees. No signing
 * library: node's own crypto does ed25519.
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const ALPHABET = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz';

function base58Encode(buf) {
  const bytes = Buffer.from(buf);
  if (!bytes.length) return '';
  let zeros = 0;
  while (zeros < bytes.length && bytes[zeros] === 0) zeros++;
  const digits = [0];
  for (let i = zeros; i < bytes.length; i++) {
    let carry = bytes[i];
    for (let j = 0; j < digits.length; j++) {
      carry += digits[j] << 8;
      digits[j] = carry % 58;
      carry = (carry / 58) | 0;
    }
    while (carry) { digits.push(carry % 58); carry = (carry / 58) | 0; }
  }
  while (digits.length && digits[digits.length - 1] === 0) digits.pop();
  let out = '1'.repeat(zeros);
  for (let i = digits.length - 1; i >= 0; i--) out += ALPHABET[digits[i]];
  return out;
}

function base58Decode(str) {
  const s = String(str);
  let zeros = 0;
  while (zeros < s.length && s[zeros] === '1') zeros++;
  const bytes = [0];
  for (let i = zeros; i < s.length; i++) {
    const val = ALPHABET.indexOf(s[i]);
    if (val < 0) throw new Error('bad base58 char: ' + s[i]);
    let carry = val;
    for (let j = 0; j < bytes.length; j++) {
      carry += bytes[j] * 58;
      bytes[j] = carry & 0xff;
      carry >>= 8;
    }
    while (carry) { bytes.push(carry & 0xff); carry >>= 8; }
  }
  const out = Buffer.alloc(zeros + bytes.length);
  for (let i = 0; i < bytes.length; i++) out[out.length - 1 - i] = bytes[i];
  return out;
}

const keyFile = (p) => path.resolve(p || process.env.SOLANA_KEY_FILE || path.join(process.env.JARVIS_ROOT || process.cwd(), 'data', 'solana.json'));

/** Create the wallet if absent. Returns { address, created }. */
// the owner wallet from ../solana-key.js wins when it is loaded
const owner = () => require('../solana-key').current();

function ensure(p) {
  if (!p && owner()) return { address: owner().address, created: false };
  const file = keyFile(p);
  if (fs.existsSync(file)) return { address: address(file), created: false };
  const { publicKey, privateKey } = crypto.generateKeyPairSync('ed25519');
  const pub = publicKey.export({ type: 'spki', format: 'der' }).subarray(-32);
  const sec = privateKey.export({ type: 'pkcs8', format: 'der' }).subarray(-32);
  const address58 = base58Encode(pub);
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify({
    address: address58,
    secretKeyBase58: base58Encode(sec),
    createdAt: new Date().toISOString(),
  }, null, 2), { mode: 0o600 });
  return { address: address58, created: true };
}

function address(p) {
  if (!p && owner()) return owner().address;
  const j = JSON.parse(fs.readFileSync(keyFile(p), 'utf8'));
  if (!j.address) throw new Error('wallet file has no address');
  return j.address;
}

/** Validate a base58 32-byte address, no network call (used by tests). */
function isAddress(s) {
  try { return base58Decode(s).length === 32; } catch { return false; }
}

module.exports = { base58Encode, base58Decode, ensure, address, isAddress, keyFile };
