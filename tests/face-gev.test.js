"use strict";
/**
 * tests/face-gev.test.js — the sidecar client against a stub.
 *
 * Proves the camera and place half, AND that every path degrades to a stated
 * reason instead of throwing when the sidecar is unset, dead or slow.
 */
const test = require("node:test");
const assert = require("node:assert");

const gev = require("../face/gev");

const POINT = { lat: 51.5, lon: -0.12, label: "outside the station" };

function stub(routes) {
  return async (url) => {
    const u = new URL(url);
    const hit = routes[u.pathname];
    if (hit === undefined) return { ok: false, status: 404, json: async () => ({}) };
    if (hit === "boom") throw new Error("sidecar dead");
    return { ok: true, json: async () => hit };
  };
}

test("an unset GEV_URL is a stated reason, not a throw", async () => {
  // No URL anywhere: the supervisor is asked to host one and is made to fail
  // fast, so the reason travels back instead of a hang.
  const dead = { url: "", dir: "/nonexistent/gev-dir", stateFile: "/tmp/gev-test-state.json",
    clone: false, log: () => {}, sleep: () => Promise.resolve(), attempts: 1 };
  const out = await gev.card(POINT, dead);
  assert.equal(out.ok, false);
  assert.match(out.reason, /nothing in|cloning is off/);
  assert.equal((await gev.probe(dead)).ok, false);
});

test("a dead sidecar is a stated reason on every call", async () => {
  const f = stub({ "/api/geocode": "boom", "/api/cctv": "boom" });
  assert.equal((await gev.placeAt(51.5, -0.12, { url: "http://g", fetch: f })).ok, false);
  assert.equal((await gev.cameras(51.5, -0.12, { url: "http://g", fetch: f })).ok, false);
  assert.equal((await gev.card(POINT, { url: "http://g", fetch: f })).ok, false);
});

test("a 503 is a reason too, never a throw", async () => {
  const out = await gev.card(POINT, { url: "http://g", fetch: async () => ({ ok: false, status: 503, json: async () => ({}) }) });
  assert.equal(out.ok, false);
  assert.match(out.reason, /503/);
});

test("the card carries place, cameras and the map link", async () => {
  const f = stub({
    "/api/geocode": { results: [{ displayName: "Waterloo Station, London" }] },
    "/api/cctv": { sources: [
      { id: "a", name: "York Road", city: "London", lat: 51.501, lon: -0.121 },
      { id: "b", name: "Far away cam", city: "Leeds", lat: 53.8, lon: -1.5 },
    ] },
    "/api/google/nearby-places": { places: [{ name: "Platform 4" }] },
    "/api/mapillary/status": { configured: false },
  });
  const out = await gev.card(POINT, { url: "http://g", fetch: f });
  assert.equal(out.ok, true);
  assert.equal(out.place, "Waterloo Station, London");
  assert.equal(out.cameras.length, 1, "only the camera inside the radius survives");
  assert.equal(out.cameras[0].name, "York Road");
  assert.equal(out.cameras[0].distanceKm < 2, true);
  assert.deepEqual(out.places, ["Platform 4"]);
  assert.match(out.gevUrl, /51\.5,-0\.12$/);
});

test("cameras sort by distance and are capped at eight", async () => {
  const rows = Array.from({ length: 14 }, (_, i) => ({ id: String(i), name: `cam ${i}`, lat: 51.5 + i * 0.0005, lon: -0.12 }));
  const out = await gev.cameras(51.5, -0.12, { url: "http://g", fetch: stub({ "/api/cctv": { sources: rows } }) });
  assert.equal(out.cameras.length, 8);
  const d = out.cameras.map((c) => c.distanceKm);
  assert.deepEqual(d, [...d].sort((a, b) => a - b));
});

test("no coordinates and a broken geocoder still give a usable card", async () => {
  assert.equal((await gev.card({}, { url: "http://g" })).reason, "no coordinates");
  const f = stub({
    "/api/geocode": "boom",
    "/api/cctv": { sources: [{ name: "York Road", lat: 51.501, lon: -0.121 }] },
    "/api/google/nearby-places": "boom",
  });
  const out = await gev.card(POINT, { url: "http://g", fetch: f });
  assert.equal(out.ok, true);
  assert.equal(out.place, "outside the station", "the label stands in for a failed geocode");
  assert.equal(out.cameras.length, 1);
});
