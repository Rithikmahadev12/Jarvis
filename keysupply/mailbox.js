'use strict';
/**
 * keysupply/mailbox.js — temp Gmail aliases from mailticking.
 *
 * The Gmail branch is types 1/2/3 (dot, plus, googlemail). Those three land in
 * ONE base inbox, so a burned mailbox burns the whole set — callers must treat
 * `aliasesDry` as "go to WhatsApp", not "retry another type".
 *
 * Two paths, same interface:
 *   JSON path (here)   — fast, breaks with 429 + captcha under load.
 *   browser path       — mailbox-browser.js, drives the /change page.
 * resolve() tries JSON and falls through to the browser on 429/captcha.
 */

const BASE = () => (process.env.MAILTICKING_BASE || 'https://www.mailticking.com').replace(/\/+$/, '');
const GMAIL_TYPES = [1, 2, 3];
const CODE_RE = /(?<!\d)(\d{6})(?!\d)/;

class CaptchaError extends Error {
  constructor(msg) { super(msg || 'mailticking returned a captcha'); this.code = 'CAPTCHA'; }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function jarFrom(setCookie, name) {
  if (!Array.isArray(setCookie)) return null;
  for (const c of setCookie) {
    const m = new RegExp('(?:^|;\\s*)' + name + '=([^;]+)').exec(String(c));
    if (m) return m[1];
  }
  return null;
}

const local = (email) => String(email).split('@')[0];
// Dot aliases are the ones mailticking's change icon hands out first; plus and
// googlemail forms come after. Rank on the local part — the domain always has a dot.
const dotRank = (email) => (local(email).includes('.') ? 0 : local(email).includes('+') ? 1 : 2);

class Mailbox {
  /**
   * @param {object} [opts]
   * @param {Function} [opts.fetch]  injected for tests
   * @param {string}   [opts.base]
   */
  constructor(opts = {}) {
    this._fetch = opts.fetch || globalThis.fetch;
    this._base = (opts.base || BASE()).replace(/\/+$/, '');
    this._cookies = new Map();
    this.created = [];
    this.active = null;
  }

  _cookieHeader() {
    return [...this._cookies.entries()].map(([k, v]) => `${k}=${v}`).join('; ');
  }

  async _req(path, init = {}) {
    const headers = Object.assign(
      {
        'content-type': 'application/json',
        'accept': 'application/json, text/plain, */*',
        'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Jarvis-Keysupply/1.0',
        'referer': this._base + '/',
      },
      init.headers || {}
    );
    const cookie = this._cookieHeader();
    if (cookie) headers.cookie = cookie;

    const res = await this._fetch(this._base + path, Object.assign({}, init, { headers }));
    const setCookie = res.headers && res.headers.get ? res.headers.getSetCookie?.() || [] : [];
    for (const c of setCookie) {
      const m = /^([^=]+)=([^;]*)/.exec(String(c));
      if (m) this._cookies.set(m[1].trim(), m[2]);
    }
    const text = await res.text();
    let json = null;
    try { json = text ? JSON.parse(text) : null; } catch { /* html page */ }

    if (res.status === 429) {
      const j = jarFrom(setCookie, 'active_mailbox');
      throw new CaptchaError('mailticking rate limit / captcha (429)' + (j ? ' [active_mailbox set]' : ''));
    }
    if (/Just a moment|cf-challenge|h-captcha|g-recaptcha/i.test(text) && !json) {
      throw new CaptchaError('mailticking served a captcha page instead of JSON');
    }
    if (!res.ok) throw new Error(`mailticking ${path} -> HTTP ${res.status}: ${text.slice(0, 180)}`);
    return json;
  }

  /** Create aliases. Returns the Gmail ones, dot first. */
  async create(count = 3) {
    const json = await this._req('/get-mailbox', {
      method: 'POST',
      body: JSON.stringify({ types: GMAIL_TYPES }),
    });
    const list = [].concat(json?.emails || [], json?.mailboxes || [], json?.data || []);
    const picked = list
      .map((e) => (typeof e === 'string' ? { email: e } : e))
      .filter((e) => e && typeof e.email === 'string' && /@gmail\.com$|@googlemail\.com$/i.test(e.email))
      .sort((a, b) => dotRank(a.email) - dotRank(b.email));
    this.created = picked.map((e) => e.email).slice(0, Math.max(1, count));
    if (!this.created.length) throw new Error('mailticking returned no Gmail aliases');
    return this.created;
  }

  /** Activate one alias and pin it on the session cookie. */
  async activate(email) {
    const json = await this._req('/activate-email', {
      method: 'POST',
      body: JSON.stringify({ email }),
    });
    this.active = email;
    this._cookies.set('active_mailbox', email);
    return json;
  }

  /** Set the prefix the way the change-icon page does. */
  async setPrefix(prefix) {
    const json = await this._req('/change', {
      method: 'POST',
      body: JSON.stringify({ prefix }),
    });
    return json;
  }

  /** Poll the active inbox, newest first. */
  async inbox() {
    if (!this.active) throw new Error('no active mailbox');
    const json = await this._req('/get-emails', {
      method: 'POST',
      body: JSON.stringify({ email: this.active }),
    });
    const raw = [].concat(json?.emails || json?.messages || json?.data || []);
    return raw.map((m) => (typeof m === 'string'
      ? { subject: '', body: m }
      : { subject: m.subject || '', body: m.body || m.text || m.html || '', at: m.date || m.at || '' }));
  }

  /** Wait for a mail matching `match`, bounded. Returns the message. */
  async waitForCode({ match = null, timeoutMs = 180000, intervalMs = 4000 } = {}) {
    const deadline = Date.now() + timeoutMs;
    let last = [];
    while (Date.now() < deadline) {
      last = await this.inbox();
      const scored = last
        .map((m) => ({ m, s: (/verif|code|confirm|sign|welcome|activat/i.test(m.subject + ' ' + m.body) ? 1 : 0) }))
        .sort((a, b) => b.s - a.s);
      for (const { m } of scored) {
        const hay = `${m.subject}\n${m.body}`;
        if (match && !match.test(hay)) continue;
        const hit = CODE_RE.exec(hay);
        if (hit) return { code: hit[1], message: m };
      }
      await sleep(intervalMs);
    }
    const err = new Error('no verification code arrived');
    err.code = 'NO_CODE';
    err.inboxSize = last.length;
    throw err;
  }

  /** JSON path, then browser path. Returns { email, via }. */
  async resolve({ count = 1, browserFallback = true } = {}) {
    try {
      const aliases = await this.create(count);
      await this.activate(aliases[0]);
      return { email: aliases[0], aliases, via: 'json', mailbox: this };
    } catch (e) {
      if (!browserFallback || !(e instanceof CaptchaError)) throw e;
      const { browserResolve } = require('./mailbox-browser');
      const got = await browserResolve({ count, base: this._base });
      return { email: got.email, aliases: got.aliases, via: 'browser', mailbox: got.mailbox || this };
    }
  }
}

/** Single shared mailbox for a run. */
let shared = null;
function getMailbox(opts) {
  if (!shared || opts) shared = new Mailbox(opts);
  return shared;
}

module.exports = { Mailbox, CaptchaError, getMailbox, GMAIL_TYPES, CODE_RE, sleep };
