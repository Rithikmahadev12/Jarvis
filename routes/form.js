"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — /form routes
//
// Mount in server.js after body parsing, next to the /sites static mount:
//     app.use("/api/form", require("./routes/form"));
//
// The rendered page posts to /api/form/<leadId>. URL-encoded bodies are
// accepted so the form works with no JavaScript at all.
// ═══════════════════════════════════════════════════════════════

const express = require("express");
const Form    = require("../contact-form");
const Gate    = require("../approval-gate");
const Notify  = require("../revamp-notify");

const router = express.Router();

const page = (title, body) => `<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>${title}</title>
<style>body{margin:0;font:400 17px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif;background:#f5f2ec;color:#14181f;display:grid;place-items:center;min-height:100vh;padding:28px}
main{max-width:34em}a{color:#14181f}</style></head>
<body><main><h1 style="font:500 2rem/1.15 Georgia,serif;margin:0 0 14px">${title}</h1>${body}</main></body></html>`;

router.post("/:leadId", express.urlencoded({ extended: false, limit: "64kb" }), async (req, res) => {
  const leadId = String(req.params.leadId || "");
  let lead = null;
  try {
    const Store = require("../revamp-store");
    lead = await Store.getJob(leadId);
  } catch { /* handled below */ }

  if (!lead) return res.status(404).type("html").send(page("Enquiry not delivered", "<p>This form is not attached to a live site any more. Please call instead.</p>"));

  const fields = { ...req.body, ip: req.ip };
  const r = await Form.submit({ business: lead.business || {}, leadId, fields });

  if (!r.ok && r.dropped) {
    // Silent bots get the same page as a human, so they don't learn they were caught.
    return res.type("html").send(page("Thank you", `<p>Your message has been sent to ${lead.business?.name || "the business"}.</p>`));
  }
  if (!r.ok) {
    return res.status(400).type("html").send(page("Almost", `<p>${r.error}</p><p><a href="javascript:history.back()">Go back</a></p>`));
  }

  const b = lead.business || {};
  Notify.notifyOwner(
    `New website enquiry for ${b.name || leadId}\n\n${r.name || fields.name} · ${r.contact || fields.contact}\n\n${r.message || fields.message}\n\n` +
    (r.mailed ? `Mailed to ${b.email}.` : `NOT mailed (${r.why}) - forward it yourself.`)
  ).catch(() => {});
  Gate.noteEnquiry(leadId, r.id).catch(() => {});

  return res.type("html").send(page("Thank you", `<p>Your message is on its way to ${b.name || "the business"}. They will get back to you.</p>${b.phone ? `<p><a href="tel:${String(b.phone).replace(/[^+0-9]/g, "")}">Or call ${b.phone}</a></p>` : ""}`));
});

router.get("/:leadId", (req, res) => res.redirect(303, "/sites/" + encodeURIComponent(String(req.params.leadId || ""))));

module.exports = router;
