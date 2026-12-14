"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — revamp-send (GitHub Action job)
//
// Sends ONLY jobs you approved on WhatsApp (status "approved").
// Safeguards:
//   • the job is marked "contacting" and saved BEFORE the form is
//     touched, so a crash or a second run can never send it twice
//   • one Submit click per business, never retried
//   • no usable form / CAPTCHA / unknown required field → one email to the
//     address they publish. CAPTCHAs are never bypassed.
//   • no way to reach them → the preview is discarded, nothing for you to do
// ═══════════════════════════════════════════════════════════════

const Persistence = require("../persistence");
const Config = require("../revamp-config");
const Store  = require("../revamp-store");
const Form   = require("../revamp-form");
const { notifyOwner } = require("../revamp-notify");

const log = (m) => console.log(`[REVAMP-SEND] ${m}`);

// The only B2 data files this job reads or updates (see revamp-build.js).
const PULL_FILES = [
  "whatsapp-accounts.json",
  "agentmail-inboxes.json",
  "agentphone-state.json",
  "outreach-contacted.json",  // markContacted() appends to this, so it must be pulled first
  "outreach-optout.json",     // never email someone who said stop
];

function markContacted(business) {
  try { require("../outreach-agent").markContacted(business); }
  catch (e) { log(`Could not record contact in the outreach list: ${e.message}`); }
}

/** Form unusable: email their published address once, otherwise drop the preview. */
async function emailOrDiscard(job, why) {
  const b = job.business;
  const Outreach = require("../outreach-agent");
  const Mail = require("../agent-mail");
  let problem = !b.email ? "they publish no email address" : "";
  if (!problem && Outreach.isOptedOut(b)) problem = "they are on the do-not-contact list";

  if (!problem) {
    const inbox = await Mail.getOrCreateInbox("business-outreach");
    // reserve first so a crash can never email them twice
    job.status = "contacting"; job.contactingAt = new Date().toISOString();
    await Store.putJob(job);
    const r = inbox.error ? inbox : await Mail.sendMessage(inbox.inbox_id, { to: b.email, subject: job.message.subject, text: job.message.text });
    if (!r.error) {
      job.status = "submitted"; job.reason = null; job.result = { outcome: "email" }; job.finishedAt = new Date().toISOString();
      await Store.putJob(job);
      markContacted(b);
      await notifyOwner(`${why} So I emailed ${b.name} at ${b.email} instead. I'll tell you if they reply.`);
      return "submitted";
    }
    problem = `the email failed (${r.error})`;
  }

  job.status = "declined"; job.reason = `${why} Also, ${problem}.`; job.declinedAt = new Date().toISOString();
  await Store.putJob(job);
  await require("../revamp").tearDownPreview(job);
  await notifyOwner(`Dropped ${b.name}: ${why} Also, ${problem}. Preview taken down, nothing for you to do.`);
  return "discarded";
}

async function main() {
  const pull = await Persistence.pullOnly(PULL_FILES);
  if (pull.failed.length) {
    log(`WARNING: could not restore ${pull.failed.join(", ")} from B2 (bandwidth cap?). Those files will not be updated this run.`);
  }
  const jobs = await Store.listJobs({ status: "approved" });
  if (!jobs.length) { log("Nothing approved. Done."); return; }
  const sender = await Config.resolveSender();
  const tally = { submitted: 0, manual: 0, failed: 0, uncertain: 0 };

  for (const job of jobs) {
    const b = job.business;
    if (!b.contact_url) {
      const r = await emailOrDiscard(job, "They have no contact form.");
      tally[r] = (tally[r] || 0) + 1;
      continue;
    }

    // Reserve BEFORE touching the form.
    job.status = "contacting";
    job.contactingAt = new Date().toISOString();
    await Store.putJob(job);

    log(`${b.name}: submitting ${b.contact_url}`);
    const r = await Form.submitContactForm({
      url: b.contact_url, sender, message: job.message.text, subject: job.message.subject,
      business: b, screenshotDir: "artifacts",
    });

    // "manual" means Submit was never clicked, so emailing can't double-contact them.
    if (r.status === "manual") {
      const out = await emailOrDiscard(job, `Their form couldn't be used (${r.reason || "unknown problem"}).`);
      tally[out] = (tally[out] || 0) + 1;
      continue;
    }

    job.status = r.status;                      // submitted | failed | uncertain
    job.reason = r.reason || null;
    job.result = { outcome: r.outcome || null, evidence: r.evidence || {} };
    job.finishedAt = new Date().toISOString();
    await Store.putJob(job);
    tally[r.status] = (tally[r.status] || 0) + 1;

    if (r.status === "submitted" || r.status === "uncertain") markContacted(b);

    if (r.status === "submitted") {
      await notifyOwner(`Sent to ${b.name} (${r.outcome === "confirmation-message" ? "their site showed a confirmation" : "form submitted, no confirmation text seen"}).`);
    } else if (r.status === "uncertain") {
      await notifyOwner(`Submitted ${b.name}'s form but the page showed an error, so I can't tell if it went through. I did NOT retry.`);
    } else {
      await notifyOwner(`Couldn't send to ${b.name}: ${r.reason || "unknown problem"}. Text "discard ${job.id}" to drop it.`);
    }
  }

  await Persistence.flush();
  log(`Done: ${JSON.stringify(tally)}`);
}

main().catch(async (e) => {
  console.error("[REVAMP-SEND] Fatal:", e.message);
  await notifyOwner(`Website revamp send job crashed: ${String(e.message).slice(0, 300)}. Any business it had started is marked "contacting" and will NOT be retried automatically.`);
  process.exit(1);
});
