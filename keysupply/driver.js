'use strict';
/**
 * keysupply/driver.js — the browser bits of signup.js, Playwright wrapper.
 *
 * Only used on hosts with a passed-in driver or playwright installed:
 *   npx playwright install chromium
 * Headless by default; KEYSUPPLY_HEADLESS=0 opens a window for debugging.
 */

const { CODE_RE } = require('./mailbox');

function load() {
  try { return require('playwright'); } catch (e) {
    try { return require('playwright-core'); } catch (e2) {
      const err = new Error('playwright not installed — run `npx playwright install chromium`');
      err.code = 'NO_BROWSER';
      throw err;
    }
  }
}

async function launch(opts = {}) {
  const { chromium } = load();
  const browser = await chromium.launch({
    headless: opts.headless !== undefined ? opts.headless : process.env.KEYSUPPLY_HEADLESS !== '0',
    args: ['--disable-blink-features=AutomationControlled'],
  });
  const ctx = await browser.newContext({
    userAgent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
    viewport: { width: 1280, height: 900 },
  });
  const page = await ctx.newPage();
  page._jarvisBrowser = browser;
  page._jarvisCtx = ctx;
  return page;
}

async function open(url, { timeoutMs = 45000 } = {}) {
  const page = await launch();
  await page.goto(url, { waitUntil: 'domcontentloaded', timeout: timeoutMs });
  return page;
}

async function fill(page, sel, value) {
  if (!sel) return false;
  const el = await page.$(sel);
  if (!el) return false;
  await el.fill(String(value));
  return true;
}

async function submit(page) {
  for (const sel of ['button[type=submit]', 'input[type=submit]', 'button:has-text("Sign")', 'button:has-text("Create")', 'button:has-text("Continue")']) {
    const el = await page.$(sel);
    if (el) { await el.click({ timeout: 8000 }).catch(() => {}); return true; }
  }
  await page.keyboard.press('Enter').catch(() => {});
  return false;
}

async function fillCode(page, code) {
  if (!code) return false;
  for (const sel of ['input[autocomplete=one-time-code]', 'input[name*=code]', 'input[type=tel]', 'input[inputmode=numeric]']) {
    const el = await page.$(sel);
    if (el) { await el.fill(String(code)); await submit(page); return true; }
  }
  return false;
}

async function goto(page, url, { timeoutMs = 45000 } = {}) {
  await page.goto(url, { waitUntil: 'domcontentloaded', timeout: timeoutMs });
  await page.waitForTimeout(1500);
}

async function scrape(page, shape) {
  const text = await page.$eval('body', (el) => el.innerText).catch(() => '');
  const hit = shape.exec(text || '');
  return hit ? hit[0] : null;
}

/** Prefer the inbox; fall back to the page if the API stays walled. */
async function waitCode(page, mailbox) {
  try { return (await mailbox.waitForCode()).code; } catch {
    const deadline = Date.now() + 90000;
    while (Date.now() < deadline) {
      const txt = await page.$eval('body', (el) => el.innerText).catch(() => '');
      const hit = CODE_RE.exec(txt || '');
      if (hit) return hit[1];
      await page.waitForTimeout(3000);
    }
    return null;
  }
}

async function close(page) {
  try { await page._jarvisCtx?.close(); } catch { /* ignore */ }
  try { await page._jarvisBrowser?.close(); } catch { /* ignore */ }
}

module.exports = { launch, open, fill, submit, fillCode, goto, scrape, waitCode, close };
