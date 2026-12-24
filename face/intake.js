"use strict";
/**
 * face/intake.js — get a picture in, once, from any surface.
 *
 * WhatsApp media, an attach on the exe, a screen grab and a ride frame all
 * land here and come out the same shape: base64, mime, hash, stored path.
 *
 * The hash is the dedupe key. WhatsApp redelivers, the exe screenshots the
 * same window twice, ride streams the same frame for a second — none of that
 * should cost a second vision call.
 */

const crypto = require("crypto");
const fs     = require("fs");
const path   = require("path");

const DATA = path.join(__dirname, "..", "data");
const DIR  = path.join(DATA, "face");
const SEEN = path.join(DIR, "seen.json");

// A training photo is allowed to be big; a streamed frame is not.
const MAX_BYTES  = Number(process.env.FACE_MAX_BYTES) || 6 * 1024 * 1024;
const KEEP_HASHES = 400;

const MAGIC = [
  { mime: "image/jpeg", ext: "jpg",  head: (b) => b[0] === 0xff && b[1] === 0xd8 },
  { mime: "image/png",  ext: "png",  head: (b) => b[0] === 0x89 && b[1] === 0x50 && b[2] === 0x4e },
  { mime: "image/webp", ext: "webp", head: (b) => b.slice(0, 4).toString("ascii") === "RIFF" && b.slice(8, 12).toString("ascii") === "WEBP" },
];

function readSeen() {
  try { return JSON.parse(fs.readFileSync(SEEN, "utf8")); } catch { return []; }
}
function writeSeen(list) {
  fs.mkdirSync(DIR, { recursive: true });
  try { fs.writeFileSync(SEEN, JSON.stringify(list.slice(-KEEP_HASHES), null, 2)); } catch { /* non-fatal */ }
}

/** "data:image/jpeg;base64,xxxx" → { mime, buf } / null. */
function decode(input) {
  if (Buffer.isBuffer(input)) return { buf: input, mime: "" };
  const s = String(input == null ? "" : input);
  if (!s) return null;
  const m = s.match(/^data:([\w/+.-]+);base64,(.*)$/s);
  if (m) return { buf: Buffer.from(m[2], "base64"), mime: m[1].toLowerCase() };
  // Bare base64. Sizes below catch junk; the magic check catches the rest.
  if (/^[A-Za-z0-9+/=\s]+$/.test(s) && s.length > 256) return { buf: Buffer.from(s, "base64"), mime: "" };
  return null;
}

/**
 * accept({ image, source, note })
 * → { ok, id, hash, mime, ext, base64, bytes, dup, path } or { ok:false, reason }.
 * A duplicate is still ok and still carries the bytes — the caller decides
 * whether to skip the work.
 */
function accept(input = {}) {
  const decoded = decode(input.image != null ? input.image : input.base64);
  if (!decoded) return { ok: false, reason: "not an image payload" };
  if (!decoded.buf.length) return { ok: false, reason: "empty image" };
  if (decoded.buf.length > MAX_BYTES) {
    return { ok: false, reason: `too large: ${Math.round(decoded.buf.length / 1048576)}MB over ${Math.round(MAX_BYTES / 1048576)}MB` };
  }

  const kind = MAGIC.find((k) => k.head(decoded.buf));
  if (!kind) return { ok: false, reason: "not JPEG, PNG or WebP" };

  const hash = crypto.createHash("sha256").update(decoded.buf).digest("hex").slice(0, 32);
  const id   = crypto.randomBytes(5).toString("hex");
  const file = path.join(DIR, `${hash}.${kind.ext}`);

  const seen = readSeen();
  const dup  = seen.some((s) => s.hash === hash);
  if (!dup) {
    seen.push({ hash, at: new Date().toISOString(), source: String(input.source || "unknown").slice(0, 24) });
    writeSeen(seen);
  }
  if (!fs.existsSync(file)) {
    fs.mkdirSync(DIR, { recursive: true });
    try { fs.writeFileSync(file, decoded.buf); } catch { /* the bytes still travel */ }
  }

  return {
    ok: true, id, hash, dup,
    mime: kind.mime, ext: kind.ext,
    base64: decoded.buf.toString("base64"),
    bytes: decoded.buf.length,
    path: file,
    source: String(input.source || "unknown").slice(0, 24),
    note: String(input.note || "").slice(0, 200),
  };
}

function forget(hash) {
  writeSeen(readSeen().filter((s) => s.hash !== hash));
  try { fs.unlinkSync(path.join(DIR, `${hash}.jpg`)); } catch { /* gone */ }
  try { fs.unlinkSync(path.join(DIR, `${hash}.png`)); } catch { /* gone */ }
}

module.exports = { accept, forget, MAX_BYTES, DIR };
