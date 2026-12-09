"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — WEBSITE REVAMP: job store
//
// One JSON object per prospect, keyed revamp/jobs/<id>.json in the
// same Backblaze B2 bucket persistence.js already uses. One key per
// job (not one big queue file) so the GitHub Action and the Render
// server can both update different jobs at the same moment without
// overwriting each other.
//
// Without B2 configured it falls back to data/revamp/jobs/ on disk
// (fine for local testing; not shared between machines).
//
// STATUS FLOW
//   awaiting_approval → approved → contacting → submitted
//                    ↘ declined          ↘ manual | failed | uncertain
//   (payment, later:  submitted/manual → paid → delivered)
// ═══════════════════════════════════════════════════════════════

const fs     = require("fs");
const path   = require("path");
const crypto = require("crypto");

const LOCAL_DIR = path.join(__dirname, "data", "revamp", "jobs");
const PREFIX    = "revamp/jobs/";

let _p = null;
function persistence() {
  if (_p !== null) return _p;
  try { _p = require("./persistence"); } catch { _p = false; }
  return _p;
}
function useB2() {
  const p = persistence();
  return !!(p && p.isConfigured && p.isConfigured());
}
const keyFor = (id) => `${PREFIX}${id}.json`;

async function getJob(id) {
  if (!id) return null;
  if (useB2()) return await persistence().getJSON(keyFor(id));
  try { return JSON.parse(fs.readFileSync(path.join(LOCAL_DIR, `${id}.json`), "utf8")); }
  catch { return null; }
}

async function putJob(job) {
  if (!job || !job.id) throw new Error("putJob: job.id is required");
  job.updatedAt = new Date().toISOString();
  if (useB2()) {
    const ok = await persistence().putJSON(keyFor(job.id), job);
    if (!ok) throw new Error(`Could not save revamp job ${job.id} to B2.`);
    return job;
  }
  fs.mkdirSync(LOCAL_DIR, { recursive: true });
  fs.writeFileSync(path.join(LOCAL_DIR, `${job.id}.json`), JSON.stringify(job, null, 2));
  return job;
}

async function listJobs({ status } = {}) {
  let jobs = [];
  if (useB2()) {
    const keys = await persistence().listKeys(PREFIX);
    for (let i = 0; i < keys.length; i += 10) {
      const chunk = keys.slice(i, i + 10);
      const got = await Promise.all(chunk.map(k => persistence().getJSON(k.key)));
      jobs.push(...got.filter(Boolean));
    }
  } else if (fs.existsSync(LOCAL_DIR)) {
    for (const f of fs.readdirSync(LOCAL_DIR)) {
      if (!f.endsWith(".json")) continue;
      try { jobs.push(JSON.parse(fs.readFileSync(path.join(LOCAL_DIR, f), "utf8"))); } catch { /* skip bad file */ }
    }
  }
  if (status) {
    const want = new Set(Array.isArray(status) ? status : [status]);
    jobs = jobs.filter(j => want.has(j.status));
  }
  return jobs.sort((a, b) => String(a.createdAt).localeCompare(String(b.createdAt)));
}

async function newJobId() {
  for (let i = 0; i < 20; i++) {
    const id = crypto.randomBytes(2).toString("hex");   // 4 hex chars: easy to type in a WhatsApp reply
    if (!(await getJob(id))) return id;
  }
  return crypto.randomBytes(4).toString("hex");
}

function normName(s) { return String(s || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim(); }
async function findByNameOrId(query, { status } = {}) {
  const q = normName(query);
  if (!q) return null;
  const jobs = await listJobs({ status });
  const byId = jobs.find(j => j.id === q.replace(/\s+/g, ""));
  if (byId) return byId;
  const exact = jobs.filter(j => normName(j.business && j.business.name) === q);
  if (exact.length) return exact[exact.length - 1];
  const partial = jobs.filter(j => normName(j.business && j.business.name).includes(q));
  return partial.length ? partial[partial.length - 1] : null;
}

async function deleteJob(id) {
  if (useB2()) return persistence().deleteRemote(keyFor(id));
  try { fs.unlinkSync(path.join(LOCAL_DIR, `${id}.json`)); } catch { /* already gone */ }
  return true;
}

function hostOf(url) {
  try { return new URL(url).hostname.replace(/^www\./, "").toLowerCase(); } catch { return ""; }
}

module.exports = { getJob, putJob, listJobs, newJobId, findByNameOrId, deleteJob, hostOf, normName };
