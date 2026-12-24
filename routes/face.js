"use strict";
/**
 * routes/face.js — the HTTP face of the person-finder, for the exe, ride and
 * anything else holding a photo.
 *
 *   POST /api/face/look    { image, source, point } → descriptor + card + question
 *   POST /api/face/answer  { text, image, point }   → yes/no/stop
 *   POST /api/face/frame   { image }                → one watcher round
 *   GET  /api/face/jobs                             → the recent jobs
 *   GET  /api/face/gev                              → sidecar health
 */

const express = require("express");
const face    = require("../face");

const router = express.Router();
const image = (b) => b?.image || b?.base64 || null;
const point = (b) => (Number.isFinite(Number(b?.point?.lat)) && Number.isFinite(Number(b?.point?.lon))
  ? { lat: Number(b.point.lat), lon: Number(b.point.lon), label: b.point.label }
  : null);

router.post("/look", async (req, res) => {
  if (!image(req.body)) return res.status(400).json({ ok: false, error: "image required" });
  const out = await face.start({ image: image(req.body), source: req.body.source || "exe", text: req.body.text || "", point: point(req.body) });
  res.status(out.ok ? 200 : 400).json(out);
});

router.post("/answer", async (req, res) => {
  const out = await face.answer({ text: req.body.text || "", point: point(req.body) });
  res.json(out);
});

router.post("/frame", async (req, res) => {
  const job = face.background.running();
  if (!job) return res.status(404).json({ ok: false, error: "nothing watching" });
  if (!image(req.body)) return res.status(400).json({ ok: false, error: "image required" });
  const rec = face.intake.accept({ image: image(req.body), source: "ride" });
  if (!rec.ok) return res.status(400).json({ ok: false, error: rec.reason });
  const out = await face.background.tick(job.id, { frame: rec });
  res.json({ ...out, report: out.hit ? face.report(out.job, out) : "" });
});

router.get("/jobs", (_req, res) => {
  const job = face.background.running();
  res.json({ ok: true, running: job, intervalS: face.background.INTERVAL_S, maxRuntimeS: face.background.MAX_RUN_S });
});

router.get("/gev", async (_req, res) => {
  res.json(await face.gev.probe());
});

module.exports = router;
