"use strict";
// Hand-off for the desktop cat. The cat sends an approved business idea here; the server runs the build
// turn in the background and keeps a small log, so the cat can be closed right after the hand-off and
// report what happened the next time it opens.
//
//   POST /api/cat/build  { prompt, title, sessionId?, userName?, userTitle? }  -> { ok, jobId }   (returns at once)
//   GET  /api/cat/jobs                                                         -> { jobs: [...] }  (newest first)
//
// The build turn is an ordinary /api/chat call made from this process, so every existing gate still applies:
// improve_earning shows its Allow card, and money moves only through the wallet's own cards.

const fs = require("fs");
const path = require("path");
const crypto = require("crypto");

const FILE = path.join(__dirname, "data", "cat-jobs.json");
const MAX_JOBS = 20;
const TURN_TIMEOUT_MS = 15 * 60 * 1000;
const MAX_PROMPT_CHARS = 8000;

function loadJobs() {
  try {
    const stored = JSON.parse(fs.readFileSync(FILE, "utf8"));
    if (!Array.isArray(stored)) return [];
    for (const job of stored) {
      if (job.status === "running") {          // the server restarted mid-turn
        job.status = "interrupted";
        job.finishedAt = Date.now();
        job.summary = "The server restarted while this was running, so it stopped. Ask Jarvis to continue.";
      }
    }
    return stored;
  } catch {
    return [];
  }
}

let jobs = loadJobs();

function saveJobs() {
  try {
    fs.mkdirSync(path.dirname(FILE), { recursive: true });
    const tmp = FILE + ".tmp";
    fs.writeFileSync(tmp, JSON.stringify(jobs.slice(-MAX_JOBS)));
    fs.renameSync(tmp, FILE);
  } catch (e) {
    console.warn("[CAT-JOBS] could not save job log:", e.message);
  }
}

function publicJob(job) {
  return {
    id: job.id, title: job.title, status: job.status,
    startedAt: job.startedAt, finishedAt: job.finishedAt || null, summary: job.summary || "",
  };
}

async function runTurn(job, body, port) {
  try {
    const res = await fetch(`http://127.0.0.1:${port}/api/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(TURN_TIMEOUT_MS),
    });
    const data = await res.json().catch(() => ({}));
    const reply = String(data.reply || data.message || "").trim();
    if (!res.ok) {
      job.status = "failed";
      job.summary = `The server answered ${res.status}. ${reply || String(data.error || "")}`.trim();
    } else if (!reply) {
      job.status = "failed";
      job.summary = "Jarvis finished its turn without saying anything. Check the server log.";
    } else {
      job.status = "done";
      job.summary = reply.slice(0, 1500);
    }
  } catch (e) {
    job.status = "failed";
    job.summary = `The build turn failed: ${String(e.message || e).slice(0, 300)}`;
  }
  job.finishedAt = Date.now();
  saveJobs();
  console.log(`[CAT-JOBS] ${job.id} ${job.status}: ${job.title}`);
}

function mount(app, opts = {}) {
  const port = () => opts.port || process.env.PORT || 3000;

  app.post("/api/cat/build", (req, res) => {
    const prompt = String(req.body?.prompt || "").trim();
    if (!prompt) return res.status(400).json({ error: "prompt required" });
    if (prompt.length > MAX_PROMPT_CHARS) return res.status(413).json({ error: "prompt too long" });
    const running = jobs.find(j => j.status === "running");
    if (running) return res.status(409).json({ error: "busy", jobId: running.id, title: running.title });

    const job = {
      id: crypto.randomBytes(5).toString("hex"),
      title: String(req.body?.title || "business idea").slice(0, 80),
      status: "running", startedAt: Date.now(), finishedAt: null, summary: "",
    };
    jobs.push(job);
    jobs = jobs.slice(-MAX_JOBS);
    saveJobs();

    const body = {
      message: prompt,
      sessionId: String(req.body?.sessionId || "jarvis-cat").slice(0, 80),
      userName: String(req.body?.userName || "").slice(0, 80) || undefined,
      userTitle: String(req.body?.userTitle || "").slice(0, 20) || undefined,
      source: "cat-job",
    };
    runTurn(job, body, port());                  // not awaited: the cat gets its answer now
    return res.json({ ok: true, jobId: job.id });
  });

  app.get("/api/cat/jobs", (req, res) => {
    res.json({ jobs: jobs.slice().reverse().slice(0, 10).map(publicJob) });
  });
}

module.exports = { mount };
