"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — REPLY MAILBOX
//
// Reads the outreach mailbox, matches a sender to a lead, strips the quoted
// thread and the signature, and pulls out the two things a reply is for:
// the question they asked and any number they gave.
//
// A reply never dials on its own. It only produces an approval record; the
// owner still says "call".
//
// No IMAP package is in package.json, so this speaks a minimal IMAP subset
// over TLS itself: LOGIN, SELECT, UID SEARCH, UID FETCH, LOGOUT.
// ═══════════════════════════════════════════════════════════════

const tls = require("tls");
const Gate = require("./approval-gate");

const SEEN = new Set();
const MAX_SEEN = 800;

// ── PURE: clean a reply down to what the person actually wrote ──
const QUOTE_HEADS = [
  /^-{2,}\s*original message\s*-{2,}$/i,
  /^on .{6,90} wrote:?$/i,
  /^from:\s*.+$/i,
  /^sent from my /i,
  /^_{5,}$/,
  /^>{1,}\s?/,
];

/** Drop quoted lines, "On … wrote:" blocks, signatures and disclaimers. */
function stripReply(body) {
  const lines = String(body || "").replace(/\r\n/g, "\n").split("\n");
  const out = [];
  let cutoff = false;
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const t = line.trim();
    if (QUOTE_HEADS.some((re) => re.test(t))) {
      // "On … wrote:" and "From:" put everything after them into the quote.
      if (!/^>{1,}/.test(t)) { cutoff = true; continue; }
      continue;
    }
    if (cutoff) continue;
    if (/^--\s*$/.test(t)) { cutoff = true; continue; }
    if (/^(unsubscribe|sent from my|this email and any files)/i.test(t)) { cutoff = true; continue; }
    out.push(line);
  }
  return out.join("\n").replace(/\n{3,}/g, "\n\n").trim();
}

/** A phone number the person wrote, in any common shape. */
function findPhone(text) {
  const m = String(text || "").match(/(\+?\d[\d\s().-]{6,}\d)/);
  if (!m) return "";
  const digits = m[1].replace(/[^0-9+]/g, "");
  if (digits.replace(/\D/g, "").length < 7) return "";
  return m[1].trim();
}

/** The sentence(s) that ask something. */
function findQuestion(text) {
  const sentences = String(text || "").split(/(?<=[?.!])\s+/).map((s) => s.trim()).filter(Boolean);
  const asked = sentences.filter((s) => /\?/.test(s));
  if (asked.length) return asked.slice(0, 2).join(" ").slice(0, 600);
  // No question mark but an ask: "call me on …", "send me a quote".
  const soft = sentences.filter((s) => /\b(call me|ring me|phone me|give me a (call|ring)|can you call|send (me|us)|what (is|are)|how much|how do)\b/i.test(s));
  return soft.slice(0, 2).join(" ").slice(0, 600);
}

/** Does this reply want a call? */
function wantsCall(text) {
  return /\b(call|ring|phone)\b/i.test(text) || !!findPhone(text);
}

// ── MINIMAL IMAP ────────────────────────────────────────────────
function lineReader(socket, onLine) {
  let buf = "";
  socket.on("data", (chunk) => {
    buf += chunk.toString("utf8");
    let i;
    while ((i = buf.indexOf("\r\n")) !== -1) {
      const line = buf.slice(0, i);
      buf = buf.slice(i + 2);
      onLine(line);
    }
  });
}

/** Run one IMAP session. Returns collected messages. */
async function session(conn, { user, pass, since = "" }) {
  return new Promise((resolve, reject) => {
    const socket = tls.connect({ host: conn.host, port: conn.port || 993, servername: conn.host, timeout: 20000 }, () => {
      let tag = 0;
      const waiters = new Map();
      let buffer = [];
      let fetching = false;

      const run = (cmd) => new Promise((res) => {
        const t = `a${++tag}`;
        waiters.set(t, res);
        socket.write(`${t} ${cmd}\r\n`);
      });

      lineReader(socket, (line) => {
        const m = line.match(/^(a\d+) (OK|NO|BAD)\b(.*)$/i);
        if (m && waiters.has(m[1])) {
          const res = waiters.get(m[1]);
          waiters.delete(m[1]);
          res({ ok: /ok/i.test(m[2]), text: m[3] || "" });
          return;
        }
        if (/FETCH/i.test(line)) { fetching = true; buffer = []; return; }
        if (fetching) {
          if (/^\)\s*$/.test(line)) { fetching = false; messages.push(buffer.join("\n")); buffer = []; }
          else buffer.push(line);
        }
      });

      const messages = [];
      (async () => {
        try {
          await new Promise((r) => socket.once("data", r));            // greeting
          if (!(await run(`LOGIN ${JSON.stringify(user)} ${JSON.stringify(pass)}`)).ok) throw new Error("IMAP login refused");
          if (!(await run(`SELECT INBOX`)).ok) throw new Error("IMAP SELECT refused");
          const search = since ? `UID SEARCH SINCE ${since}` : "UID SEARCH UNSEEN";
          const found = await run(search);
          const uids = (found.text.match(/\d+/g) || []).slice(-15);
          for (const uid of uids) {
            const r = await run(`UID FETCH ${uid} (BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)] BODY.PEEK[TEXT])`);
            if (r.ok) messages.push(buffer.join("\n"));
          }
          await run("LOGOUT");
          socket.end();
          resolve(messages);
        } catch (e) { try { socket.destroy(); } catch { /* gone */ } reject(e); }
      })();
    });
    socket.on("error", reject);
    socket.on("timeout", () => { try { socket.destroy(); } catch { /* gone */ } reject(new Error("IMAP timeout")); });
  });
}

function decodeHeader(raw) {
  const grab = (name) => {
    const m = raw.match(new RegExp(`^${name}:\\s*(.+)$`, "im"));
    if (!m) return "";
    return m[1].replace(/=\?[^?]+\?[BbQq]\?([^?]*)\?=/g, (all, body) => {
      try { return /^b/i.test(all.slice(2, 3)) ? Buffer.from(body, "base64").toString("utf8") : body; } catch { return body; }
    }).trim();
  };
  return { from: grab("From"), subject: grab("Subject"), date: grab("Date") };
}

function decodeBody(raw) {
  const idx = String(raw).search(/\r?\n\r?\n/);
  const body = idx === -1 ? String(raw) : String(raw).slice(idx).trim();
  return /content-transfer-encoding:\s*base64/i.test(raw)
    ? (() => { try { return Buffer.from(body.replace(/\s+/g, ""), "base64").toString("utf8"); } catch { return body; } })()
    : /=\r?\n/.test(body) ? body.replace(/=\r?\n/g, "").replace(/=([0-9A-F]{2})/gi, (_, h) => String.fromCharCode(parseInt(h, 16))) : body;
}

/**
 * poll({ deps }) → { checked, matched, requests }
 * Never throws. Matches a sender to a lead by the address the outreach came from.
 */
async function poll(deps = {}) {
  const user = String(process.env.IMAP_USER || "").trim();
  const pass = String(process.env.IMAP_PASS || "").trim();
  const host = String(process.env.IMAP_HOST || "imap.gmail.com").trim();
  if (!user || !pass) return { ok: false, reason: "no IMAP credentials", checked: 0, matched: 0, requests: [] };

  const conn = deps.connect || session;
  const Store = deps.store || require("./revamp-store");
  const Gate2 = deps.gate || Gate;
  const notify = deps.notify || (async () => {});

  let raw = [];
  try { raw = await conn({ host, port: Number(process.env.IMAP_PORT) || 993, user, pass }); }
  catch (e) { return { ok: false, reason: e.message, checked: 0, matched: 0, requests: [] }; }

  let matched = 0;
  const requests = [];
  for (const item of raw) {
    const h = decodeHeader(item);
    const address = (h.from.match(/<([^>]+)>/) || [, h.from])[1].trim().toLowerCase();
    if (!address || SEEN.has(address + h.date)) continue;
    SEEN.add(address + h.date);
    if (SEEN.size > MAX_SEEN) SEEN.clear();

    const job = await Store.findByNameOrId ? await findLeadBySender(Store, address) : null;
    if (!job) continue;
    matched++;

    const body = stripReply(decodeBody(item));
    const phone = findPhone(body);
    const question = findQuestion(body);
    const business = { ...(job.business || {}) };
    if (phone) business.phone = phone;

    const Preview = deps.preview || require("./preview");
    const preview = Preview.byLead(job.id);
    const r = Gate2.request({
      leadId: job.id, source: "reply", business,
      previewUrl: (preview && preview.slug ? require("./preview").publicUrl(preview.slug) : job.previewUrl) || "",
      said: body.slice(0, 900), question, number: phone,
    });
    if (!r.ok) continue;
    requests.push(r.id);
    await notify(Gate2.message(r.request));
  }
  return { ok: true, checked: raw.length, matched, requests };
}

async function findLeadBySender(Store, address) {
  const jobs = await Store.listJobs();
  return jobs.find((j) => String((j.business && j.business.email) || "").toLowerCase() === address) || null;
}

module.exports = { poll, stripReply, findPhone, findQuestion, wantsCall, decodeHeader, decodeBody };
