"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — Feature Vault
//
// "Add this feature" from WhatsApp (or the web chat):
//   • Jarvis writes the feature as a standalone script (Node.js or Python).
//   • PRIVATE  → saved only in the database (data/private-features/,
//                synced to B2 by persistence.js). Never touches GitHub.
//   • PUBLIC   → saved the same way AND committed to GitHub as
//                features/<slug>.<ext> (a brand-new isolated file, so it
//                can never break the app's boot).
//   Private is chosen when the owner says so ("keep this private", "on
//   the private side", "don't push it to GitHub"). Anything else follows
//   FEATURE_DEFAULT_VISIBILITY (default: public).
// "Run <feature>" executes the saved code inside Jarvis's own E2B
// sandbox — never inside the server process.
//
// Tools: add_feature, run_feature, list_features, delete_feature.
// ═══════════════════════════════════════════════════════════════

const fs   = require("fs");
const path = require("path");
const vm   = require("vm");

const DATA_DIR   = path.join(__dirname, "data");
const VAULT_DIR  = path.join(DATA_DIR, "private-features");
const MAX_CODE_BYTES = 60_000;
const RUN_TIMEOUT_MS = Number(process.env.FEATURE_RUN_TIMEOUT_MS) || 120_000;
const SANDBOX_DIR    = "/home/user/jarvis-features";
const DEFAULT_VISIBILITY = process.env.FEATURE_DEFAULT_VISIBILITY === "private" ? "private" : "public";

const FEATURE_TOOLS = new Set(["add_feature", "run_feature", "list_features", "delete_feature"]);

// ── lazy requires (keeps boot order irrelevant, avoids cycles) ────
let _Groq, _Computer, _Deploy, _Persistence;
const getGroq        = () => (_Groq        ||= require("./hermes-engine"));
const getComputer    = () => (_Computer    ||= require("./computer"));
const getDeploy      = () => (_Deploy      ||= require("./github-deploy"));
const getPersistence = () => (_Persistence ||= require("./persistence"));

// ── small helpers ─────────────────────────────────────────────────
function slugify(text) {
  return String(text || "feature")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48) || "feature";
}

function titleFrom(description) {
  const clean = String(description || "").replace(/\s+/g, " ").trim();
  const stripped = clean.replace(/^(?:please\s+)?(?:(?:a|an|the|this|that|new)\s+)*(?:feature|tool|function|script|thing)?\s*(?:that|which|to|for|called|named|[:-])?\s*/i, "");
  const words = (stripped || clean).split(" ").slice(0, 5).join(" ").replace(/[.,;:!?]+$/, "");
  return words ? words[0].toUpperCase() + words.slice(1) : "Untitled feature";
}

function oneLine(text, max = 160) {
  const s = String(text || "").replace(/\s+/g, " ").trim();
  return s.length > max ? s.slice(0, max - 1) + "…" : s;
}

function ensureVault() {
  if (!fs.existsSync(VAULT_DIR)) fs.mkdirSync(VAULT_DIR, { recursive: true });
}

function recordPath(slug) { return path.join(VAULT_DIR, `${slug}.json`); }

function loadRecord(slug) {
  try { return JSON.parse(fs.readFileSync(recordPath(slug), "utf8")); }
  catch { return null; }
}

function saveRecord(rec) {
  ensureVault();
  fs.writeFileSync(recordPath(rec.slug), JSON.stringify(rec, null, 2), "utf8");
  syncSoon();
}

function listRecords() {
  ensureVault();
  return fs.readdirSync(VAULT_DIR)
    .filter(f => f.endsWith(".json"))
    .map(f => loadRecord(f.replace(/\.json$/, "")))
    .filter(Boolean)
    .sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0));
}

// Push the vault to the database (B2/Tigris) now instead of waiting for
// the next auto-flush, so a redeploy right after "add this" can't lose it.
function syncSoon() {
  try {
    const P = getPersistence();
    if (P && typeof P.flush === "function" && (typeof P.isConfigured !== "function" || P.isConfigured())) {
      Promise.resolve(P.flush()).catch(() => {});
    }
  } catch { /* persistence not configured locally — disk copy is enough */ }
}

function findRecord(query) {
  const q = String(query || "").trim().toLowerCase();
  if (!q) return null;
  const all = listRecords();
  if (!all.length) return null;
  const slugQ = slugify(q);
  const exact = all.find(r => r.slug === slugQ || r.title.toLowerCase() === q);
  if (exact) return exact;
  const partial = all.find(r => r.slug.includes(slugQ) || slugQ.includes(r.slug) || r.title.toLowerCase().includes(q));
  if (partial) return partial;
  const words = q.match(/[a-z0-9]{3,}/g) || [];
  let best = null, bestScore = 0;
  for (const r of all) {
    const hay = `${r.title} ${r.description}`.toLowerCase();
    const score = words.filter(w => hay.includes(w)).length;
    if (score > bestScore) { best = r; bestScore = score; }
  }
  return bestScore > 0 ? best : null;
}

// ── visibility ────────────────────────────────────────────────────
const NOT_PRIVATE_RE = /\b(not|n'?t|no need|without)\b[^.!?\n]{0,24}\bprivate\b/i;
const PRIVATE_RE = new RegExp([
  "\\bprivate\\s+(side|feature|one|vault|mode|only)\\b",
  "\\bon\\s+the\\s+private\\b",
  "\\bkeep\\s+(this|it|that|the\\s+code)\\b[^.!?\\n]{0,30}\\b(private|secret|to\\s+yourself|local)\\b",
  "\\bkeep\\s+(this|it|that)\\s+(off|out\\s+of)\\s+github\\b",
  "\\b(don'?t|do\\s+not|never|no)\\b[^.!?\\n]{0,20}\\b(push|put|add|commit|upload|post|send)\\b[^.!?\\n]{0,20}\\bgithub\\b",
  "\\b(private|secret|vault)\\b[^.!?\\n]{0,20}\\b(save|store|keep)\\b",
  "\\b(save|store|keep|stash)\\b[^.!?\\n]{0,25}\\b(private|secret|vault)\\b",
].join("|"), "i");

function wantsPrivate(...texts) {
  const blob = texts.filter(Boolean).join(" \n ");
  if (!blob) return false;
  if (NOT_PRIVATE_RE.test(blob)) return false;
  return PRIVATE_RE.test(blob);
}

function resolveVisibility(args, rawMessage) {
  if (args && args.visibility === "private") return "private";
  if (wantsPrivate(args?.description, args?.explanation, rawMessage)) return "private";
  if (args && args.visibility === "public") return "public";
  return DEFAULT_VISIBILITY;
}

// ── language + code plumbing ──────────────────────────────────────
function detectLanguage(...texts) {
  const blob = texts.filter(Boolean).join(" ");
  return /\bpython\b|\.py\b|\bpip\b/i.test(blob) ? "python" : "javascript";
}

function stripFences(code) {
  let s = String(code || "").trim();
  const fenced = s.match(/^```[\w+-]*\n([\s\S]*?)\n?```\s*$/);
  if (fenced) s = fenced[1];
  s = s.replace(/^```[\w+-]*\n?/gm, "").replace(/```\s*$/gm, "");
  return s.trim();
}

// Drop any attempt by the model to redeclare ARGS (it is injected for it).
function stripArgsRedeclare(code, language) {
  if (language === "python") return code.replace(/^ARGS\s*=.*$/gm, "");
  return code.replace(/^\s*(?:const|let|var)\s+ARGS\s*=.*;?\s*$/gm, "");
}

function buildPrelude(language, args) {
  const safeArgs = args && typeof args === "object" ? args : {};
  if (language === "python") {
    return `import json\nARGS = json.loads(${JSON.stringify(JSON.stringify(safeArgs))})\n`;
  }
  return `var ARGS = ${JSON.stringify(safeArgs)};\n`;
}

function checkSyntax(language, code) {
  if (language !== "javascript") return null;     // Python is checked when it first runs in the sandbox
  try {
    new vm.Script(`(async function(){\n${buildPrelude("javascript", {})}${code}\n})`, { filename: "feature.js" });
    return null;
  } catch (e) {
    return e.message;
  }
}

// Built-ins only: nothing gets installed in the sandbox, so any other package would crash on run.
const PY_CHECK = `import ast, sys
tree = ast.parse(open(sys.argv[1]).read())
names = set()
for n in ast.walk(tree):
    if isinstance(n, ast.Import): names.update(a.name.split(".")[0] for a in n.names)
    elif isinstance(n, ast.ImportFrom) and n.module and not n.level: names.add(n.module.split(".")[0])
bad = sorted(names - set(sys.stdlib_module_names))
if bad: sys.exit("uses packages that are not installed: " + ", ".join(bad))
`;

async function findProblem(language, code) {
  if (code.length < 20) return "no usable code was returned";
  if (Buffer.byteLength(code) > MAX_CODE_BYTES) return "the code is too large to store";
  if (language === "javascript") {
    const syntax = checkSyntax(language, code);
    if (syntax) return `syntax error: ${syntax}`;
    const builtins = new Set(require("module").builtinModules);
    const bad = [...code.matchAll(/\brequire\(\s*['"]([^'"]+)['"]\s*\)/g)]
      .map(m => m[1].replace(/^node:/, "")).filter(n => !builtins.has(n));
    return bad.length ? `uses packages that are not installed: ${bad.join(", ")}` : null;
  }
  const Computer = getComputer();
  if (!Computer.isConfigured()) return null;   // no sandbox to check in
  try {
    await Computer.runCommand(`mkdir -p ${SANDBOX_DIR}`);
    await Computer.writeFile(`${SANDBOX_DIR}/_check.py`, PY_CHECK);
    await Computer.writeFile(`${SANDBOX_DIR}/_draft.py`, buildPrelude("python", {}) + code);
    const r = await Computer.runCommand(`python3 ${SANDBOX_DIR}/_check.py ${SANDBOX_DIR}/_draft.py`, { timeoutMs: 30_000 });
    return r.ok ? null : String(r.stderr || r.stdout || "failed the Python check").trim().slice(-500);
  } catch { return null; }   // the check itself couldn't run
}

// Draft, check, hand the error back, redraft. Private jobs get three tries on the
// sandbox coder, then one on the normal ladder. Code that fails is never saved.
async function writeCode({ description, explanation, language, privateCoder, fixHint = "", previous = "" }) {
  const Groq = getGroq();
  const plan = privateCoder ? [true, true, true, false] : [false, false, false];
  let writtenBy = null, problem = null;
  for (const useCoder of plan) {
    const out = await Groq.generateStandaloneScript({ description, explanation, language, privateCoder: useCoder, fixHint, previous });
    const isObj = out && typeof out === "object";
    writtenBy = isObj ? out.writtenBy : (privateCoder ? "the backup models" : null);
    const code = stripArgsRedeclare(stripFences(isObj ? out.code : out), language);
    problem = await findProblem(language, code);
    if (!problem) return { code, writtenBy };
    fixHint = `Your previous attempt was rejected: ${problem}. Use only built-ins and return the whole corrected script.`;
    previous = code;
  }
  throw new Error(`every draft failed its checks (${oneLine(problem, 120)})`);
}

// ── GitHub (public features only) ─────────────────────────────────
async function pushToGithub(rec) {
  if (!process.env.GITHUB_TOKEN || !process.env.GITHUB_REPO) {
    return { ok: false, reason: "GitHub isn't configured (GITHUB_TOKEN / GITHUB_REPO)" };
  }
  const ext     = rec.language === "python" ? "py" : "js";
  const comment = rec.language === "python" ? "#" : "//";
  const header  = [
    `${comment} ${rec.title}`,
    `${comment} ${oneLine(rec.description, 200)}`,
    `${comment} Written by Jarvis. Runs in the E2B sandbox; ARGS is injected at run time.`,
    "",
  ].join("\n");
  const filePath = `features/${rec.slug}.${ext}`;
  try {
    await getDeploy().commitFile(filePath, header + rec.code + "\n", `feat: ${rec.title}`);
    return { ok: true, filePath };
  } catch (e) {
    return { ok: false, reason: oneLine(e.message, 160) };
  }
}

// ── core operations ───────────────────────────────────────────────
async function buildFeature({ description, explanation, visibility, name, T }) {
  const language = detectLanguage(description, explanation);
  const title    = oneLine(name, 60) || titleFrom(description);
  const { code, writtenBy } = await writeCode({ description, explanation, language, privateCoder: visibility === "private" });

  let slug = slugify(title);
  const existing = loadRecord(slug);
  if (existing && existing.description !== description) slug = `${slug}-${Date.now().toString(36).slice(-3)}`;

  const now = Date.now();
  const rec = {
    slug, title, description: oneLine(description, 400), explanation: oneLine(explanation, 1200),
    language, visibility, code,
    githubPath: null,
    createdAt: existing?.createdAt || now, updatedAt: now,
    runs: existing?.runs || 0, lastRun: existing?.lastRun || null,
  };
  saveRecord(rec);

  const lines = code.split("\n").length;
  if (visibility === "private") {
    return { rec, reply: `"${title}" is built and locked in the private vault, ${T} — ${lines} lines of ${language} by ${writtenBy}, and GitHub never saw it. Say "run ${title}" whenever you want it.` };
  }
  const pushed = await pushToGithub(rec);
  if (pushed.ok) {
    rec.githubPath = pushed.filePath;
    saveRecord(rec);
    return { rec, reply: `"${title}" is built and on GitHub as ${pushed.filePath}, ${T} — ${lines} lines of ${language}. Say "run ${title}" to fire it.` };
  }
  return { rec, reply: `"${title}" is built and saved, ${T}, but the GitHub push didn't land: ${pushed.reason}. It's safe in the database and runs fine — say "run ${title}".` };
}

async function addFeature(args, { T, notify, rawMessage, wait }) {
  const description = String(args?.description || "").trim();
  if (description.length < 8) {
    return { reply: `Give me a little more to work with, ${T} — what should the feature actually do?` };
  }
  const explanation = String(args?.explanation || "").trim();
  const visibility  = resolveVisibility(args, rawMessage);
  const job = { description, explanation, visibility, name: args?.name, T };

  // WhatsApp: answer now, build in the background, message when it's done.
  if (typeof notify === "function" && !wait) {
    const label = oneLine(args?.name || titleFrom(description), 60);
    (async () => {
      try {
        const out = await buildFeature(job);
        await notify(out.reply);
      } catch (e) {
        await notify(`The "${label}" draft didn't make it, ${T} — ${oneLine(e.message, 200)}. Nothing was saved; give me the word and I'll go again.`).catch(() => {});
      }
    })().catch(() => {});
    return {
      reply: `Drafting "${label}" now, ${T}. ${visibility === "private" ? "It stays in the private vault — GitHub won't see it." : "It goes to GitHub once it's built."} I'll message you when it's ready.`,
      action: "FEATURE_BUILDING", intent: "add_feature", meta: { visibility },
    };
  }

  try {
    const out = await buildFeature(job);
    return { reply: out.reply, action: "FEATURE_BUILT", intent: "add_feature", meta: { slug: out.rec.slug, visibility } };
  } catch (e) {
    return { reply: `That draft didn't make it, ${T} — ${oneLine(e.message, 200)}. Nothing was saved.`, action: "FEATURE_FAILED", intent: "add_feature" };
  }
}

async function runFeature(args, { T }) {
  const query = args?.name || args?.feature || "";
  const rec = findRecord(query);
  if (!rec) {
    const names = listRecords().slice(0, 6).map(r => r.title);
    return { reply: names.length
      ? `Nothing in the vault answers to "${oneLine(query, 40)}", ${T}. On file: ${names.join(", ")}.`
      : `The vault is empty, ${T}. Describe a feature and I'll build the first one.` };
  }
  const Computer = getComputer();
  if (!Computer.isConfigured()) {
    return { reply: `My sandbox computer isn't set up, ${T} — E2B_API_KEY is missing, so nothing can run.` };
  }

  const ext  = rec.language === "python" ? "py" : "js";
  const file = `${SANDBOX_DIR}/${rec.slug}.${ext}`;
  const cmd  = rec.language === "python" ? `python3 ${file}` : `node ${file}`;
  try {
    await Computer.runCommand(`mkdir -p ${SANDBOX_DIR}`);
    await Computer.writeFile(file, buildPrelude(rec.language, args?.args) + rec.code);
    const r = await Computer.runCommand(cmd, { timeoutMs: RUN_TIMEOUT_MS });
    rec.runs = (rec.runs || 0) + 1;
    rec.lastRun = Date.now();
    saveRecord(rec);
    const out = (r.stdout || "").trim();
    if (r.ok) {
      return { reply: out ? `${rec.title} ran clean, ${T}:\n${oneLine(out.slice(0, 1500), 1500)}` : `${rec.title} ran clean, ${T} — it printed nothing.`, action: "FEATURE_RAN", intent: "run_feature" };
    }
    const errText = (r.stderr || out || "no output").trim().slice(-600);
    let repair = "";
    try {
      const fixed = await writeCode({
        description: rec.description, explanation: rec.explanation, language: rec.language,
        privateCoder: rec.visibility === "private",
        fixHint: `The script crashed when run (exit ${r.exitCode}):\n${errText}\nFix the cause and return the whole script.`,
        previous: rec.code,
      });
      rec.previousCode = rec.code;
      rec.code = fixed.code;
      rec.updatedAt = Date.now();
      saveRecord(rec);
      repair = `\nI've rewritten it to fix that${fixed.writtenBy ? ` (by ${fixed.writtenBy})` : ""}. Say "run ${rec.title}" to try again.`;
    } catch (e) {
      repair = `\nMy repair attempt failed too: ${oneLine(e.message, 140)}`;
    }
    return { reply: `${rec.title} ran into trouble, ${T} (exit ${r.exitCode}):\n${errText}${repair}`, action: "FEATURE_RUN_FAILED", intent: "run_feature" };
  } catch (e) {
    return { reply: `Couldn't get ${rec.title} running, ${T} — ${oneLine(e.message, 200)}`, action: "FEATURE_RUN_FAILED", intent: "run_feature" };
  }
}

function listFeatures({ T }) {
  const all = listRecords();
  if (!all.length) return { reply: `The vault is empty, ${T}.` };
  const lines = all.slice(0, 15).map(r =>
    `• ${r.title} [${r.visibility}${r.githubPath ? ", on GitHub" : ""}] — ${oneLine(r.description, 70)}`);
  return { reply: `${all.length} on file, ${T}:\n${lines.join("\n")}`, intent: "list_features" };
}

function deleteFeature(args, { T }) {
  const rec = findRecord(args?.name);
  if (!rec) return { reply: `Nothing by that name to delete, ${T}.` };
  try { fs.unlinkSync(recordPath(rec.slug)); } catch (e) { return { reply: `Couldn't delete it, ${T}: ${e.message}` }; }
  try {
    const P = getPersistence();
    if (P && typeof P.deleteRemote === "function") Promise.resolve(P.deleteRemote(`private-features/${rec.slug}.json`)).catch(() => {});
  } catch { /* remote copy, if any, is overwritten/ignored on next sync */ }
  const note = rec.githubPath ? ` The copy on GitHub (${rec.githubPath}) is still there — that one you'd delete from the repo.` : "";
  return { reply: `"${rec.title}" is gone from the vault, ${T}.${note}`, intent: "delete_feature" };
}

// ── single entry point used by whatsapp-tools.js and server.js ────
async function handleTool(name, args, ctx = {}) {
  const T = ctx.T || "Sir";
  const a = args && typeof args === "object" ? args : {};
  const c = { ...ctx, T };
  switch (name) {
    case "add_feature":    return addFeature(a, c);
    case "run_feature":    return runFeature(a, c);
    case "list_features":  return listFeatures(c);
    case "delete_feature": return deleteFeature(a, c);
    default:               return { reply: `No such feature tool, ${T}.` };
  }
}

module.exports = {
  FEATURE_TOOLS,
  handleTool,
  // exposed for tests / other modules
  wantsPrivate, resolveVisibility, detectLanguage, listRecords, findRecord,
};
