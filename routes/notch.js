"use strict";
// Island tools that act on his GitHub account: the workflow list, and the
// dispatch that fires one run. The token is the one update.js already spends
// on self-updating, so nothing new is stored.
//
// Only the repository owner may dispatch. The check is a real GET /user with
// the token compared against the owner part of GITHUB_REPO, cached briefly so
// a list refresh doesn't burn a request per row.

const express = require("express");
const router = express.Router();

const API = "https://api.github.com";
const TOKEN = (process.env.GITHUB_TOKEN || process.env.GH_TOKEN || "").trim();
const REPO = (process.env.GITHUB_REPO || "").trim();
const OWNER = (REPO.split("/")[0] || "").trim();

let _who = null;             // { login, isOwner, at }
const WHO_TTL = 5 * 60 * 1000;

function repoParts() {
  const [owner, name] = REPO.split("/");
  return { owner: owner || "", name: name || "" };
}

async function gh(path, init = {}) {
  const res = await fetch(API + path, {
    ...init,
    headers: {
      Authorization: `Bearer ${TOKEN}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "jarvis-notch",
      ...(init.headers || {}),
    },
  });
  let body = null;
  try { body = await res.json(); } catch { body = null; }
  return { status: res.status, ok: res.ok, body };
}

async function identity() {
  if (!TOKEN) return { login: "", isOwner: false, why: "no GITHUB_TOKEN on the server" };
  if (_who && Date.now() - _who.at < WHO_TTL) return _who.value;
  let value;
  try {
    const me = await gh("/user");
    if (!me.ok || !me.body || !me.body.login) {
      value = { login: "", isOwner: false, why: `token rejected (${me.status})` };
    } else {
      const login = String(me.body.login);
      value = { login, isOwner: !!OWNER && login.toLowerCase() === OWNER.toLowerCase(),
                why: "" };
    }
  } catch (e) {
    value = { login: "", isOwner: false, why: `GitHub unreachable (${e.message})` };
  }
  _who = { value, at: Date.now() };
  return value;
}

// The notch shows the account and whether it may run anything.
router.get("/github/whoami", async (req, res) => {
  const me = await identity();
  res.json({ login: me.login, owner: OWNER, isOwner: me.isOwner, why: me.why || "" });
});

router.get("/github/workflows", async (req, res) => {
  const { owner, name } = repoParts();
  if (!owner || !name) return res.status(500).json({ error: "GITHUB_REPO is not set" });
  const me = await identity();
  if (!me.isOwner) {
    return res.status(403).json({ error: me.why || `${me.login || "this account"} is not the owner of ${REPO}` });
  }
  try {
    const out = await gh(`/repos/${owner}/${name}/actions/workflows?per_page=50`);
    if (!out.ok) return res.status(502).json({ error: `GitHub said ${out.status}` });
    const items = (out.body?.workflows || []).map(w => ({
      id: w.id, name: w.name, path: w.path, state: w.state,
      file: String(w.path || "").split("/").pop(),
    }));
    res.json({ owner, repo: name, workflows: items });
  } catch (e) {
    res.status(502).json({ error: e.message });
  }
});

router.post("/github/dispatch", async (req, res) => {
  const { owner, name } = repoParts();
  if (!owner || !name) return res.status(500).json({ error: "GITHUB_REPO is not set" });
  const workflow = String(req.body?.workflow || "").trim();
  const ref = String(req.body?.ref || "").trim();
  if (!workflow) return res.status(400).json({ error: "Missing workflow" });
  const me = await identity();
  if (!me.isOwner) {
    return res.status(403).json({ error: me.why || `${me.login || "this account"} is not the owner of ${REPO}` });
  }

  // Accept either a file name, a full path, or the numeric id the list returns.
  let file = workflow;
  if (/^\d+$/.test(workflow)) {
    try {
      const list = await gh(`/repos/${owner}/${name}/actions/workflows?per_page=50`);
      const hit = (list.body?.workflows || []).find(w => String(w.id) === workflow);
      if (!hit) return res.status(404).json({ error: `No workflow with id ${workflow}` });
      file = hit.path;
    } catch (e) {
      return res.status(502).json({ error: e.message });
    }
  }
  if (!file.includes("/")) file = `.github/workflows/${file}`;

  try {
    const out = await gh(`/repos/${owner}/${name}/actions/workflows/${encodeURIComponent(file)}/dispatches`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ref: ref || undefined }),
    });
    if (out.status === 204 || out.ok) return res.json({ ok: true, workflow: file });
    res.status(502).json({ error: out.body?.message || `GitHub said ${out.status}` });
  } catch (e) {
    res.status(502).json({ error: e.message });
  }
});

module.exports = router;
