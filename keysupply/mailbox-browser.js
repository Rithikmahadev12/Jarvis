'use strict';
/**
 * keysupply/mailbox-browser.js — the path that survives a captcha.
 *
 * mailticking throws 429 + captcha under load and sits behind Cloudflare, so
 * this is load-bearing, not a convenience. It does what a person does:
 * open /change, click the change icon, click the a.b.c@gmail.com row,
 * activate, then read the code off #active-mail.
 *
 * Playwright is required lazily so hosts without the browser build still boot.
 */

const { Mailbox, sleep, CODE_RE } = require('./mailbox');

const BASE = () => (process.env.MAILTICKING_BASE || 'https://www.mailticking.com').replace(/\/+$/, '');

function loadPlaywright() {
  try { return require('playwright'); } catch (e) {
    try { return require('playwright-core'); } catch (e2) {
      const err = new Error('playwright not installed — run `npx playwright install chromium`');
      err.code = 'NO_BROWSER';
      throw err;
    }
  }
}

/**
 * @returns {Promise<{email:string, aliases:string[], mailbox:Mailbox}>}
 */
async function browserResolve({ count = 1, base = BASE(), headless = true, timeoutMs = 45000 } = {}) {
  const { chromium } = loadPlaywright();
  const browser = await chromium.launch({ headless, args: ['--disable-blink-features=AutomationControlled'] });
  try {
    const ctx = await browser.newContext({
      userAgent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
      viewport: { width: 1280, height: 900 },
    });
    const page = await ctx.newPage();
    await page.goto(base + '/change', { waitUntil: 'domcontentloaded', timeout: timeoutMs });
    await page.waitForFunction(() => !/Just a moment/i.test(document.title), null, { timeout: timeoutMs });

    // The change icon opens the prefix menu.
    for (const sel of ['#changeIcon', '#change', '.change-icon', 'a[href*="change"]', 'button:has-text("Change")']) {
      const el = await page.$(sel);
      if (el) { await el.click({ timeout: 5000 }).catch(() => {}); break; }
    }
    await page.waitForTimeout(600);

    // Click the dot alias row, then the next ones if we were asked for more.
    const aliases = [];
    const rows = page.locator('text=/[a-z0-9._]+@gmail\\.com/i');
    const n = await rows.count();
    for (let i = 0; i < n && aliases.length < Math.max(1, count); i++) {
      const row = rows.nth(i);
      const email = (await row.innerText().catch(() => '')).trim().split(/\s+/)[0];
      if (!/@(gmail|googlemail)\.com$/i.test(email)) continue;
      await row.click({ timeout: 5000 }).catch(() => {});
      await page.waitForTimeout(400);
      for (const sel of ['#activateBtn', 'button:has-text("Activate")', '#activate']) {
        const b = await page.$(sel);
        if (b) { await b.click({ timeout: 4000 }).catch(() => {}); break; }
      }
      await page.waitForTimeout(500);
      aliases.push(email);
    }
    if (!aliases.length) throw new Error('browser path found no Gmail alias rows');

    // Hand the session cookies to the JSON client so both paths agree.
    const cookies = await ctx.cookies();
    const mailbox = new Mailbox({ base });
    for (const c of cookies) mailbox._cookies.set(c.name, c.value);
    mailbox.active = aliases[0];
    mailbox.created = aliases;

    // Read the live inbox element before closing, in case the JSON API stays walled.
    mailbox._pageRead = async () => {
      const html = await page.$eval('#active-mail, #inbox, body', (el) => el.innerText).catch(() => '');
      return [{ subject: '', body: html }];
    };

    const got = { email: aliases[0], aliases, mailbox, browser, ctx, page };
    // Keep the browser alive for the code wait; caller closes via mailbox.closeBrowser.
    mailbox.closeBrowser = async () => { await ctx.close().catch(() => {}); await browser.close().catch(() => {}); };
    return got;
  } catch (e) {
    await browser.close().catch(() => {});
    throw e;
  }
}

/** Read a code straight off the open page (last resort path). */
async function codeFromPage(page, { timeoutMs = 180000, intervalMs = 4000 } = {}) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const txt = await page.$eval('#active-mail, #inbox, body', (el) => el.innerText).catch(() => '');
    const hit = CODE_RE.exec(txt || '');
    if (hit) return hit[1];
    await sleep(intervalMs);
  }
  return null;
}

module.exports = { browserResolve, codeFromPage };
