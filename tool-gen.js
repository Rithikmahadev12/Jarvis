"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — Tool Generator (self-heal)
//
// A registry miss is not a dead end any more. The order is fixed:
//
//   1. compose   — chain two tools that already exist
//   2. generate  — write one new module, check it, selftest it, register it
//   3. give up   — quarantine the attempt and ask the user one question
//
// Generation is deliberately paranoid: one module per change, syntax
// checked with `node --check` before it is ever required, selftest gated
// by the registry, quarantine on any failure, and a git commit plus a
// WhatsApp diff on success so every self-edit is revertible and visible.
// Contract: tools/CONTRACT.md. Loader: tools/registry.js.
// ═══════════════════════════════════════════════════════════════

const fs      = require("fs");
const path    = require("path");
const { execFileSync } = require("child_process");

const LOG_FILE  = path.join(__dirname, "data", "tool-gen-log.json");
const GEN_DIR   = path.join(__dirname, "tools", "generated");
const MAX_ATTEMPTS_PER_HOUR = 4;

let _inFlight = false;
let _history  = [];

// ── helpers ───────────────────────────────────────────────────────
function _registry() { return require("./tools/registry"); }
function _log(entry) {
  _history.push({ at: new Date().toISOString(), ...entry });
  _history = _history.slice(-100);
  try { fs.writeFileSync(LOG_FILE, JSON.stringify(_history, null, 2), "utf8"); } catch (_) {}
}

function _slug(s) {
  return String(s || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40) || "tool";
}

function _recentAttempts() {
  const cutoff = Date.now() - 3600_000;
  return _history.filter(h => Date.parse(h.at) > cutoff && h.kind === "generate").length;
}

function _score(text, tool) {
  const words = (String(text || "").toLowerCase().match(/[a-z]{3,}/g) || []).filter(w => w.length >= 4);
  const desc  = String(tool?.function?.description || "").toLowerCase();
  const name  = String(tool?.function?.name || "").toLowerCase().replace(/_/g, " ");
  let score = 0;
  for (const w of words) {
    if (name.includes(w)) score += 3;
    else if (desc.includes(w)) score += 1;
  }
  return score;
}

function _diff(files) {
  return files.map(([rel, body]) => {
    const lines = String(body).split("\n").slice(0, 40).map(l => `+ ${l}`);
    return `--- ${rel} (new)\n${lines.join("\n")}`;
  }).join("\n\n");
}

function _gitCommit(dir, name) {
  try {
    execFileSync("git", ["add", "--", path.relative(__dirname, dir)], { cwd: __dirname, timeout: 15_000 });
    execFileSync("git", ["commit", "-m", `capability: add ${name} (auto-generated)`], { cwd: __dirname, timeout: 20_000 });
    // A commit that never leaves the box is a capability Render cannot use, so
    // push it too. Best-effort: a rejected push must not fail the generation.
    try {
      execFileSync("git", ["push", "origin", "HEAD"], { cwd: __dirname, timeout: 30_000 });
    } catch (_) { /* pushed next time something else ships */ }
    return true;
  } catch (_) { return false; }
}

// ── 1. compose two existing tools ────────────────────────────────
/**
 * Chain two registered tools when the message clearly wants both —
 * e.g. "read the agenda and text it to me". Returns { reply } or null.
 */
async function compose(text, ctx, tools) {
  const reg = _registry();
  const scored = (tools || []).map(t => ({ t, s: _score(text, t) })).filter(x => x.s >= 4);
  if (scored.length < 2) return null;
  scored.sort((a, b) => b.s - a.s);

  const first  = scored[0].t.function.name;
  const second = scored.find(x => x.t.function.name !== first)?.t.function.name;
  if (!second) return null;

  const tryRun = async (name) => {
    const m = reg.get(name);
    if (!m) return null;
    const needs = Object.keys(m.manifest.args?.properties || {});
    if (needs.length) return null;                       // only chain no-arg readers
    try { return await reg.run(name, {}, ctx); } catch (_) { return null; }
  };

  // both orders, first one that yields text wins
  for (const order of [[first, second], [second, first]]) {
    const a = await tryRun(order[0]);
    const b = await tryRun(order[1]);
    if (a?.reply && b?.reply) {
      _log({ kind: "compose", text, pair: order });
      return { reply: `${a.reply}\n\n${b.reply}`, composed: order };
    }
  }
  return null;
}

// ── 2. generate a new module ─────────────────────────────────────
function _extractJson(raw) {
  const s = String(raw || "");
  const fenced = /```(?:json)?\s*([\s\S]*?)```/i.exec(s);
  const body = fenced ? fenced[1] : s;
  const start = body.indexOf("{");
  if (start < 0) throw new Error("model returned no JSON");
  let depth = 0;
  for (let i = start; i < body.length; i++) {
    if (body[i] === "{") depth++;
    else if (body[i] === "}") {
      depth--;
      if (depth === 0) return JSON.parse(body.slice(start, i + 1));
    }
  }
  throw new Error("model returned unbalanced JSON");
}

const EXAMPLES = {
  handler: `module.exports = async function handler(args, ctx) {\n  return { reply: "…" };\n};`,
  selftest: `module.exports = async function selftest() {\n  return true;\n};`,
};

function _prompt(text, tools, ctx) {
  const names = (tools || []).map(t => t.function.name).join(", ");
  const mutes = (() => { try { return require("./mutes").IDS.join(", "); } catch (_) { return ""; } })();
  return [
    "You are extending a Node.js assistant by writing ONE new tool module.",
    "Reply with a single JSON object and nothing else:",
    '{ "name": "snake_case_name", "description": "...", "args": { "type":"object","properties":{} }, "flags": [], "handler": "JS source", "selftest": "JS source" }',
    "",
    "Rules:",
    "- name matches ^[a-z][a-z0-9_]{2,39}$ and must not reuse an existing name.",
    "- description says what it does AND when to use it, in the user's words, under 400 chars.",
    "- handler.js body sets module.exports = async (args, ctx) => { return { reply } }.",
    "- selftest.js body sets module.exports = async () => true and asserts something real.",
    "- Only Node stdlib or packages already installed. No new npm dependencies. No top-level network or .env reads.",
    "- Max 140 lines total. Reply text, not files.",
    "",
    `Existing tools: ${names || "(none)"}`,
    `Notice ids available for muting: ${mutes || "(none)"}`,
    ctx?.userKey ? `User: ${ctx.userKey}` : "",
    "",
    `Request: ${text}`,
    "",
    `Reference handler:\n${EXAMPLES.handler}`,
    `Reference selftest:\n${EXAMPLES.selftest}`,
  ].filter(Boolean).join("\n");
}

async function _askModel(prompt) {
  const H = require("./hermes-engine");
  if (typeof H.generateCode === "function") {
    const out = await H.generateCode(prompt, "tool module");
    if (out && String(out).trim()) return out;
  }
  if (typeof H.chat === "function") {
    const out = await H.chat(prompt, { maxTokens: 1600, temperature: 0.2 });
    return typeof out === "string" ? out : out?.text || "";
  }
  throw new Error("no model available");
}

/**
 * Generate, check and register one module.
 * @returns {{ ok:true, name, reply } | { ok:false, reason }}
 */
async function generate(text, ctx, tools) {
  if (_inFlight) return { ok: false, reason: "already generating" };
  if (_recentAttempts() >= MAX_ATTEMPTS_PER_HOUR) return { ok: false, reason: "too many attempts this hour" };
  _inFlight = true;

  const reg = _registry();
  const stamp = Date.now();
  const dir = path.join(GEN_DIR, `${_slug(text)}-${stamp}`);
  let name = null;

  try {
    const raw = await _askModel(_prompt(text, tools, ctx));
    const spec = _extractJson(raw);

    if (typeof spec.handler !== "string" || typeof spec.selftest !== "string") throw new Error("handler/selftest missing");
    if (!/^[a-z][a-z0-9_]{2,39}$/.test(spec.name || "")) throw new Error(`bad name ${JSON.stringify(spec.name)}`);
    if (reg.has(spec.name)) throw new Error(`"${spec.name}" already exists`);
    if ((spec.handler.length + spec.selftest.length) > 24_000) throw new Error("module too large");

    name = spec.name;
    fs.mkdirSync(dir, { recursive: true });
    fs.writeFileSync(path.join(dir, "manifest.json"), JSON.stringify({
      name: spec.name,
      description: String(spec.description || "").slice(0, 400),
      args: spec.args && spec.args.type === "object" ? spec.args : { type: "object", properties: {} },
      flags: Array.isArray(spec.flags) ? spec.flags : [],
      example: String(spec.example || text).slice(0, 200),
      generation: 1,
      created: new Date().toISOString(),
    }, null, 2), "utf8");
    fs.writeFileSync(path.join(dir, "handler.js"), `"use strict";\n${spec.handler}\n`, "utf8");
    fs.writeFileSync(path.join(dir, "selftest.js"), `"use strict";\n${spec.selftest}\n`, "utf8");

    // syntax gate before anything requires it
    for (const f of ["handler.js", "selftest.js"]) {
      try { execFileSync(process.execPath, ["--check", path.join(dir, f)], { timeout: 10_000 }); }
      catch (e) { throw new Error(`${f} has a syntax error: ${String(e.stderr || e.message).split("\n")[0]}`); }
    }

    // registry runs validation + selftest and quarantines its own failures
    try { await reg.adopt(dir); }
    catch (e) { throw new Error(`selftest failed: ${e.message}`); }

    const committed = _gitCommit(dir, name);
    _log({ kind: "generate", text, name, committed });

    return { ok: true, name, committed, detail: _diff([
      [`tools/generated/${path.basename(dir)}/manifest.json`, JSON.stringify(spec, null, 2)],
    ]) };
  } catch (e) {
    _log({ kind: "generate-failed", text, name, reason: e.message });
    if (fs.existsSync(dir)) {
      try {
        const q = path.join(__dirname, "tools", "quarantine");
        fs.mkdirSync(q, { recursive: true });
        fs.renameSync(dir, path.join(q, `${path.basename(dir)}-${Date.now()}`));
      } catch (_) {}
    }
    return { ok: false, reason: e.message, name };
  } finally {
    _inFlight = false;
  }
}

// ── 3. entry point ───────────────────────────────────────────────
/**
 * Resolve a registry miss: compose, then generate, then ask.
 * `notify` is an optional async (text) => void used to text the outcome.
 */
async function miss(text, ctx = {}, tools = null, notify = null) {
  if (process.env.CAPABILITIES !== "1") return null;
  const pool = tools || _registry().list();

  const composed = await compose(text, ctx, pool);
  if (composed) return composed;

  const gen = await generate(text, ctx, pool);
  if (gen.ok) {
    let ran = null;
    try { ran = await _registry().run(gen.name, {}, ctx); } catch (_) {}
    const head = `🔧 I learned a new trick: ${gen.name}.`;
    if (notify) { try { await notify(`${head}\n\n${gen.detail || ""}`); } catch (_) {} }
    return {
      reply: ran?.reply
        ? `${ran.reply}\n\n_(new capability: ${gen.name}${gen.committed ? ", committed" : ", not committed"})_`
        : `${head} ${gen.committed ? "Committed." : "Not committed — git had nothing to push."} Ask me again if you want it run.`,
      generated: gen.name,
    };
  }
  return { reply: null, reason: gen.reason, generatedFailed: true };
}

module.exports = { miss, compose, generate, history: () => _history.slice(-20) };
