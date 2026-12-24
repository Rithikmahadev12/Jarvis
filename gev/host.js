"use strict";
/**
 * gev/host.js — Jarvis hosts God's Eye View itself.
 *
 * Clone once, install once behind a stamp file, pick a free port (GEV hardcodes
 * 4173 in its own start script, so two boots would collide), spawn it detached
 * with a log, and health-poll until it answers before anybody is allowed to
 * query it. A crash is restarted with backoff; stop kills the whole tree.
 *
 * Every external command and clock is injectable, because none of this can be
 * run against the real thing without a network.
 */

const fs   = require("fs");
const net  = require("net");
const path = require("path");
const { spawn } = require("child_process");

const cfg = require("./config");

// Not unref'd: a boot waits on these, and an idle event loop would end the wait.
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log   = (o) => o.log || ((m) => console.log(m));

function stateRead(o = {}) {
  try { return JSON.parse(fs.readFileSync(cfg.statePath(o), "utf8")); } catch { return null; }
}
function stateWrite(o, s) {
  const p = cfg.statePath(o);
  try { fs.mkdirSync(path.dirname(p), { recursive: true }); fs.writeFileSync(p, JSON.stringify(s, null, 2)); } catch { /* non-fatal */ }
}
function stateClear(o) { try { fs.unlinkSync(cfg.statePath(o)); } catch { /* already gone */ } }

/** Is that pid still there? */
function alive(pid) {
  if (!pid) return false;
  try { process.kill(pid, 0); return true; } catch { return false; }
}

/** Run a command to completion, keeping the tail of its output for a reason. */
function run(o, cmd, args, cwd) {
  return new Promise((resolve) => {
    let out = "";
    let p;
    try { p = spawn(cmd, args, { cwd, env: process.env, stdio: ["ignore", "pipe", "pipe"] }); }
    catch (e) { return resolve({ ok: false, reason: e.message }); }
    const grab = (b) => { out = (out + String(b)).slice(-3000); };
    p.stdout.on("data", grab);
    p.stderr.on("data", grab);
    p.on("error", (e) => resolve({ ok: false, reason: e.message }));
    p.on("close", (code) => resolve({ ok: code === 0, reason: code === 0 ? "" : lastLine(out), out }));
  });
}
const lastLine = (s) => String(s).split("\n").map((l) => l.trim()).filter(Boolean).pop() || "command failed";

/**
 * prepare(o) — make the directory installable: clone when it is empty, install
 * once and stamp it. A stamp younger than package-lock.json means skip.
 */
async function prepare(o = {}) {
  const dir = o.dir || cfg.dir();
  try { fs.mkdirSync(dir, { recursive: true }); } catch { /* exists */ }

  const hasPkg = fs.existsSync(path.join(dir, "package.json"));
  let cloned = false;
  if (!hasPkg) {
    if (o.clone === false) return { ok: false, dir, reason: `nothing in ${dir} and cloning is off` };
    log(o)(`[GEV] cloning into ${dir}`);
    const r = o.cloneImpl ? await o.cloneImpl(dir)
      : await run(o, "git", ["clone", "--depth", "1", cfg.cloneUrl(), dir], path.dirname(dir));
    if (!r.ok) return { ok: false, dir, reason: `clone failed: ${r.reason}` };
    cloned = true;
  }

  const stamp = path.join(dir, ".gev-installed");
  const lock  = path.join(dir, "package-lock.json");
  const haveModules = fs.existsSync(path.join(dir, "node_modules"));
  const stampMs = fs.existsSync(stamp) ? fs.statSync(stamp).mtimeMs : 0;
  const lockMs  = fs.existsSync(lock) ? fs.statSync(lock).mtimeMs : 0;
  const stale = haveModules && stampMs && stampMs >= lockMs;
  if (stale) return { ok: true, dir, installed: false, cloned };

  log(o)("[GEV] installing (once, this is the slow part)");
  const r = o.installImpl ? await o.installImpl(dir)
    : await run(o, "npm", [fs.existsSync(lock) ? "ci" : "install", "--no-audit", "--no-fund"], dir);
  if (!r.ok) return { ok: false, dir, cloned, reason: `install failed: ${r.reason}` };
  try { fs.writeFileSync(stamp, new Date().toISOString()); } catch { /* non-fatal */ }
  return { ok: true, dir, installed: true, cloned };
}

/** A port that is free right now. GEV's own 4173 is not assumed. */
function pickPort() {
  return new Promise((resolve) => {
    const srv = net.createServer();
    srv.unref();
    srv.on("error", () => resolve(0));
    srv.listen(0, "127.0.0.1", () => {
      const p = srv.address().port;
      srv.close(() => resolve(p));
    });
  });
}

async function healthy(port, o = {}) {
  const f = o.fetchImpl || fetch;
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), o.probeTimeoutMs || 1500);
  try {
    const r = await f(`http://127.0.0.1:${port}${cfg.healthPath()}`, { signal: ctl.signal });
    return !!r.ok;
  } catch { return false; } finally { clearTimeout(t); }
}

/** How to start it: npm start, or straight node when the script is plain. */
function startCmd(dir) {
  try {
    const pkg = JSON.parse(fs.readFileSync(path.join(dir, "package.json"), "utf8"));
    const s = String(pkg.scripts?.start || "");
    const m = s.match(/^node\s+([^\s]+)$/);
    if (m) return [process.execPath, [m[1]]];
  } catch { /* fall through */ }
  return ["npm", ["start"]];
}

async function waitHealthy(port, child, o = {}) {
  const until = Date.now() + cfg.bootMs();
  while (Date.now() < until) {
    if (!alive(child.pid)) return { ok: false, reason: `exited during boot (code ${child.exitCode})` };
    if (await healthy(port, o)) return { ok: true };
    await sleep(o.pollMs || 250);
  }
  return { ok: false, reason: `no answer on /health within ${Math.round(cfg.bootMs() / 1000)}s` };
}

function killTree(pid) {
  if (!pid) return;
  try { process.kill(-pid); return; } catch { /* not a group leader */ }
  try { process.kill(pid); } catch { /* gone */ }
}

/** boot(o) — spawn it on a free port and do not return until it answers. */
async function boot(o = {}) {
  const dir = o.dir || cfg.dir();
  const port = o.port || (await pickPort());
  if (!port) return { ok: false, reason: "no free port" };

  const logPath = o.logPath || path.join(path.dirname(cfg.statePath(o)), "gev.log");
  try { fs.mkdirSync(path.dirname(logPath), { recursive: true }); } catch { /* exists */ }
  const fd = fs.openSync(logPath, "a");

  const [cmd, args] = startCmd(dir);
  let child;
  try {
    child = (o.spawnFn || spawn)(cmd, args, {
      cwd: dir,
      env: { ...process.env, PORT: String(port), HOST: "127.0.0.1" },
      detached: true, stdio: ["ignore", fd, fd],
    });
  } catch (e) { return { ok: false, reason: `spawn failed: ${e.message}` } } finally { try { fs.closeSync(fd); } catch { /* already */ } }
  child.unref?.();

  const rec = { pid: child.pid, port, dir, log: logPath, startedAt: new Date().toISOString() };
  stateWrite(o, rec);

  const up = await waitHealthy(port, child, o);
  if (!up.ok) { killTree(child.pid); stateClear(o); return { ok: false, port, reason: up.reason } };
  return { ok: true, ...rec, url: `http://127.0.0.1:${port}` };
}

/** Stop whatever we started, if it is still ours. */
function stop(o = {}) {
  const st = stateRead(o);
  if (st && alive(st.pid)) killTree(st.pid);
  stateClear(o);
  return { ok: true, pid: st?.pid || null };
}

/**
 * ensure(o) — reuse a live instance, otherwise prepare and boot with backoff.
 * Small attempt count on purpose: a render box is not a place to loop forever.
 */
async function ensure(o = {}) {
  if (!cfg.enabled()) return { ok: false, reason: "GEV hosting is off (GEV_ENABLED=0)" };

  const st = stateRead(o);
  if (st && alive(st.pid) && await healthy(st.port, o)) {
    return { ok: true, url: `http://127.0.0.1:${st.port}`, port: st.port, pid: st.pid, reused: true };
  }
  if (st) stateClear(o);

  const prep = await prepare(o);
  if (!prep.ok) return { ok: false, reason: prep.reason };

  const attempts = o.attempts || 3;
  let last = "";
  for (let i = 0; i < attempts; i++) {
    const b = await boot({ ...o, dir: prep.dir });
    if (b.ok) return { ...b, installed: prep.installed, cloned: prep.cloned };
    last = b.reason;
    log(o)(`[GEV] boot attempt ${i + 1}/${attempts} failed: ${b.reason}`);
    await (o.sleep || sleep)(cfg.backoffMs(i));
  }
  return { ok: false, reason: `would not start after ${attempts} tries: ${last}` };
}

module.exports = { prepare, pickPort, boot, stop, ensure, alive, healthy, stateRead, stateWrite, stateClear };
