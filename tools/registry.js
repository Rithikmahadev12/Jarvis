"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — Capability Registry
//
// Before this file, every tool Jarvis could use was written by hand into
// the TOOLS array in hermes-engine.js and matched by a keyword table in
// whatsapp-tools.js. A request with no matching keyword got nothing, even
// when the capability already existed, and a genuinely new capability
// meant a human editing two files.
//
// This is the primitive loader instead: a tool is a folder on disk with a
// manifest, a handler and a selftest. Boot scans tools/builtin and
// tools/generated, validates each one, runs its selftest, and refuses
// anything that fails — a broken module can never reach the brain.
// See tools/CONTRACT.md for the module contract.
//
// Exports: load(), list(), run(), has(), get(), names(), loaded(), stats()
// ═══════════════════════════════════════════════════════════════

const fs   = require("fs");
const path = require("path");

const ROOT       = __dirname;
const SCAN_DIRS  = [path.join(ROOT, "builtin"), path.join(ROOT, "generated")];
const QUARANTINE = path.join(ROOT, "quarantine");

// Hard caps so a runaway generator can't produce an unreadable module.
const MAX_HANDLER_BYTES = 20_000;
const MAX_MODULE_BYTES  = 32_000;
const MAX_DESCRIPTION   = 400;
const SELFTEST_TIMEOUT  = 4_000;

const NAME_RE = /^[a-z][a-z0-9_]{2,39}$/;
const FLAGS   = new Set(["screen", "ownerOnly", "never", "muteless"]);

const _modules = new Map();   // name -> { name, dir, manifest, handler }
const _banned  = new Map();   // name -> reason
let _bootedAt  = null;

function _log(msg) { console.log(`[CAPABILITIES] ${msg}`); }

function _sizeOf(dir) {
  let total = 0;
  for (const f of ["manifest.json", "handler.js", "selftest.js"]) {
    try { total += fs.statSync(path.join(dir, f)).size; } catch (_) {}
  }
  return total;
}

// ── validation ────────────────────────────────────────────────────
function _readManifest(dir) {
  const p = path.join(dir, "manifest.json");
  if (!fs.existsSync(p)) throw new Error("manifest.json missing");
  let m;
  try { m = JSON.parse(fs.readFileSync(p, "utf8")); }
  catch (e) { throw new Error(`manifest.json is not valid JSON: ${e.message}`); }

  if (typeof m.name !== "string" || !NAME_RE.test(m.name)) {
    throw new Error(`name must match ${NAME_RE} (got ${JSON.stringify(m.name)})`);
  }
  if (typeof m.description !== "string" || !m.description.trim()) {
    throw new Error("description missing");
  }
  if (m.description.length > MAX_DESCRIPTION) throw new Error("description too long");

  const args = m.args || { type: "object", properties: {} };
  if (args.type !== "object" || typeof args.properties !== "object" || args.properties === null) {
    throw new Error("args must be a JSON Schema object with a properties map");
  }
  if (m.example !== undefined && typeof m.example !== "string") {
    throw new Error("example must be a string");
  }

  const flags = [];
  for (const f of m.flags || []) {
    if (!FLAGS.has(f)) throw new Error(`unknown flag "${f}" (allowed: ${[...FLAGS].join(", ")})`);
    flags.push(f);
  }

  return {
    name: m.name,
    description: m.description.trim(),
    args,
    example: m.example || "",
    flags,
    generation: m.generation || 1,
    created: m.created || null,
  };
}

function _open(dir) {
  if (_sizeOf(dir) > MAX_MODULE_BYTES) throw new Error("module too large");

  const manifest = _readManifest(dir);

  const hPath = path.join(dir, "handler.js");
  if (!fs.existsSync(hPath)) throw new Error("handler.js missing");
  if (fs.statSync(hPath).size > MAX_HANDLER_BYTES) throw new Error("handler.js too large");

  const sPath = path.join(dir, "selftest.js");
  if (!fs.existsSync(sPath)) throw new Error("selftest.js missing");

  let handler, selftest;
  try { handler = require(hPath); }
  catch (e) { throw new Error(`handler.js failed to load: ${e.message}`); }
  if (typeof handler !== "function") throw new Error("handler.js must export a function");

  try { selftest = require(sPath); }
  catch (e) { throw new Error(`selftest.js failed to load: ${e.message}`); }
  if (typeof selftest !== "function") throw new Error("selftest.js must export a function");

  return { manifest, handler, selftest };
}

function _quarantine(dir, reason) {
  try {
    if (!fs.existsSync(QUARANTINE)) fs.mkdirSync(QUARANTINE, { recursive: true });
    const dest = path.join(QUARANTINE, `${path.basename(dir)}-${Date.now()}`);
    fs.renameSync(dir, dest);
    try { fs.writeFileSync(path.join(dest, "QUARANTINE.txt"), `${new Date().toISOString()}\n${reason}\n`, "utf8"); } catch (_) {}
    return dest;
  } catch (_) { return null; }
}

// ── boot ──────────────────────────────────────────────────────────
async function load({ quiet = false } = {}) {
  if (_bootedAt) return stats();
  _bootedAt = Date.now();

  let ok = 0, bad = 0;
  for (const base of SCAN_DIRS) {
    let entries = [];
    try { entries = fs.readdirSync(base, { withFileTypes: true }); }
    catch (_) { continue; }

    for (const ent of entries) {
      if (!ent.isDirectory()) continue;
      const dir = path.join(base, ent.name);
      try {
        const { manifest, handler, selftest } = _open(dir);
        if (_modules.has(manifest.name)) throw new Error(`duplicate tool name "${manifest.name}"`);

        const verdict = await Promise.race([
          Promise.resolve().then(() => selftest({ registry: module.exports })),
          new Promise((_, rej) => setTimeout(() => rej(new Error("selftest timed out")), SELFTEST_TIMEOUT)),
        ]);
        if (!verdict) throw new Error("selftest returned false");

        _modules.set(manifest.name, { name: manifest.name, dir, manifest, handler });
        ok++;
        if (!quiet) _log(`loaded ${manifest.name} (${path.relative(ROOT, dir)})`);
      } catch (e) {
        bad++;
        _banned.set(ent.name, e.message);
        const where = _quarantine(dir, e.message);
        console.warn(`[CAPABILITIES] refused ${ent.name}: ${e.message}${where ? " — quarantined" : " — left in place"}`);
      }
    }
  }

  _log(`${ok} tool(s) registered, ${bad} refused`);
  return stats();
}

function stats() {
  return {
    loaded: [..._modules.keys()],
    refused: [..._banned.entries()].map(([dir, reason]) => ({ dir, reason })),
    bootedAt: _bootedAt,
  };
}

// ── schema / dispatch ─────────────────────────────────────────────
function _schema(m) {
  const man  = m.manifest || {};
  const name = m.name || man.name;
  const args = man.args || { type: "object", properties: {} };
  const fn = { name, description: man.description || "", parameters: args };
  return { type: "function", function: fn };
}

/** OpenAI-style schemas for every loaded tool, optionally filtered. */
function list(filter) {
  const out = [];
  for (const m of _modules.values()) if (!filter || filter(m.name, m)) out.push(_schema(m));
  return out;
}

function has(name) { return _modules.has(name); }
function get(name)  { return _modules.get(name) || null; }
function names()    { return [..._modules.keys()]; }

function flagsOf(name) {
  const m = _modules.get(name);
  return new Set(m ? m.manifest.flags : []);
}

/** Run one tool. Throws if it isn't registered. */
async function run(name, args, ctx = {}) {
  const m = _modules.get(name);
  if (!m) throw new Error(`no such capability "${name}"`);
  const res = await m.handler(args && typeof args === "object" ? args : {}, { ...ctx, registry: module.exports });
  if (res && typeof res === "object" && typeof res.reply === "string") return res;
  if (typeof res === "string") return { reply: res };
  return res;
}

/** Re-validate a single folder and register it (used after generation). */
async function adopt(dir) {
  const { manifest, handler, selftest } = _open(dir);
  const verdict = await Promise.race([
    Promise.resolve().then(() => selftest({ registry: module.exports })),
    new Promise((_, rej) => setTimeout(() => rej(new Error("selftest timed out")), SELFTEST_TIMEOUT)),
  ]);
  if (!verdict) throw new Error("selftest returned false");
  _modules.set(manifest.name, { name: manifest.name, dir, manifest, handler });
  return manifest.name;
}

module.exports = { load, list, run, has, get, names, flagsOf, stats, adopt, ROOT, QUARANTINE };
