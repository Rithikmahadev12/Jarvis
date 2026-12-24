"use strict";
/**
 * tests/gev-host.test.js — the host against a stub tree.
 *
 * A fake GEV is a package.json plus a seven line server: that is enough to
 * prove the clone is skipped, the install happens once, the port is picked
 * free, /health gates readiness, a crash comes back and stop really kills it.
 */
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const { spawn } = require("child_process");

const host = require("../gev/host");
const sup  = require("../gev/supervisor");

function sandbox() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "gevhost-"));
  const dir = path.join(root, "gev");
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, "package.json"), JSON.stringify({ name: "fake-gev", scripts: { start: "node srv.js" } }));
  fs.writeFileSync(path.join(dir, "srv.js"), `
const http = require("http");
const port = Number(process.env.PORT) || 0;
const s = http.createServer((req, res) => {
  if (req.url === "/health") { res.writeHead(200); return res.end("ok"); }
  res.writeHead(404); res.end();
});
s.listen(port, "127.0.0.1");
`);
  const stateFile = path.join(root, "state.json");
  return { root, dir, stateFile, opts: {
    dir, stateFile, log: () => {}, pollMs: 60, probeTimeoutMs: 500, attempts: 2, sleep: () => Promise.resolve(),
    spawnFn: (cmd, args, o) => spawn(process.execPath, ["srv.js"], o),
    installImpl: async (d) => { fs.mkdirSync(path.join(d, "node_modules"), { recursive: true }); return { ok: true }; },
  } };
}

const realEnv = { ...process.env };
test.afterEach(() => {
  process.env = { ...realEnv };
});

function clean(sb) {
  host.stop(sb.opts);
  try { fs.rmSync(sb.root, { recursive: true, force: true }); } catch { /* best effort */ }
}

async function up(sb) {
  const r = await host.ensure(sb.opts);
  assert.ok(r.ok, `should have started: ${r.reason}`);
  return r;
}

test("an existing directory is never re-cloned", async () => {
  const sb = sandbox();
  let clones = 0;
  const r = await host.prepare({ ...sb.opts, cloneImpl: async () => { clones += 1; return { ok: true } } });
  assert.ok(r.ok);
  assert.equal(clones, 0);
  clean(sb);
});

test("install runs once across two ensures, and the port is free", async () => {
  const sb = sandbox();
  let installs = 0;
  const opts = { ...sb.opts, installImpl: async (d) => { installs += 1; fs.mkdirSync(path.join(d, "node_modules"), { recursive: true }); return { ok: true }; } };
  const first = await host.ensure(opts);
  assert.ok(first.ok, first.reason);
  const second = await host.ensure(opts);
  assert.ok(second.ok, second.reason);
  assert.equal(installs, 1);
  assert.ok(first.port > 0);
  assert.equal(second.port, first.port);
  clean(sb);
});

test("readiness is gated on a real /health answer", async () => {
  const sb = sandbox();
  const r = await up(sb);
  assert.equal(await host.healthy(r.port), true);
  clean(sb);
});

test("a crash is restarted on the next ensure", async () => {
  const sb = sandbox();
  const first = await up(sb);
  process.kill(first.pid);
  await new Promise((r) => setTimeout(r, 120));
  const second = await host.ensure(sb.opts);
  assert.ok(second.ok, second.reason);
  assert.notEqual(second.pid, first.pid);
  clean(sb);
});

test("stop kills the child and clears the state file", async () => {
  const sb = sandbox();
  const r = await up(sb);
  host.stop(sb.opts);
  await new Promise((res) => setTimeout(res, 150));
  assert.equal(host.alive(r.pid), false);
  assert.equal(host.stateRead(sb.opts), null);
  clean(sb);
});

test("a broken clone fails with a reason, not a hang", async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "gevbad-"));
  const r = await host.ensure({
    dir: path.join(root, "gev"), stateFile: path.join(root, "s.json"), log: () => {},
    sleep: () => Promise.resolve(), attempts: 1,
    cloneImpl: async () => ({ ok: false, reason: "no network" }),
  });
  assert.equal(r.ok, false);
  assert.match(r.reason, /clone failed: no network/);
  fs.rmSync(root, { recursive: true, force: true });
});

test("a failing install fails with a reason", async () => {
  const sb = sandbox();
  const r = await host.ensure({ ...sb.opts, installImpl: async () => ({ ok: false, reason: "npm ERR! 403" }) });
  assert.equal(r.ok, false);
  assert.match(r.reason, /install failed: npm ERR! 403/);
  clean(sb);
});

test("GEV_ENABLED=0 hosts nothing", async () => {
  process.env.GEV_ENABLED = "0";
  const r = await host.ensure({ log: () => {} });
  assert.equal(r.ok, false);
  assert.match(r.reason, /GEV_ENABLED=0/);
});

test("GEV_URL wins and the supervisor never spawns", async () => {
  process.env.GEV_URL = "http://example.test:4173/";
  const r = await sup.ensure({});
  assert.ok(r.ok);
  assert.equal(r.url, "http://example.test:4173");
  assert.equal(r.external, true);
  assert.equal(sup.cachedUrl(), "http://example.test:4173");
  assert.equal(sup.status().mode, "external");
});

test("the supervisor holds and releases without spawning twice", async () => {
  const sb = sandbox();
  const r = await sup.ensure(sb.opts);
  assert.ok(r.ok, r.reason);
  const off = sup.hold();
  const again = await sup.ensure(sb.opts);
  assert.equal(again.url, r.url);
  off();
  sup.stop(sb.opts);
  clean(sb);
});
