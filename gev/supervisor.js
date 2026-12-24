"use strict";
/**
 * gev/supervisor.js — the one handle the rest of Jarvis talks to.
 *
 * A session asks ensure() for a URL before it needs one. When the last session
 * lets go, an idle timer stops the instance, because GEV plus its Cesium assets
 * has no business staying resident on a small box. GEV_URL wins outright: if
 * somebody else runs one, this never spawns anything.
 */

const cfg  = require("./config");
const host = require("./host");

let cache = { url: "", at: 0 };
let idleTimer = null;
let holds = 0;

/** The last URL that answered, for display when a live call is not worth it. */
function cachedUrl() { return cache.url || cfg.externalUrl(); }
function isExternal() { return cfg.external(); }

function armIdle(o = {}) {
  const ms = cfg.idleMs();
  if (idleTimer) clearTimeout(idleTimer);
  if (!ms) return;
  idleTimer = setTimeout(() => { if (holds === 0) host.stop(o).catch?.(() => {}); }, ms);
  idleTimer.unref?.();
}

/** ensure(o) → { ok, url } or { ok:false, reason }. */
async function ensure(o = {}) {
  if (cfg.external()) return { ok: true, url: cfg.externalUrl(), external: true };
  const r = await host.ensure(o);
  if (r.ok) { cache = { url: r.url, at: Date.now() }; armIdle(o); }
  return r;
}

/** Hold it open for the length of a session; release stops the idle clock. */
function hold() { holds += 1; if (idleTimer) { clearTimeout(idleTimer); idleTimer = null; } return () => release(); }
function release() { holds = Math.max(0, holds - 1); if (holds === 0) armIdle(); }

function status(o = {}) {
  if (cfg.external()) return { mode: "external", url: cfg.externalUrl(), running: true };
  const st = host.stateRead(o);
  const running = !!(st && host.alive(st.pid));
  return { mode: "hosted", url: running ? `http://127.0.0.1:${st.port}` : cache.url, running, holds, enabled: cfg.enabled() };
}

function stop(o = {}) {
  if (idleTimer) { clearTimeout(idleTimer); idleTimer = null; }
  cache = { url: "", at: 0 };
  return host.stop(o);
}

module.exports = { ensure, cachedUrl, isExternal, hold, release, status, stop };
