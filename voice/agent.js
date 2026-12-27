"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — CALL BRIEF AND STATE MACHINE
//
// The model does not write the call. It fills slots inside a pinned state
// machine, which is the only way a sales call stays on the rails:
//
//   open → disclose → reason → site → objection → close
//
// Non-negotiables encoded here:
//   • the AI disclosure is the FIRST thing said, before any pitch
//   • one or two sentences per turn, hard 40-token cap
//   • when a business asked a question by email, the call opens by
//     ANSWERING IT, before anything else
//   • 90 seconds maximum
//   • every terminal state hangs up; nothing falls off the end
// ═══════════════════════════════════════════════════════════════

const STATES = ["open", "disclose", "reason", "site", "objection", "close"];
const MAX_TOKENS = 40;
const MAX_SECONDS = 90;

const DISCLOSURE =
  `Quick one, I am an AI assistant calling for a small website studio, and this call is automated.`;

/** Short enough to be said in one breath. Anything longer is trimmed at a sentence. */
function cap(text, max = MAX_TOKENS) {
  const words = String(text || "").replace(/\{\{|\}\}/g, "").replace(/\s+/g, " ").trim().split(" ").filter(Boolean);
  if (words.length <= max) return words.join(" ");
  const cut = words.slice(0, max).join(" ");
  const stop = Math.max(cut.lastIndexOf(". "), cut.lastIndexOf("? "), cut.lastIndexOf("! "));
  return (stop > cut.length * 0.5 ? cut.slice(0, stop + 1) : cut.replace(/[,;:]$/, "")) + "";
}

/** The opening line. A question from a reply beats the disclosure\u2019s "can I take 30 seconds". */
function opener(lead = {}) {
  const hasQuestion = String(lead.question || "").trim();
  if (hasQuestion) {
    return cap(`Hi, you emailed about the website. You asked: ${lead.question} Let me answer that first.`);
  }
  return cap(`${DISCLOSURE} Can I take thirty seconds?`);
}

/**
 * brief(lead) → the task string handed to Bland.
 * lead: { business:{name,city,industry}, question, said, previewUrl, sender } 
 */
function brief(lead = {}) {
  const b = lead.business || {};
  const who = lead.sender || {};
  const lines = [
    `You are calling ${b.name || "a local business"}${b.city ? ` in ${b.city}` : ""}${b.industry ? `, a ${b.industry} business` : ""}.`,
    "",
    "STAGE ORDER. Follow it exactly, one stage at a time:",
    "1. open     - say who you are and that you are an AI, in one sentence, then ask for thirty seconds.",
    "2. disclose - if they hesitate, say the call is automated and it takes one minute.",
    `3. reason   - you sent them an email showing ${who.name || "the studio"} built them a working website preview, free to look at.`,
    "4. site     - give them the address, slowly, and offer to send it again while on the call.",
    "5. objection- answer at most two objections, plainly, with no pressure.",
    "6. close    - ask whether they want it. Get a yes, no, or a callback time, then end.",
    "",
    `FIRST LINE: ${opener(lead)}`,
    "",
  ];
  if (lead.question) lines.push(`THEY ASKED BY EMAIL: ${lead.question}`, "Answer this before anything else.", "");
  if (lead.said) lines.push(`WHAT THEY WROTE: "${lead.said}"`, "");
  if (lead.previewUrl) lines.push(`THE PREVIEW ADDRESS: ${lead.previewUrl}`, "");
  lines.push(
    "RULES:",
    "- One or two sentences per turn. Never a paragraph.",
    `- Whole call under ${MAX_SECONDS} seconds.`,
    "- Never invent a price, a warranty, a delivery date, or a guarantee.",
    "- If they say they are busy, ask for a better time and end.",
    "- If they say no, thank them and end. Do not push twice.",
    "- If you reach a phone menu, wait for a human or say \"operator\" once, then end.",
    `- If they ask something you cannot answer, say you will email it, and end.`,
  );
  return lines.join("\n");
}

/** nextState: pure transition. Unknown input holds the current stage (never stalls on undefined). */
function nextState(current, said = "") {
  const t = String(said || "").toLowerCase();
  if (!STATES.includes(current)) return "open";
  if (/\b(hang up|goodbye|bye now|not interested|no thanks)\b/.test(t)) return "close";
  if (/\b(who is this|are you (a )?(robot|ai|bot)|automated)\b/.test(t)) return "disclose";
  if (/\b(what('s| is) (this|it) (about|for)|why (are you|did you) call|how did you get)/.test(t)) return "reason";
  if (/\b(how much|how many|price|cost|charge|what does it do|show me)\b/.test(t)) return "site";
  if (/\b(but|however|already have|too busy|no time|send it|email me)\b/.test(t)) return "objection";
  if (/\b(yes|yeah|sure|okay|ok|sounds good|interested)\b/.test(t)) return "close";
  const i = STATES.indexOf(current);
  return STATES[Math.min(i + 1, STATES.length - 1)];
}

/**
 * extract(transcript) → { outcome, objection, callback, interested }
 * outcome is one of the four the pipeline stores.
 */
function extract(transcript = "") {
  const t = String(transcript || "").toLowerCase();
  const objections = [
    ["already-has-site", /(already (have|got) (a )?(site|website)|got one)/],
    ["too-expensive", /(too (much|expensive)|can('|)t afford|budget)/],
    ["no-time", /(too busy|no time|call back later)/],
    ["wants-manual", /(do it myself|someone else|my nephew|wordpress|wix|squarespace)/],
    ["not-interested", /(not interested|no thanks|don('|)t need)/],
  ];
  let objection = "";
  for (const [name, re] of objections) if (re.test(t)) { objection = name; break; }

  const asked = /(yes|yeah|sure|sounds good|interested|send (it|me)|go ahead|do it)/.test(t);
  const declined = /(not interested|no thanks|no thank you)/.test(t);
  const voicemail = /(leave a message|after the (beep|tone)|voicemail|answering machine)/.test(t);
  const wrongNumber = /(wrong number|no longer|not them)/.test(t);

  const time = t.match(/\b(monday|tuesday|wednesday|thursday|friday|tomorrow|next week)[^.?!]{0,40}\b(\d{1,2}(:\d{2})?\s*(am|pm)?)/);

  let outcome = "unclear";
  if (wrongNumber) outcome = "wrong-number";
  else if (voicemail && !asked) outcome = "voicemail";
  else if (asked && objection !== "not-interested") outcome = "interested";
  else if (declined || objection === "not-interested") outcome = "not-interested";
  else if (objection) outcome = "objection";

  return {
    outcome,
    interested: outcome === "interested",
    objection,
    callback: time ? time[0].trim() : "",
    length: String(transcript || "").split(/\s+/).filter(Boolean).length,
  };
}

module.exports = { brief, opener, cap, nextState, extract, STATES, DISCLOSURE, MAX_TOKENS, MAX_SECONDS };
