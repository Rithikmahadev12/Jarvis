"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — WEBSITE REVAMP: config + sender identity + message
//
// Everything here reads process.env at call time (never at import
// time) and treats an EMPTY string the same as "unset". That matters
// because GitHub Actions passes unset secrets through as "".
//
// Required to work at all:   VERCEL_TOKEN, a GitHub token that may
//                            start workflows, FIRECRAWL_API_KEY.
// Everything else has a default — see REVAMP_SETUP.md.
// ═══════════════════════════════════════════════════════════════

const fs   = require("fs");
const path = require("path");

const env = () => process.env;
function str(key, fallback = "") {
  const v = String(env()[key] ?? "").trim();
  return v || fallback;
}
function num(key, fallback) {
  const raw = String(env()[key] ?? "").trim();
  if (raw === "") return fallback;
  const n = Number(raw);
  return Number.isFinite(n) ? n : fallback;
}

function cfg() {
  return {
    template:        str("REVAMP_TEMPLATE", "auto"),   // "auto" = electrician template for electricians, generic for everyone else
    defaultIndustry: str("REVAMP_DEFAULT_INDUSTRY", "electrician"),
    defaultCity:     str("REVAMP_DEFAULT_CITY", ""),
    batchSize:       Math.max(1, num("REVAMP_BATCH_SIZE", 5)),
    maxPerRun:       Math.max(1, num("REVAMP_MAX_PER_RUN", 10)),
    maxCandidates:   Math.max(5, num("REVAMP_MAX_CANDIDATES", 30)),
    minWeakness:     num("REVAMP_MIN_WEAKNESS", 3),
    // One-time prices (USD). hosted = we keep it on our Vercel; transfer = we hand it to THEIR Vercel.
    priceHosted:     num("REVAMP_PRICE_HOSTED_USD", 25),
    priceTransfer:   num("REVAMP_PRICE_TRANSFER_USD", 20),
    // Vercel capacity: projects allowed per account before we move to the next token + warn you.
    vercelMaxProjects: Math.max(10, num("REVAMP_VERCEL_MAX_PROJECTS", 150)),
    vercelWarnBuffer:  Math.max(1, num("REVAMP_VERCEL_WARN_BUFFER", 10)),
    workflowBuild:   str("REVAMP_WORKFLOW_BUILD", "revamp-build.yml"),
    workflowSend:    str("REVAMP_WORKFLOW_SEND", "revamp-send.yml"),
    senderName:      str("SENDER_NAME", "Jarvis"),
    senderEmailOverride: str("REVAMP_SENDER_EMAIL"),
    contactPhoneOverride: str("REVAMP_CONTACT_PHONE"),
    repo:            str("GITHUB_REPO"),
    branch:          str("GITHUB_BRANCH", "main"),
  };
}

// ── GITHUB TOKEN (looks in .env for whichever one is set) ────────
function githubToken() {
  return str("GITHUB_DISPATCH_TOKEN") || str("GITHUB_TOKEN") || str("GITHUB_BOUNTY_TOKEN");
}

// ── VERCEL ACCOUNT POOL ──────────────────────────────────────────
// VERCEL_TOKEN, VERCEL_TOKEN2 … VERCEL_TOKEN9 (+ optional matching
// VERCEL_TEAM_ID, VERCEL_TEAM_ID2 …). Jarvis fills the first one up
// to REVAMP_VERCEL_MAX_PROJECTS, then moves to the next, and WhatsApps
// you when it's close to running out.
function vercelAccounts() {
  const out = [];
  for (let i = 1; i <= 9; i++) {
    const suffix = i === 1 ? "" : String(i);
    const token = str("VERCEL_TOKEN" + suffix);
    if (!token) continue;
    out.push({ index: i, token, teamId: str("VERCEL_TEAM_ID" + suffix), envName: "VERCEL_TOKEN" + suffix });
  }
  return out;
}
function nextVercelEnvName() {
  const used = new Set(vercelAccounts().map(a => a.index));
  for (let i = 1; i <= 9; i++) if (!used.has(i)) return "VERCEL_TOKEN" + (i === 1 ? "" : i);
  return "VERCEL_TOKEN10 (limit reached — ask for more slots)";
}

// ── SENDER IDENTITY ──────────────────────────────────────────────
// Email: the AgentMail "business-outreach" inbox Jarvis already uses.
// Phone: REVAMP_CONTACT_PHONE, else BLAND_FROM_NUMBER (the Bland number), else the
//        AgentPhone number Jarvis owns (data/agentphone-state.json). If neither exists the phone
//        line is simply left out of the message.
function agentPhoneNumber() {
  try {
    const raw = JSON.parse(fs.readFileSync(path.join(__dirname, "data", "agentphone-state.json"), "utf8"));
    const accounts = raw.accounts || {};
    const active = accounts[String(raw.activeIndex ?? 0)] || Object.values(accounts)[0];
    return (active && active.phoneNumber) || "";
  } catch { return ""; }
}

async function resolveSender() {
  const c = cfg();
  let email = c.senderEmailOverride;
  if (!email) {
    try {
      const AgentMail = require("./agent-mail");
      if (!AgentMail.isConfigured()) {
        console.warn("[REVAMP-CONFIG] AGENTMAIL_API_KEY is not set in this environment, so no reply inbox was looked up.");
      } else {
        const inbox = await AgentMail.getOrCreateInbox("business-outreach", { displayName: `${c.senderName} - Outreach` });
        if (inbox && inbox.email) email = inbox.email;
        else console.warn(`[REVAMP-CONFIG] AgentMail gave no inbox: ${(inbox && inbox.error) || "no address returned"}`);
      }
    } catch (e) { console.warn(`[REVAMP-CONFIG] AgentMail lookup failed: ${e.message}`); }
  }
  // Phone: explicit override, then the Bland number (BLAND_FROM_NUMBER), then the AgentPhone number.
  const blandNumber = String(process.env.BLAND_FROM_NUMBER || "").trim();
  const phone = c.contactPhoneOverride || blandNumber || agentPhoneNumber();
  return { name: c.senderName, email: email || "", phone };
}

// ── THE MESSAGE ──────────────────────────────────────────────────
// Short, honest, same wording every time. Mentions it's an AI line
// when a phone number is offered.
function buildMessage({ businessName, previewUrl, sender, prices }) {
  const p = prices || { hosted: cfg().priceHosted, transfer: cfg().priceTransfer };
  // No phone number is advertised. Replying by email is the only way in; the callback offer
  // lets them hand over their own number, and it says up front that the call is from an AI.
  const reachLine = sender.email
    ? `To take it, reply to ${sender.email}. If you'd like to talk it through, reply with your number and Jarvis, my AI assistant, will call you to answer any questions.`
    : "";
  const text = [
    "Hi there,",
    "",
    `Your site has solid content, but the design looks a little dated, so I built an updated version as a free preview: ${previewUrl}`,
    "",
    `If you like it, it's a one-time $${p.hosted} and I keep it hosted for you, or $${p.transfer} one-time if you'd rather have it moved to your own Vercel account (I'll walk you through it).`,
    reachLine,
    "",
    "No pressure, and just say stop if you'd rather not hear from me.",
    "",
    `Best, ${sender.name}`,
  ].filter((l, i, a) => !(l === "" && a[i - 1] === "")).join("\n").replace(/\n{3,}/g, "\n\n");
  const subject = `I made a website preview for ${businessName}`;
  return { subject, text };
}

module.exports = {
  cfg, str, num, githubToken, vercelAccounts, nextVercelEnvName,
  agentPhoneNumber, resolveSender, buildMessage,
};
