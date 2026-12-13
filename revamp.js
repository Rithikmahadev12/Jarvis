"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — WEBSITE REVAMP (server side)
//
// What the cat / WhatsApp / the web app call. The heavy lifting runs
// in GitHub Actions (scripts/revamp-build.js, scripts/revamp-send.js);
// this file only:
//   • starts those workflows (GitHub workflow_dispatch)
//   • reads WhatsApp "yes <code>" / "no <code>" replies and flips jobs
//   • makes the Solana Pay link and delivers the site after payment
// ═══════════════════════════════════════════════════════════════

const fs   = require("fs");
const path = require("path");
const Config = require("./revamp-config");
const Store  = require("./revamp-store");

let _fetch = (...a) => fetch(...a);
function setFetch(fn) { _fetch = fn; }

// ── START A WORKFLOW ─────────────────────────────────────────────
async function dispatch(workflowFile, inputs = {}) {
  const c = Config.cfg();
  const token = Config.githubToken();
  if (!token) return { ok: false, error: "No GitHub token found (GITHUB_DISPATCH_TOKEN, GITHUB_TOKEN or GITHUB_BOUNTY_TOKEN)." };
  if (!c.repo) return { ok: false, error: "GITHUB_REPO is not set (expected owner/repo)." };
  const clean = Object.fromEntries(Object.entries(inputs).filter(([, v]) => v !== undefined && v !== null && String(v) !== "").map(([k, v]) => [k, String(v)]));
  const res = await _fetch(`https://api.github.com/repos/${c.repo}/actions/workflows/${encodeURIComponent(workflowFile)}/dispatches`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "jarvis-revamp", "Content-Type": "application/json",
    },
    body: JSON.stringify({ ref: c.branch, inputs: clean }),
  });
  if (res.status === 204) return { ok: true };
  let detail = "";
  try { detail = (await res.json()).message || ""; } catch { /* ignore */ }
  const hint = res.status === 404 ? " (workflow file not found on that branch, or the token can't see the repo)"
    : res.status === 403 || res.status === 401 ? " (token needs Actions: read and write on this repo)" : "";
  return { ok: false, error: `GitHub ${res.status}: ${detail}${hint}` };
}

async function dispatchBuild({ industry, city, count } = {}) {
  const c = Config.cfg();
  const ind = industry || c.defaultIndustry;
  const cty = city || c.defaultCity;
  if (!cty) return { ok: false, needCity: true, error: "Which city should I search? (Or set REVAMP_DEFAULT_CITY.)" };
  const n = Math.min(Number(count) || c.batchSize, c.maxPerRun);
  const r = await dispatch(c.workflowBuild, { industry: ind, city: cty, count: n });
  return { ...r, industry: ind, city: cty, count: n };
}
async function dispatchSend() { return dispatch(Config.cfg().workflowSend, {}); }

// ── APPROVALS ────────────────────────────────────────────────────
const FILLERS = new Set(["it", "and", "please", "pls", "thanks", "thank", "you", "them", "both"]);

/**
 * Pure. Strict on purpose: sending to a real business must never come from a stray word.
 * Accepts only  "<yes|no> <code> [<code>…]"  or  "<yes|no> all"  (plus polite filler).
 * Returns { decision, all, codes } or null.
 */
function parseApproval(text) {
  const t = String(text || "").trim().toLowerCase();
  const m = t.match(/^(yes|yep|yeah|yup|send|send it|approve|approved|no|nope|nah|skip|pass|decline)\b[\s,:-]*(.*)$/i);
  if (!m) return null;
  const decision = /^(no|nope|nah|skip|pass|decline)$/i.test(m[1]) ? "no" : "yes";
  const tokens = (m[2] || "").replace(/[,.!&]/g, " ").split(/\s+/).filter(Boolean);
  if (!tokens.length) return null;                       // a bare "yes"/"no" is never enough
  const codes = [];
  let all = false;
  for (const tok of tokens) {
    if (tok === "all") all = true;
    else if (/^[0-9a-f]{4}$/.test(tok)) codes.push(tok);
    else if (!FILLERS.has(tok)) return null;             // any other word → not an approval
  }
  if (!all && !codes.length) return null;
  return { decision, all, codes };
}

async function awaiting() { return Store.listJobs({ status: "awaiting_approval" }); }

async function approveJobs(jobs, decision) {
  const done = [];
  for (const job of jobs) {
    if (job.status !== "awaiting_approval") continue;
    if (decision === "yes") {
      job.status = "approved";
      job.approvedAt = new Date().toISOString();
      await Store.putJob(job);
    } else {
      job.status = "declined";
      job.declinedAt = new Date().toISOString();
      await Store.putJob(job);
      await tearDownPreview(job);
    }
    done.push(job);
  }
  return done;
}

async function tearDownPreview(job) {
  try {
    const V = require("./revamp-vercel");
    if (!job.vercel || !job.vercel.projectId) return "I have no record of its Vercel project; delete it in the Vercel dashboard.";
    const acct = V.accountByIndex(job.vercel.accountIndex);
    if (!acct) return `VERCEL_TOKEN${job.vercel.accountIndex > 1 ? job.vercel.accountIndex : ""} isn't set on this server.`;
    const r = await V.deleteProject(acct, job.vercel.projectId);
    return r.ok ? "" : `Vercel refused the delete (HTTP ${r.status}).`;
  } catch (e) { return e.message; }
}

/** Voice/WhatsApp entry: query is a code or business name, or empty when there's exactly one pending. */
async function approve({ query, decision }) {
  const pending = await awaiting();
  if (!pending.length) return { reply: "Nothing is waiting for your approval right now." };
  let targets;
  if (query && String(query).toLowerCase() === "all") targets = pending;
  else if (query) {
    const hit = pending.find(j => j.id === String(query).toLowerCase()) || await Store.findByNameOrId(query, { status: "awaiting_approval" });
    if (!hit) return { reply: `I couldn't find "${query}" among the ${pending.length} waiting.` };
    targets = [hit];
  } else if (pending.length === 1) targets = pending;
  else return { reply: `${pending.length} are waiting — say which: ${pending.map(j => `${j.business.name} (${j.id})`).join(", ")}, or "all".` };

  const done = await approveJobs(targets, decision);
  if (!done.length) return { reply: "Nothing changed." };
  if (decision === "yes") {
    const r = await dispatchSend();
    return { reply: r.ok
      ? `Approved ${done.map(j => j.business.name).join(", ")}. Sending now — I'll WhatsApp you what happens.`
      : `Approved ${done.length}, but I couldn't start the send job: ${r.error}` };
  }
  return { reply: `Skipped ${done.map(j => j.business.name).join(", ")}. Preview taken down.` };
}

/** WhatsApp hook. Returns reply text if it handled the message, else null (so normal chat is untouched). */
async function processOwnerApproval(text) {
  // Answered from the saved records: the chat model can't see what the send job did.
  const asked = String(text || "").trim().toLowerCase().replace(/[?.!]+$/, "");
  if (/^what did (you|u) (email|send)( to)?( them)?$/.test(asked)) {
    const last = (await Store.listJobs({ status: "submitted" }))
      .sort((x, y) => String(x.finishedAt).localeCompare(String(y.finishedAt))).pop();
    if (!last) return "I have no record of a sent message.";
    const how = last.result?.outcome === "email" ? `by email to ${last.business.email}` : "through their contact form";
    return `Last one: ${last.business.name}, ${how}.\n\nSubject: ${last.message.subject}\n\n${last.message.text}`;
  }
  // "discard bd78" works at any stage; "discard all" covers everything never delivered to them.
  // Any "discard ..." is answered here so chat can never pretend it did something.
  const said = String(text || "").trim().toLowerCase().replace(/[.!]+$/, "");
  if (/^discard\b/.test(said)) {
    const drop = said.match(/^discard\s+(all|[0-9a-f]{4})(?:\s+(?:old\s+)?previews?)?$/);
    if (!drop) return 'Say "discard bd78" (with the preview code) or "discard all".';
    const jobs = (await Store.listJobs()).filter(j => drop[1] === "all"
      ? ["awaiting_approval", "approved", "manual", "failed"].includes(j.status) || (j.status === "declined" && !j.takenDownAt)
      : j.id === drop[1]);
    if (!jobs.length) return drop[1] === "all" ? "Nothing left to discard." : `I found no preview with code ${drop[1]}.`;
    const lines = [];
    for (const job of jobs) {
      job.status = "declined";
      job.declinedAt = job.declinedAt || new Date().toISOString();
      const problem = await tearDownPreview(job);
      if (!problem) job.takenDownAt = new Date().toISOString();
      await Store.putJob(job);
      lines.push(`${job.business.name} (${job.id}): ${problem ? `discarded, but the site is STILL UP: ${problem}` : "discarded and site deleted"}`);
    }
    return lines.join("\n");
  }
  // "delete old previews" / "clear previews": skip everything waiting and take the sites down.
  if (/^(delete|clear|remove)( all| the)?( old)? previews?[.!]?$/i.test(String(text || "").trim())) {
    // Approved-but-unsent counts too, or a later send run would still message them.
    const open = [...await awaiting(), ...await Store.listJobs({ status: "approved" })];
    if (!open.length) return `No unsent previews found. ${await require("./persistence").diagnose("revamp/jobs/")}`;
    for (const job of open) {
      job.status = "declined";
      job.declinedAt = new Date().toISOString();
      await Store.putJob(job);
      await tearDownPreview(job);
    }
    return `Deleted ${open.length} preview(s): ${open.map(j => `${j.business.name} (${j.id})`).join(", ")}. They won't be sent.`;
  }
  const p = parseApproval(text);
  if (!p) return null;
  let pending;
  try { pending = await awaiting(); } catch { return null; }
  if (!pending.length) return null;

  if (p.all) return (await approve({ query: "all", decision: p.decision })).reply;
  const ids = new Set(pending.map(j => j.id));
  const valid = p.codes.filter(c => ids.has(c));
  if (!valid.length) return null;                        // code doesn't match anything waiting → ignore
  const lines = [];
  for (const code of valid) lines.push((await approve({ query: code, decision: p.decision })).reply);
  return lines.join("\n");
}

async function statusSummary() {
  const jobs = await Store.listJobs();
  const by = {};
  for (const j of jobs) by[j.status] = (by[j.status] || 0) + 1;
  const wait = jobs.filter(j => j.status === "awaiting_approval");
  return { total: jobs.length, byStatus: by, waiting: wait.map(j => ({ id: j.id, name: j.business.name, url: j.previewUrl })) };
}

// ── PAYMENT LINK ─────────────────────────────────────────────────
function tierPrice(tier) {
  const c = Config.cfg();
  return tier === "transfer" ? c.priceTransfer : c.priceHosted;
}

async function createPaymentLink({ businessName, tier = "hosted", emailIt = false }) {
  const job = await Store.findByNameOrId(businessName);
  if (!job) return { error: `I don't have a revamp job for "${businessName}".` };
  const Sol = require("./solana-wallet");
  const amount = tierPrice(tier);
  const reference = Sol.generateReference();
  const link = Sol.buildPaymentLink({ amount, token: "usdc", label: "Website", message: `Website for ${job.business.name}`, reference });
  if (link.error) return { error: link.error };
  const address = Sol.getAddress();
  job.payment = { tier, amount, reference, uri: link.uri, status: "link_created", createdAt: new Date().toISOString() };
  await Store.putJob(job);

  let emailed = false, emailNote = "";
  if (emailIt) {
    if (!job.business.email) emailNote = "They have no email on file, so I didn't send it.";
    else {
      const sender = await Config.resolveSender();
      try {
        const AgentMail = require("./agent-mail");
        const inbox = await AgentMail.getOrCreateInbox("business-outreach");
        const text = [
          `Hi, here is the payment link for your new website (${tier === "transfer" ? "moved to your own Vercel account" : "hosted for you"}): one-time $${amount} in USDC on Solana.`,
          "", `Open in a Solana wallet (Phantom, Solflare, Backpack): ${link.uri}`,
          address ? `Or send exactly ${amount} USDC (Solana network) to ${address}` : "",
          "", `Preview: ${job.previewUrl}`, "", `Questions? Reply to this email, or send me your number and Jarvis, my AI assistant, will call you.`,
          "", `Best, ${sender.name}`,
        ].filter(l => l !== null).join("\n");
        const r = await AgentMail.sendMessage(inbox.inbox_id, { to: job.business.email, subject: `Your website — payment link ($${amount})`, text });
        emailed = !r.error;
        if (r.error) emailNote = `Email failed: ${r.error}`;
      } catch (e) { emailNote = `Email failed: ${e.message}`; }
    }
  }
  return { job, amount, tier, uri: link.uri, address, reference, emailed, emailNote };
}

// ── DELIVERY (after payment) ─────────────────────────────────────
function transferInstructions(job) {
  const name = job.business.name;
  return `HOW TO PUT ${name.toUpperCase()}'S WEBSITE ON YOUR OWN VERCEL ACCOUNT
=====================================================================
The zip contains a ready-to-publish static website. Nothing to build.
Vercel's free plan is fine for a business site. Pick ONE method:

METHOD A — Vercel command line (about 5 minutes)
 1. Install Node.js from nodejs.org (the "LTS" version).
 2. Open a terminal / Command Prompt and run:   npm install -g vercel
 3. Unzip the folder, then in the terminal go into it:   cd path/to/the-unzipped-folder
 4. Run:   vercel login      (follow the email/browser prompt)
 5. Run:   vercel --prod
    Answer the questions: "Set up and deploy" = Y, "Link to existing project" = N,
    keep the suggested project name, directory = "./" (just press Enter).
 6. Vercel prints your live address (https://something.vercel.app).

METHOD B — via GitHub (no command line)
 1. Create a free GitHub account and a new empty repository.
 2. Upload everything from the unzipped folder into it ("Add file" → "Upload files").
 3. At vercel.com click Add New → Project, import that repository.
 4. Framework Preset: "Other". Leave Build Command and Output Directory EMPTY.
 5. Click Deploy.

USING YOUR OWN DOMAIN
 In your Vercel project: Settings → Domains → add your domain, then copy the DNS records
 Vercel shows into wherever you bought the domain.

LETTING GOOGLE FIND THE SITE
 The site ships with a "noindex" setting so previews don't appear in search results.
 When you're ready to go live: delete the <meta name="robots" ...> line in index.html and
 the "X-Robots-Tag" block in vercel.json, then redeploy.

CHANGING THE TEXT LATER
 Open business.js in the folder: it holds your name, phone, email and address.
 Edit, save, and run "vercel --prod" again (or push the change to GitHub).
`;
}

async function buildZip(job) {
  const Site = require("./revamp-site");
  const archiver = require("archiver");
  const made = Site.createSite({ ...job.business, template: job.template || Config.cfg().template });
  await require("./revamp-assets").personalize(made.siteDir, job.business);
  require("./revamp-brain").applyEdits(made.siteDir, job.edits);
  const outDir = path.join(__dirname, "data", "revamp", "deliveries");
  fs.mkdirSync(outDir, { recursive: true });
  const zipPath = path.join(outDir, `${job.id}.zip`);
  await new Promise((resolve, reject) => {
    const out = fs.createWriteStream(zipPath);
    const zip = archiver("zip", { zlib: { level: 9 } });
    out.on("close", resolve); zip.on("error", reject); zip.pipe(out);
    zip.directory(made.siteDir, false);
    zip.append(transferInstructions(job), { name: "HOW-TO-PUBLISH.txt" });
    zip.finalize();
  });
  return zipPath;
}

async function deliverSite({ businessName, force = false }) {
  const job = await Store.findByNameOrId(businessName);
  if (!job) return { error: `I don't have a revamp job for "${businessName}".` };
  if (!job.payment) return { error: `No payment link exists yet for ${job.business.name}. Create one first.` };
  if (!force) {
    const Sol = require("./solana-wallet");
    const found = await Sol.findTransactionByReference(job.payment.reference);
    if (!found.found) return { error: `I don't see the payment for ${job.business.name} on-chain yet. If you've confirmed it yourself, say "deliver it anyway".`, waiting: true };
    job.payment.signature = found.signature;
  }
  job.payment.status = "paid";
  job.paidAt = new Date().toISOString();
  await Store.putJob(job);

  if (!job.business.email) { job.status = "paid"; await Store.putJob(job); return { error: `${job.business.name} paid, but I have no email for them. Send it to them yourself: ${job.previewUrl}`, job }; }
  const sender = await Config.resolveSender();
  const AgentMail = require("./agent-mail");
  const inbox = await AgentMail.getOrCreateInbox("business-outreach");

  let subject, text, attachments, zipPath = null;
  if (job.payment.tier === "transfer") {
    zipPath = await buildZip(job);
    subject = `Your website files for ${job.business.name}`;
    text = `Thanks for your payment! Your website is attached as a zip, with step-by-step instructions inside (HOW-TO-PUBLISH.txt).\n\nThe quickest route is Method A or B in that file. If you get stuck, reply to this email and I'll help.\n\nBest, ${sender.name}`;
    attachments = [{ filename: `${job.id}-website.zip`, content: fs.readFileSync(zipPath).toString("base64"), content_type: "application/zip" }];
  } else {
    subject = `Your website is live: ${job.business.name}`;
    text = `Thanks for your payment! Your website is live and hosted for you here:\n${job.previewUrl}\n\nIf you'd like it on your own domain, reply with the domain name and I'll connect it. For text or contact changes, reply with what you'd like updated.\n\nBest, ${sender.name}`;
  }
  const r = await AgentMail.sendMessage(inbox.inbox_id, { to: job.business.email, subject, text, ...(attachments ? { attachments } : {}) });
  if (r.error) return { error: `Payment confirmed but the delivery email failed: ${r.error}.${zipPath ? ` The zip is saved at ${zipPath}.` : ""}`, job };
  job.status = "delivered";
  job.deliveredAt = new Date().toISOString();
  await Store.putJob(job);
  return { job, tier: job.payment.tier, emailedTo: job.business.email };
}

module.exports = { tearDownPreview,
  setFetch, dispatch, dispatchBuild, dispatchSend,
  parseApproval, approve, approveJobs, processOwnerApproval, statusSummary, awaiting,
  createPaymentLink, deliverSite, transferInstructions, tierPrice,
};
