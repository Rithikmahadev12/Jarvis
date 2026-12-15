"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — revamp-build (GitHub Action job)
//
// industry + city → find businesses with weak sites → build a preview
// site for each → deploy to Vercel → check it opens with no login →
// save the job as "awaiting_approval" → WhatsApp you the link.
// NOTHING is sent to any business here. That only happens after you
// reply "yes <code>" (see scripts/revamp-send.js).
// ═══════════════════════════════════════════════════════════════

const Persistence = require("../persistence");
const Config = require("../revamp-config");
const Store  = require("../revamp-store");
const Scout  = require("../revamp-scout");
const Site   = require("../revamp-site");
const Vercel = require("../revamp-vercel");
const { notifyOwner } = require("../revamp-notify");

const log = (m) => console.log(`[REVAMP-BUILD] ${m}`);

// The only B2 data files this job reads. Pulling just these (instead of the whole
// bucket) keeps each run to a handful of downloads.
const PULL_FILES = [
  "whatsapp-accounts.json",   // owner WhatsApp id for notifications
  "agentmail-inboxes.json",   // reply inbox (resolveSender)
  "agentphone-state.json",    // reply phone number (resolveSender)
  "outreach-contacted.json",  // never pitch the same business twice
  "outreach-optout.json",     // do-not-contact list
  "outreach-queue.json",      // businesses already queued
];

// CLI overrides for manual runs: --city "Austin, TX" --industry electrician --count 3
// (also accepts --city=Austin). Env vars still work and are the fallback.
function cliArg(name) {
  const argv = process.argv.slice(2);
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === `--${name}`) return String(argv[i + 1] ?? "").trim();
    if (argv[i].startsWith(`--${name}=`)) return argv[i].slice(name.length + 3).trim();
  }
  return "";
}

function knownFn() {
  try {
    const O = require("../outreach-agent");
    if (typeof O.isKnown === "function") return (b) => O.isKnown(b);
  } catch (e) { log(`outreach-agent not loadable (${e.message}) — skipping its contacted/opt-out check.`); }
  return () => false;
}

async function main() {
  const pull = await Persistence.pullOnly(PULL_FILES);
  if (pull.failed.length) {
    log(`WARNING: could not restore ${pull.failed.join(", ")} from B2 (bandwidth cap?). The contacted / opt-out check may be incomplete this run.`);
  }
  const c = Config.cfg();
  const industry = cliArg("industry") || Config.str("REVAMP_INDUSTRY", c.defaultIndustry);
  const city = cliArg("city") || Config.str("REVAMP_CITY", c.defaultCity);
  const scheduled = Config.str("REVAMP_TRIGGER") === "schedule";
  // Scheduled runs build a small batch (REVAMP_AUTO_COUNT, default 3); commands use the normal batch size.
  const cliCount = Number(cliArg("count"));
  const count = Math.min(Number.isFinite(cliCount) && cliCount > 0 ? cliCount : Config.num("REVAMP_COUNT", scheduled ? Config.num("REVAMP_AUTO_COUNT", 3) : c.batchSize), c.maxPerRun);

  if (scheduled) {
    // Don't pile up previews you haven't answered yet (default: stop at 5 waiting). No WhatsApp spam, just a log line.
    const maxWaiting = Math.max(1, Config.num("REVAMP_MAX_WAITING", 5));
    const waiting = (await Store.listJobs({ status: "awaiting_approval" })).length;
    if (waiting >= maxWaiting) {
      log(`Scheduled run skipped: ${waiting} preview(s) already waiting for your OK (limit ${maxWaiting}).`);
      return;
    }
  }

  if (!city) {
    const msg = "Website revamp couldn't start: no city given. Pass --city \"Austin, TX\", set REVAMP_CITY, or set REVAMP_DEFAULT_CITY.";
    await notifyOwner(msg);
    const err = new Error(msg);
    err.alreadyNotified = true;   // the fatal handler below must not ping a second time
    throw err;
  }
  const sender = await Config.resolveSender();
  if (!sender.email) {
    const msg = "Website revamp stopped: Jarvis has no reply email to put in the message, so a business couldn't reply. Check AGENTMAIL_API_KEY or set REVAMP_SENDER_EMAIL.";
    await notifyOwner(msg);
    const err = new Error(msg);
    err.alreadyNotified = true;
    throw err;
  }

  log(`Searching "${industry}" in "${city}" for up to ${count} prospect(s)…`);
  const { prospects, scanned, skipped } = await Scout.findProspects({ industry, city, limit: count, known: knownFn(), log });
  log(`Scanned ${scanned} site(s); ${prospects.length} qualified, ${skipped.length} skipped.`);

  let current = await Vercel.pickAccount();
  const max = c.vercelMaxProjects;
  const built = [];
  for (const p of prospects) {
    if (current.error) {
      await notifyOwner(current.error === "all_full"
        ? `Website revamp paused: every Vercel account is full. Add another token as ${Config.nextVercelEnvName()} (vercel.com → Account Settings → Tokens) in Render and the GitHub secrets, then run it again.`
        : "Website revamp stopped: no VERCEL_TOKEN is set.");
      break;
    }
    const b = p.business;
    const acct = current.account;           // pinned: `current` may roll to the next account below
    try {
      // Right template for the trade, and AI-written copy for the generic one (stored on the job so edits/delivery rebuild the same text).
      const template = c.template && c.template !== "auto" ? c.template : Site.templateFor(industry);
      const biz = { ...b, industry: b.industry || industry };
      if (template === "generic") {
        biz.content = await require("../revamp-copy").writeCopy(biz);
        log(`${b.name}: wrote ${biz.content.source === "ai" ? "AI" : "plain fallback"} copy for the ${industry} site.`);
      }
      const made = Site.createSite({ ...biz, template });
      const pr = await require("../revamp-assets").personalize(made.siteDir, biz);
      if (pr && pr.stockUrls && pr.stockUrls.length) biz.stock = pr.stockUrls;   // saved on the job so rebuilds match
      const dep = await Vercel.deploySite(acct, made.siteDir, b.name);
      if (!dep.ok) { log(`${b.name}: deploy failed — ${dep.error}`); continue; }
      const ver = await Vercel.verifyPublic(dep.url);
      if (!ver.ok) {
        log(`${b.name}: preview not publicly viewable (${ver.error}) — deleting it.`);
        await Vercel.deleteProject(acct, dep.projectId || dep.projectName);
        continue;
      }
      current.count += 1;
      const warn = await Vercel.capacityMessage(acct, current.count);
      if (warn) await notifyOwner(warn);
      if (current.count >= max) current = await Vercel.pickAccount();

      const msg = Config.buildMessage({ businessName: b.name, previewUrl: dep.url, sender });
      const id = await Store.newJobId();
      const manual = !b.contact_url;
      const job = {
        id, status: "awaiting_approval", template, business: biz, previewUrl: dep.url,
        vercel: { accountIndex: acct.index, projectId: dep.projectId, projectName: dep.projectName },
        message: msg, findings: p.findings, weakness: p.weakness, form: p.form, manual,
        industry, city, createdAt: new Date().toISOString(), notifiedAt: new Date().toISOString(),
      };
      await Store.putJob(job);
      built.push(job);
      log(`${b.name}: preview ${dep.url} (job ${id}${manual ? ", no contact form" : ""})`);

      await notifyOwner(
        `Preview ready: ${b.name}${b.city ? ` (${b.city})` : ""}\n${dep.url}\n\n` +
        (manual ? "I couldn't find a usable contact form, so if you approve I'll send you their details to contact yourself.\n\n"
                : "") +
        `Reply "yes ${id}" to send them the message, or "no ${id}" to skip.`
      );
    } catch (e) {
      log(`${b.name}: failed — ${e.message}`);
    }
  }

  await Persistence.flush();
  if (scheduled && !built.length) { log("Scheduled run found nothing new to pitch."); return; }
  await notifyOwner(
    built.length
      ? `Revamp run done: ${built.length} preview(s) waiting for your OK (${industry}, ${city}). Scanned ${scanned} sites.`
      : `Revamp run done: nothing new to pitch in ${city} this time (scanned ${scanned} sites).`
  );
}

main().catch(async (e) => {
  console.error("[REVAMP-BUILD] Fatal:", e.message);
  if (!e.alreadyNotified) await notifyOwner(`Website revamp build failed: ${String(e.message).slice(0, 300)}`);
  process.exit(1);
});
