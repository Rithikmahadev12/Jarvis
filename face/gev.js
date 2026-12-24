"use strict";
/**
 * face/gev.js — the ground half, through a God's Eye View sidecar.
 *
 * GEV is a geospatial console: geocoder, public agency cameras, places,
 * street-level imagery. It has no face code of its own, which is the whole
 * reason this module only ever asks it where things ARE.
 *
 * Every call is a timeout and a shrug. Sidecar down, GEV_URL unset, 503 — the
 * card comes back with a reason and the rest of Jarvis never notices.
 */

const supervisor = require("../gev/supervisor");

const TIMEOUT_MS = Number(process.env.GEV_TIMEOUT_MS) || 8000;
const RADIUS_KM  = Number(process.env.GEV_CAMERA_RADIUS_KM) || 2;

// opts.url → GEV_URL → the instance we last had up. Empty means "ask the
// supervisor to start one", which is what resolveBase below is for.
const base = (opts) => String(
  opts.url != null ? opts.url : (process.env.GEV_URL || supervisor.cachedUrl())
).replace(/\/+$/, "");

/**
 * resolveBase(opts) — a URL to talk to, hosting the instance when nobody else
 * is. Never throws: the reason travels back so a caller can state it.
 */
async function resolveBase(opts = {}) {
  const b = base(opts);
  if (b) return { ok: true, url: b };
  const started = await supervisor.ensure(opts);
  return started.ok ? { ok: true, url: started.url } : { ok: false, reason: started.reason };
}

async function call(url, opts) {
  const doFetch = opts.fetch || fetch;
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), TIMEOUT_MS);
  try {
    const r = await doFetch(url, { signal: ctl.signal, headers: { accept: "application/json" } });
    if (!r.ok) return { ok: false, reason: `GET ${url.pathname || ""} ${r.status}` };
    return { ok: true, body: await r.json() };
  } catch (e) {
    return { ok: false, reason: e.name === "AbortError" ? "sidecar timed out" : e.message };
  } finally { clearTimeout(t); }
}

function km(a, b, c, d) {
  const R = 6371, rad = (x) => (x * Math.PI) / 180;
  const dLat = rad(c - a), dLon = rad(d - b);
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(rad(a)) * Math.cos(rad(c)) * Math.sin(dLon / 2) ** 2;
  return Math.round(2 * R * Math.asin(Math.sqrt(h)) * 10) / 10;
}

/** Is the sidecar reachable and answering? */
async function probe(opts = {}) {
  const res = await resolveBase(opts);
  if (!res.ok) return res;
  const b = res.url;
  const r = await call(new URL("/api/mapillary/status", b), { ...opts, url: b });
  return r.ok ? { ok: true, url: b } : { ok: false, reason: `instance unreachable: ${r.reason}` };
}

/** Place name for a point. */
async function placeAt(lat, lon, opts = {}) {
  const b = base(opts);
  if (!b || !Number.isFinite(lat) || !Number.isFinite(lon)) return { ok: false, reason: "no point or no sidecar" };
  const u = new URL("/api/geocode", b);
  u.searchParams.set("q", `${lat},${lon}`);
  u.searchParams.set("limit", "1");
  const r = await call(u, opts);
  if (!r.ok) return r;
  const row = (r.body?.results || r.body?.places || r.body?.rows || [])[0];
  return row ? { ok: true, place: String(row.displayName || row.name || row.label || "").slice(0, 200) } : { ok: false, reason: "no place name" };
}

/** Nearby places, for context (a station, a shop, a street). */
async function nearby(lat, lon, opts = {}) {
  const b = base(opts);
  if (!b || !Number.isFinite(lat) || !Number.isFinite(lon)) return { ok: false, reason: "no point or no sidecar" };
  const u = new URL("/api/google/nearby-places", b);
  u.searchParams.set("lat", String(lat));
  u.searchParams.set("lon", String(lon));
  u.searchParams.set("radius", String(RADIUS_KM * 1000));
  const r = await call(u, opts);
  if (!r.ok) return r;
  const rows = r.body?.places || r.body?.results || [];
  return { ok: true, places: rows.slice(0, 5).map((p) => String(p.name || p.displayName || "").slice(0, 80)).filter(Boolean) };
}

/** Public cameras within the radius, with the distance already worked out. */
async function cameras(lat, lon, opts = {}) {
  const b = base(opts);
  if (!b || !Number.isFinite(lat) || !Number.isFinite(lon)) return { ok: false, reason: "no point or no sidecar" };
  const u = new URL("/api/cctv", b);
  u.searchParams.set("lat", String(lat));
  u.searchParams.set("lon", String(lon));
  u.searchParams.set("radius", String(RADIUS_KM));
  u.searchParams.set("limit", "12");
  const r = await call(u, opts);
  if (!r.ok) return r;
  const rows = r.body?.sources || r.body?.items || r.body?.cameras || r.body?.rows || [];
  const near = rows
    .filter((c) => Number.isFinite(Number(c.lat)) && Number.isFinite(Number(c.lon)))
    .map((c) => ({
      name: String(c.name || "camera").slice(0, 80),
      city: String(c.city || "").slice(0, 60),
      provider: String(c.provider || "").slice(0, 40),
      lat: Number(c.lat), lon: Number(c.lon),
      distanceKm: km(lat, lon, Number(c.lat), Number(c.lon)),
    }))
    .filter((c) => c.distanceKm <= RADIUS_KM)
    .sort((a, b2) => a.distanceKm - b2.distanceKm);
  return { ok: true, cameras: near.slice(0, 8) };
}

/**
 * card({ lat, lon, label }, opts) → { ok, place, cameras, places, gevUrl } or
 * { ok:false, reason }. Everything in here is best-effort except the reason.
 */
async function card(point = {}, opts = {}) {
  const lat = Number(point.lat), lon = Number(point.lon);
  if (!Number.isFinite(lat) || !Number.isFinite(lon)) return { ok: false, reason: "no coordinates" };
  const res = await resolveBase(opts);
  if (!res.ok) return { ok: false, reason: res.reason };
  const b = res.url;
  const o2 = { ...opts, url: b };
  const [p, c, n] = [await placeAt(lat, lon, o2), await cameras(lat, lon, o2), await nearby(lat, lon, o2)];
  if (!p.ok && !c.ok && !n.ok) return { ok: false, reason: p.reason };
  return {
    ok: true,
    place: p.ok ? p.place : String(point.label || "").slice(0, 200),
    cameras: c.ok ? c.cameras : [],
    places: n.ok ? n.places : [],
    gevUrl: `${b}/#${lat},${lon}`,
  };
}

module.exports = { probe, placeAt, cameras, nearby, card, base, resolveBase, RADIUS_KM };
