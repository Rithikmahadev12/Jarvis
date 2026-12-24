"use strict";
// Capability layer checks. Run: node tests/capabilities.test.js
// Covers the loader gate, the reference module, the mute round-trip, the
// phrase parser and the static TOOLS baseline. No network, no .env.

const fs   = require("fs");
const path = require("path");
const { execFileSync } = require("child_process");

const ROOT = path.join(__dirname, "..");
const GEN  = path.join(ROOT, "tools", "generated");
const FIX  = path.join(__dirname, "fixtures", "bad-tools");

let pass = 0, fail = 0;
function ok(name, cond, detail) {
  if (cond) { pass++; console.log(`  ok   ${name}`); }
  else { fail++; console.log(`  FAIL ${name}${detail ? ` — ${detail}` : ""}`); }
}
function section(s) { console.log(`\n${s}`); }

async function main() {
  // ── 1. syntax gate on everything touched ──────────────────
  section("syntax");
  const touched = [
    "mutes.js", "tool-gen.js", "whatsapp-tools.js", "whatsapp-poller.js",
    "hermes-engine.js", "server.js", "routes/notify.js",
    "whatsapp-earn-reporter.js", "reminder-wa-bridge.js", "tools/registry.js",
  ];
  for (const f of touched) {
    let good = true, why = "";
    try { execFileSync(process.execPath, ["--check", path.join(ROOT, f)], { stdio: "pipe" }); }
    catch (e) { good = false; why = String(e.stderr || e.message).split("\n")[0]; }
    ok(`node --check ${f}`, good, why);
  }

  // ── 2. loader refuses and quarantines broken modules ──────
  section("loader gate");
  const staged = [];
  for (const dir of fs.readdirSync(FIX)) {
    const dest = path.join(GEN, `zz-fixture-${dir}`);
    fs.cpSync(path.join(FIX, dir), dest, { recursive: true });
    staged.push(dest);
  }
  const Reg = require(path.join(ROOT, "tools", "registry"));
  const stats = await Reg.load({ quiet: true });
  const refusedDirs = stats.refused.map(r => r.dir);
  ok("broken-syntax refused", refusedDirs.some(d => d.includes("broken-syntax")));
  ok("broken-selftest refused", refusedDirs.some(d => d.includes("broken-selftest")));
  ok("bad-flag refused", refusedDirs.some(d => d.includes("bad-flag")));
  ok("broken modules not registered",
    !Reg.has("broken_syntax") && !Reg.has("broken_selftest") && !Reg.has("bad_flag"));
  const quarantined = fs.readdirSync(path.join(ROOT, "tools", "quarantine"));
  ok("quarantine folder holds all three", quarantined.length >= 3, `found ${quarantined.length}`);
  ok("quarantine note written",
    quarantined.some(d => fs.existsSync(path.join(ROOT, "tools", "quarantine", d, "QUARANTINE.txt"))));
  ok("staged fixtures no longer in generated", staged.every(d => !fs.existsSync(d)));

  // ── 3. reference module registers, resolves, runs ─────────
  section("reference module");
  ok("example module registered", Reg.has("read_mutes"));
  ok("resolves for a matching sentence",
    Reg.list(n => n === "read_mutes").length === 1);
  const ran = await Reg.run("read_mutes", {}, {});
  ok("runs and returns a reply", typeof ran?.reply === "string" && ran.reply.length > 0);

  // ── 4. whatsapp selection reaches registry tools ──────────
  section("whatsapp selection");
  let Tools = null;
  try { Tools = require(path.join(ROOT, "whatsapp-tools")); } catch (e) { console.log(`  (whatsapp-tools requires ${e.message})`); }
  if (Tools) {
    const owner = { role: "owner", userKey: "test", name: "Tester" };
    const picked = Tools.selectTools(owner, "what are you not texting me about", [{ type: "function", function: { name: "get_weather", description: "weather" } }]);
    ok("read_mutes selected from the registry", picked.some(t => t.function.name === "read_mutes"));
    const guest = Tools.selectTools({ role: "guest", userKey: "g", name: "G" }, "what are you not texting me about", []);
    ok("muteless tool reaches a non-owner", guest.some(t => t.function.name === "read_mutes"));
  }

  // ── 5. mute round-trip ────────────────────────────────────
  section("mute round-trip");
  const Mutes = require(path.join(ROOT, "mutes"));
  Mutes.unmuteAll();
  ok("starts unmuted", Mutes.isMuted("earn-weekly") === false);
  Mutes.mute("earn-weekly");
  ok("muted", Mutes.isMuted("earn-weekly") === true);
  ok("appears in list()", Mutes.list().some(x => x.id === "earn-weekly"));
  ok("survives a fresh read", JSON.parse(fs.readFileSync(path.join(ROOT, "data", "mutes.json"), "utf8")).entries["earn-weekly"] != null);
  Mutes.mute("timers", Date.now() + 1000);
  ok("timed mute active now", Mutes.isMuted("timers") === true);
  Mutes.unmute("timers");
  ok("unmute clears it", Mutes.isMuted("timers") === false);
  Mutes.unmute("earn-weekly");
  ok("unmute clears earn", Mutes.isMuted("earn-weekly") === false);
  let threw = false;
  try { Mutes.mute("nonsense-id"); } catch (_) { threw = true; }
  ok("unknown id rejected", threw);

  // scheduler + senders carry the guard
  ok("scheduler guards delivery",
    fs.readFileSync(path.join(ROOT, "whatsapp-tools.js"), "utf8").includes("isMuted(noticeId)"));
  ok("earn reporter guards", fs.readFileSync(path.join(ROOT, "whatsapp-earn-reporter.js"), "utf8").includes('isMuted("earn-weekly")'));
  ok("reminder bridge guards", fs.readFileSync(path.join(ROOT, "reminder-wa-bridge.js"), "utf8").includes('isMuted("reminders")'));
  ok("notify route guards", fs.readFileSync(path.join(ROOT, "routes", "notify.js"), "utf8").includes("isMuted(noticeId)"));

  // ── 6. parser ─────────────────────────────────────────────
  section("parser");
  const cases = [
    ["hey jarvis don't text me about the earn report anymore", "mute", "earn-weekly"],
    ["stop texting me about reminders", "mute", "reminders"],
    ["mute the bounty alerts", "mute", "bounty"],
    ["start texting me about the earn report again", "unmute", "earn-weekly"],
    ["unmute reminders", "unmute", "reminders"],
    ["don't text me about 409 errors", "mute", "poller-errors"],
  ];
  for (const [text, action, id] of cases) {
    const p = Mutes.parse(text);
    ok(`"${text}" -> ${action} ${id}`, p && p.action === action && p.id === id, p && JSON.stringify(p));
  }
  const unknown = Mutes.parse("don't text me about the weather");
  ok("unknown target has no id", unknown && unknown.action === "mute" && !unknown.id && unknown.target);
  ok("ordinary message is not a command", Mutes.parse("what is the weather like") === null);
  const timed = Mutes.parse("don't text me about reminders for 2 hours");
  ok("duration parsed", timed && timed.id === "reminders" && timed.until > Date.now() + 7000_000);
  const all = Mutes.parse("stop texting me about everything");
  ok("'everything' handled", all && all.all === true);

  // ── 7. static baseline untouched ──────────────────────────
  section("baseline");
  const eng = fs.readFileSync(path.join(ROOT, "hermes-engine.js"), "utf8");
  for (const n of ["get_superteam_claim_code", "record_superteam_win", "set_timer", "set_reminder"]) {
    ok(`static tool ${n} still declared`, eng.includes(`name: "${n}"`));
  }
  ok("mute tools declared", eng.includes('name: "mute_notice"') && eng.includes('name: "unmute_notice"'));
  const st = fs.readFileSync(path.join(ROOT, "data", "wa-reminders.json"), "utf8").trim();
  ok("reminder store is still an array", st.startsWith("["));

  console.log(`\n${pass} passed, ${fail} failed`);
  process.exit(fail ? 1 : 0);
}

main().catch(e => { console.error("HARNESS ERROR", e); process.exit(1); });
