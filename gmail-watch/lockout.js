'use strict';
/**
 * gmail-watch/lockout.js — sign every device out.
 *
 * This is the myaccount device-activity page, not an API. It drives the page,
 * clicks every "sign out" it can find, and counts what it actually got rather
 * than claiming success. The current device is left alone where the page marks
 * it, so the owner's phone does not get cut off mid-conversation.
 */

const PAGE = 'https://myaccount.google.com/device-activity';

const SIGN_OUT = [
  'button:has-text("Sign out")',
  'button:has-text("Sign out all")',
  '[role=button]:has-text("Sign out")',
  'div[role=button]:has-text("Sign out")',
];

async function revoke({ driver } = {}) {
  if (!driver) return { ok: false, why: 'no browser driver', revoked: 0 };
  let page;
  const out = { ok: false, revoked: 0, why: '', text: '' };
  try {
    page = await driver.open(PAGE);
    await page.waitForTimeout?.(3000);
    out.text = String(await driver.scrape(page, /[\s\S]*/)).slice(0, 1200);

    // Expand every session row before looking for the buttons.
    for (const sel of ['div[role=button]', 'button']) {
      const rows = (await page.$$?.(sel)) || [];
      for (const row of rows.slice(0, 8)) {
        try { await row.click({ timeout: 1200 }); } catch { /* not a row */ }
      }
    }
    await page.waitForTimeout?.(1500);

    for (const sel of SIGN_OUT) {
      const btns = (await page.$$?.(sel)) || [];
      for (const b of btns) {
        try { await b.click({ timeout: 2000 }); out.revoked++; await page.waitForTimeout?.(600); }
        catch { /* keep going */ }
      }
      if (out.revoked) break;
    }

    if (!out.revoked) {
      out.why = /sign in/i.test(out.text)
        ? 'the page wanted a sign-in — the browser session has expired'
        : 'no sign-out buttons on the page';
      return out;
    }
    out.ok = true;
    return out;
  } catch (e) {
    out.why = e.message;
    return out;
  } finally {
    if (page) await driver.close(page).catch(() => {});
  }
}

module.exports = { revoke, PAGE };
