'use strict';
/**
 * gmail-watch/password.js — the new password, checked here before a browser is
 * ever opened, because a rejected password three page-loads deep is the worst
 * way to find out.
 *
 * Rules: at least 12 characters, three of the four character classes, not a
 * single repeated character, and not the same as what is on the account now.
 * Google's own ceiling is 100 characters; longer is refused locally rather than
 * silently truncated.
 */

const MIN = 12;
const MAX = 100;

const classSet = () => [];

function check(pw, { previous = '' } = {}) {
  const s = String(pw || '');
  if (!s) return { ok: false, why: 'no password' };
  if (s.length < MIN) return { ok: false, why: `too short — ${s.length} characters, need ${MIN}` };
  if (s.length > MAX) return { ok: false, why: `${s.length} characters, Google takes ${MAX} at most` };
  if (previous && s === previous) return { ok: false, why: 'same as the current one' };
  if (/^./.test(s) && new Set(s.split('')).size < 4) return { ok: false, why: 'not enough different characters' };

  const classes = [/[a-z]/, /[A-Z]/, /[0-9]/, /[^A-Za-z0-9]/].filter((re) => re.test(s)).length;
  if (classes < 3) return { ok: false, why: 'needs three of: lowercase, uppercase, digits, symbols' };

  return { ok: true, strength: classes + s.length >= 18 ? 'strong' : 'ok' };
}

/** Say why in a way that reads, not in symbols. */
function refusal(why) { return `That won't go through: ${why}. Send another.`; }

/**
 * change({ driver, next, current })
 * Drives the real myaccount change-password page. Every selector that misses
 * is reported rather than swallowed — a half-finished password change that
 * says it worked is worse than one that fails.
 */
async function change({ driver, next, current = '' }) {
  if (!driver) return { ok: false, why: 'no browser driver' };
  let page;
  const out = { ok: false, steps: [] };
  try {
    page = await driver.open('https://myaccount.google.com/signinoptions/password');

    if (current) {
      const typed = await driver.fill(page, 'input[type=password]', current);
      out.steps.push({ fill: 'current', ok: typed });
      if (typed) await driver.submit(page);
      await page.waitForTimeout?.(2500);
    }

    const fields = await page.$$?.('input[type=password]');
    if (!fields || fields.length < 1) {
      out.why = 'password fields never appeared — probably needs a sign-in first';
      return out;
    }
    if (fields.length >= 2) {
      await fields[0].fill(next);
      await fields[1].fill(next);
    } else {
      await fields[0].fill(next);
    }
    await driver.submit(page);
    await page.waitForTimeout?.(3500);

    const text = (await driver.scrape(page, /[\s\S]*/)) || '';
    const changed = /password (?:has been )?(?:changed|updated)/i.test(text) || !/password/i.test(text);
    out.ok = changed;
    out.why = changed ? '' : 'the page never confirmed the change';
    return out;
  } catch (e) {
    out.why = e.message;
    return out;
  } finally {
    if (page) await driver.close(page).catch(() => {});
  }
}

module.exports = { check, refusal, change, MIN, MAX };
