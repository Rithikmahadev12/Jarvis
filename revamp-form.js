"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — WEBSITE REVAMP: contact-form submitter
//
// Fills a business's own contact form with the approved message and
// clicks Submit ONCE. It runs only inside the revamp-send GitHub
// Action (Playwright is installed there, not on Render), and only for
// jobs you already approved on WhatsApp.
//
// It stops and hands the job back as "manual" (you get the details on
// WhatsApp) instead of guessing when it sees:
//   • a visible CAPTCHA challenge           • a required checkbox / radio / select
//   • a required file upload                • a required field it can't identify
//   • no way for the business to reach back (no email and no phone field filled)
// Never retries. Never switches to email or text as a fallback.
// ═══════════════════════════════════════════════════════════════

const path = require("path");

// ── PURE: what is this field? (exported for tests) ──────────────
function classifyField(d) {
  const type = String(d.type || "").toLowerCase();
  const hay = [d.name, d.id, d.placeholder, d.label, d.aria].map(x => String(x || "").toLowerCase()).join(" | ");
  if (d.tag === "textarea") return "message";
  // Control TYPE comes first: a checkbox labelled "contact me by phone" is a checkbox, not a phone field.
  if (type === "checkbox") return /newsletter|marketing|subscribe|promotion|updates|offers/.test(hay) ? "marketingCheckbox" : "checkbox";
  if (type === "radio") return "radio";
  if (type === "file") return "file";
  if (d.tag === "select") return "select";
  if (type === "email" || /e-?mail/.test(hay)) return "email";
  if (type === "tel" || /phone|mobile|cell|telephone|\btel\b/.test(hay)) return "phone";
  if (/first[\s_-]*name|fname|given/.test(hay)) return "firstName";
  if (/last[\s_-]*name|lname|surname|family/.test(hay)) return "lastName";
  if (/subject|topic|regarding/.test(hay)) return "subject";
  if (/company|business|organi[sz]ation/.test(hay)) return "company";
  if (/zip|postal/.test(hay)) return "zip";
  if (/\bcity\b|town/.test(hay)) return "city";
  if (/address|street/.test(hay)) return "address";
  if (/website|\burl\b/.test(hay)) return "website";
  if (/message|comment|enquiry|inquiry|details|how can we help/.test(hay)) return "message";
  if (/\bname\b|full[\s_-]*name|your name/.test(hay)) return "fullName";
  return "unknown";
}

function splitName(full) {
  const parts = String(full || "").trim().split(/\s+/);
  return { first: parts[0] || "Jarvis", last: parts.slice(1).join(" ") || "Assistant" };
}

const SUCCESS_RE = /thank\s*you|thanks\b|success|received|has been sent|message sent|we['’]ll be in touch|we will (?:be in touch|contact|get back)|submitted|appreciate/i;
const ERROR_RE = /\berror\b|required|invalid|please (?:enter|fill|complete|correct)|try again|failed/i;

/**
 * @param {{url:string, sender:{name:string,email:string,phone:string}, message:string, subject:string,
 *          business:{name:string,street?:string,city?:string,zip?:string,website?:string}, screenshotDir?:string, headless?:boolean}} o
 * @returns {Promise<{status:"submitted"|"manual"|"failed"|"uncertain", reason?:string, outcome?:string, evidence:object, screenshot?:string}>}
 */
async function submitContactForm(o) {
  let playwright;
  try { playwright = require("playwright"); }
  catch { return { status: "failed", reason: "Playwright is not installed (the revamp-send workflow installs it).", evidence: {} }; }

  const evidence = { url: o.url, fieldsFilled: [], startedAt: new Date().toISOString() };
  const browser = await playwright.chromium.launch({ headless: o.headless !== false });
  let submitClicked = false;
  try {
    const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    await page.goto(o.url, { waitUntil: "domcontentloaded", timeout: 45000 });
    await page.waitForTimeout(2500);

    // Visible CAPTCHA challenge (an invisible badge alone is fine).
    const captcha = await page.evaluate(() => {
      const frames = [...document.querySelectorAll('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"], .g-recaptcha, .h-captcha, .cf-turnstile')];
      return frames.some(el => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return r.width >= 150 && r.height >= 40 && cs.visibility !== "hidden" && cs.display !== "none"; });
    });
    if (captcha) return { status: "manual", reason: "A visible CAPTCHA is on the form.", evidence };

    const forms = page.locator("form:has(textarea)");
    const nForms = await forms.count();
    let form = null;
    for (let i = 0; i < nForms; i++) { const f = forms.nth(i); if (await f.isVisible().catch(() => false)) { form = f; break; } }
    if (!form) return { status: "manual", reason: "No visible contact form with a message box.", evidence };

    const controls = form.locator("input, textarea, select");
    const total = await controls.count();
    const { first, last } = splitName(o.sender.name);
    const addressLine = [o.business.street, o.business.city, o.business.zip].filter(Boolean).join(", ");
    const values = {
      email: o.sender.email, phone: o.sender.phone, firstName: first, lastName: last, fullName: o.sender.name,
      subject: o.subject, message: o.message, company: o.business.name, zip: o.business.zip || "",
      city: o.business.city || "", address: addressLine, website: o.business.website || "",
    };

    let filledMessage = false, filledReach = false;
    for (let i = 0; i < total; i++) {
      const el = controls.nth(i);
      const d = await el.evaluate((node) => {
        const lab = node.labels && node.labels[0] ? node.labels[0].innerText : (node.closest("label") ? node.closest("label").innerText : "");
        const r = node.getBoundingClientRect(); const cs = getComputedStyle(node);
        return {
          tag: node.tagName.toLowerCase(), type: node.getAttribute("type") || "", name: node.getAttribute("name") || "", id: node.id || "",
          placeholder: node.getAttribute("placeholder") || "", aria: node.getAttribute("aria-label") || "", label: lab || "",
          required: node.required || node.getAttribute("aria-required") === "true",
          visible: r.width > 0 && r.height > 0 && cs.visibility !== "hidden" && cs.display !== "none",
        };
      });
      if (["hidden", "submit", "button", "image", "reset"].includes(d.type.toLowerCase())) continue;
      if (!d.visible) continue;                                    // skips honeypots too
      const kind = classifyField(d);

      if (["checkbox", "radio", "select", "file"].includes(kind)) {
        if (d.required) return { status: "manual", reason: `Form requires a ${kind} choice I won't make for you.`, evidence };
        continue;
      }
      if (kind === "marketingCheckbox") continue;                  // never opt anyone into marketing
      if (kind === "unknown") {
        if (d.required) return { status: "manual", reason: `Required field I can't identify (${d.name || d.id || d.placeholder || "unnamed"}).`, evidence };
        continue;
      }
      const value = values[kind];
      if (!value) {
        if (d.required) return { status: "manual", reason: `Form requires a ${kind} and none is configured.`, evidence };
        continue;
      }
      await el.fill(String(value));
      evidence.fieldsFilled.push(kind);
      if (kind === "message") filledMessage = true;
      if (kind === "email" || kind === "phone") filledReach = true;
    }

    if (!filledMessage) return { status: "manual", reason: "Could not fill the message box.", evidence };
    if (!filledReach)  return { status: "manual", reason: "Form has no email/phone field, so the business couldn't reply.", evidence };

    const submit = form.locator('button[type="submit"], input[type="submit"], button:not([type])').first();
    if (!(await submit.count())) return { status: "manual", reason: "No submit button found.", evidence };

    // ── THE ONE SUBMIT ─────────────────────────────────────────
    submitClicked = true;
    evidence.submittedAt = new Date().toISOString();
    await Promise.all([page.waitForLoadState("networkidle", { timeout: 9000 }).catch(() => {}), submit.click({ timeout: 10000 })]);
    await page.waitForTimeout(3000);

    const bodyText = (await page.evaluate(() => document.body ? document.body.innerText : "")).slice(0, 4000);
    evidence.finalUrl = page.url();
    const formStillThere = await form.isVisible().catch(() => false);
    let outcome = "no-confirmation";
    if (SUCCESS_RE.test(bodyText)) outcome = "confirmation-message";
    else if (!formStillThere) outcome = "form-disappeared";
    else if (ERROR_RE.test(bodyText)) outcome = "validation-error";
    evidence.outcome = outcome;
    evidence.snippet = (bodyText.match(SUCCESS_RE) || bodyText.match(ERROR_RE) || [""])[0];

    let screenshot;
    try {
      const dir = o.screenshotDir || path.join(process.cwd(), "artifacts");
      require("fs").mkdirSync(dir, { recursive: true });
      screenshot = path.join(dir, `${String(o.business.name).replace(/[^a-z0-9]+/gi, "-").toLowerCase().slice(0, 40)}.png`);
      await page.screenshot({ path: screenshot, fullPage: true });
    } catch { screenshot = undefined; }

    // validation-error means we can't tell whether it went through → never retry.
    return { status: outcome === "validation-error" ? "uncertain" : "submitted", outcome, evidence, screenshot };
  } catch (e) {
    // If the click already happened we don't know the result — never mark it retryable.
    return { status: submitClicked ? "uncertain" : "failed", reason: e.message.slice(0, 200), evidence };
  } finally {
    await browser.close().catch(() => {});
  }
}

module.exports = { submitContactForm, classifyField, splitName };
