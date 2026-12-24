"use strict";
/**
 * tests/face.test.js — offline, fixture-driven.
 *
 * Proves, without a network, a camera or a key:
 *   intake takes the four surfaces and refuses junk, and dedupes the same frame
 *   a descriptor parses, drops unknown keys, and a thin one is rejected
 *   a strong pair hits, a weak pair is unsure, an unrelated pair is not
 *   the gate refuses a watch with no id, and a yes cannot fire twice
 *   a job stops on the phrase, on the runtime cap and on a match
 */
const test = require("node:test");
const assert = require("node:assert");

const intake   = require("../face/intake");
const vision   = require("../face/vision");
const match    = require("../face/match");
const gate     = require("../approval-gate");
const bg       = require("../face/background");

const JPEG = Buffer.concat([Buffer.from([0xff, 0xd8, 0xff, 0xe0]), Buffer.alloc(600, 7)]);
const PNG  = Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47]), Buffer.alloc(600, 3)]);

const TARGET = {
  hair: "short black hair", clothing: "grey hoodie and dark jeans",
  accessories: "round glasses, grey beanie", build: "tall, slim",
  ageBand: "20s", marks: "small tattoo on left wrist", colours: "grey, black",
  phrase: "tall slim man, grey hoodie, beanie and round glasses",
};
const SAME = {
  hair: "short black hair", clothing: "grey hoodie, dark jeans",
  accessories: "round glasses and a grey beanie", build: "tall and slim",
  ageBand: "20s", colours: "grey and black",
};
const OTHER = {
  hair: "long blonde hair", clothing: "red summer dress", accessories: "none",
  build: "short, heavy", ageBand: "40s", colours: "red, white",
};

// ── intake ──────────────────────────────────────────────────────────────────
test("intake accepts every surface and hashes the bytes", () => {
  for (const source of ["whatsapp", "exe", "ride", "api"]) {
    const rec = intake.accept({ image: JPEG, source });
    assert.equal(rec.ok, true, source);
    assert.equal(rec.mime, "image/jpeg");
    assert.equal(rec.source, source);
    assert.equal(rec.hash.length, 32);
  }
});

test("intake takes a data URL and a bare base64 string", () => {
  assert.equal(intake.accept({ image: `data:image/png;base64,${PNG.toString("base64")}` }).mime, "image/png");
  assert.equal(intake.accept({ image: JPEG.toString("base64") }).ok, true);
});

test("intake refuses junk and refuses oversize", () => {
  assert.equal(intake.accept({ image: "hello" }).ok, false);
  assert.equal(intake.accept({ image: Buffer.from([1, 2, 3, 4]) }).ok, false);
  assert.match(intake.accept({ image: Buffer.concat([JPEG, Buffer.alloc(intake.MAX_BYTES, 1)]) }).reason, /too large/);
});

test("intake dedupes the same frame", () => {
  const a = intake.accept({ image: Buffer.concat([JPEG, Buffer.from("same")]) });
  const b = intake.accept({ image: Buffer.concat([JPEG, Buffer.from("same")]) });
  assert.equal(a.hash, b.hash);
  assert.equal(b.dup, true);
});

// ── vision ──────────────────────────────────────────────────────────────────
test("a good descriptor parses and unknown keys are dropped", () => {
  const d = vision.parseDescriptor(JSON.stringify({ ...TARGET, monkeys: "yes" }));
  assert.equal(d.clothing, "grey hoodie and dark jeans");
  assert.equal(d.monkeys, undefined);
  assert.equal(d.phrase.length > 0, true);
});

test("a fenced or chatty reply still parses", () => {
  const d = vision.parseDescriptor("Here you go:\n```json\n" + JSON.stringify(TARGET) + "\n```");
  assert.ok(d && d.hair);
});

test("a thin descriptor is rejected, and so is prose", () => {
  assert.equal(vision.parseDescriptor(JSON.stringify({ hair: "black" })), null);
  assert.equal(vision.parseDescriptor("I think it is a man"), null);
});

test("describe falls through a dead Gemini onto the sandbox", async () => {
  const out = await vision.describe({ base64: "x", mime: "image/jpeg" }, {
    geminiKey: "k",
    fetch: async (url) => (url.includes("generativelanguage")
      ? { ok: false, status: 429, json: async () => ({}) }
      : { ok: true, json: async () => ({ response: JSON.stringify(SAME) }) }),
  });
  assert.equal(out.ok, true);
  assert.equal(out.engine, "moondream");
});

// ── match ───────────────────────────────────────────────────────────────────
test("three verdicts, and the unsure band is reachable", () => {
  assert.equal(match.compare(TARGET, SAME).verdict, "hit");
  assert.equal(match.compare(TARGET, { ...TARGET, hair: "long brown hair", clothing: "blue coat", accessories: "nothing" }).verdict, "unsure");
  assert.equal(match.compare(TARGET, OTHER).verdict, "no");
});

test("a missing field does not count for or against", () => {
  const s1 = match.score(TARGET, SAME);
  const s2 = match.score(TARGET, { ...SAME, marks: undefined, colours: undefined });
  assert.ok(Math.abs(s1 - s2) < 0.2);
  assert.equal(match.score(TARGET, null), 0);
});

// ── gate ────────────────────────────────────────────────────────────────────
test("a watch request needs an id and a descriptor", () => {
  assert.equal(gate.requestWatch({ descriptor: TARGET }).ok, false);
  assert.equal(gate.requestWatch({ subjectId: "h1" }).ok, false);
  assert.equal(gate.requestWatch({ subjectId: "h1", descriptor: TARGET }).ok, true);
});

test("yes and no both parse, with and without an id", () => {
  const req = gate.requestWatch({ subjectId: "h2", descriptor: TARGET, phrase: "p" });
  assert.deepEqual(gate.parseWatch(`yes ${req.id}`), { choice: "yes", ids: [req.id], all: false });
  assert.equal(gate.parseWatch("no").choice, "no");
  assert.equal(gate.parseWatch("keep watching").choice, "yes");
  assert.equal(gate.parseWatch("call ab12"), null);
});

test("a yes decides once and cannot fire twice", () => {
  const req = gate.requestWatch({ subjectId: "h3", descriptor: TARGET });
  const one = gate.decideWatch({ id: req.id, choice: "yes" });
  assert.equal(one.ok, true);
  assert.equal(one.twice, undefined);
  const two = gate.decideWatch({ id: req.id, choice: "yes" });
  assert.equal(two.twice, true);
  assert.equal(gate.decideWatch({ id: "nope", choice: "yes" }).ok, false);
});

// ── background ──────────────────────────────────────────────────────────────
function frameFor(d) {
  return {
    base64: "x", mime: "image/jpeg",
    fetch: async (url) => ({ ok: true, json: async () => (url.includes("generativelanguage")
      ? { candidates: [{ content: { parts: [{ text: JSON.stringify(d) }] } }] } : {}) }),
  };
}
function clearJobs() { try { require("fs").rmSync(bg.JOBS); } catch { /* none */ } }

test("a job refuses to start without consent", () => {
  clearJobs();
  assert.equal(bg.start({ targetId: "t", descriptor: TARGET }).ok, false);
  assert.equal(bg.start({ consentId: "c", descriptor: TARGET }).ok, false);
  assert.equal(bg.start({ consentId: "c", targetId: "t" }).ok, false);
  assert.equal(bg.start({ consentId: "c", targetId: "t", descriptor: TARGET }).ok, true);
  clearJobs();
});

test("a second job cannot open while one runs", () => {
  clearJobs();
  const a = bg.start({ consentId: "c", targetId: "t", descriptor: TARGET });
  assert.equal(a.ok, true);
  assert.match(bg.start({ consentId: "c", targetId: "t2", descriptor: TARGET }).reason, /already watching/);
  clearJobs();
});

test("a match closes the job", async () => {
  clearJobs();
  const { job } = bg.start({ consentId: "c", targetId: "t", descriptor: TARGET });
  const f = frameFor(SAME);
  const out = await bg.tick(job.id, { frame: f }, { fetch: f.fetch, geminiKey: "k" });
  assert.equal(out.ok, true);
  assert.ok(out.hit);
  assert.equal(out.job.status, "hit");
  clearJobs();
});

test("no frame is a skip, not a stop", async () => {
  clearJobs();
  const { job } = bg.start({ consentId: "c", targetId: "t", descriptor: TARGET });
  const out = await bg.tick(job.id, {}, {});
  assert.equal(out.job.status, "running");
  assert.equal(out.skipped, "no frame");
  clearJobs();
});

test("the runtime cap closes the job", async () => {
  clearJobs();
  let t = 1000;
  const opts = { now: () => t };
  const { job } = bg.start({ consentId: "c", targetId: "t", descriptor: TARGET, cfg: { maxRuntimeS: 30 } }, opts);
  t += 31 * 1000;
  const out = await bg.tick(job.id, {}, opts);
  assert.equal(out.job.status, "expired");
  clearJobs();
});

test("the stop phrase is narrow", () => {
  assert.equal(bg.parseStop("stop watching"), true);
  assert.equal(bg.parseStop("stop looking for him"), true);
  assert.equal(bg.parseStop("stop the search"), true);
  assert.equal(bg.parseStop("stop"), false);
  assert.equal(bg.parseStop("call him"), false);
});

test("the interval cannot go below the hard floor", () => {
  assert.equal(bg.intervalMs({ intervalS: 2 }), bg.HARD_INTERVAL_S * 1000);
  assert.equal(bg.intervalMs({ intervalS: 120 }), 120 * 1000);
});
