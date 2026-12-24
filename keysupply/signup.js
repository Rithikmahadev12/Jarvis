'use strict';
/**
 * keysupply/signup.js — burn a free identity to mint a key, verify it, keep it.
 *
 * A recipe is declarative: where to go, what to fill, what the key looks like.
 * The signing is done by a driver (Playwright by default) so this file stays
 * testable off-network with a fake driver.
 *
 * Contract: run(idExpr) -> { ok, key, why? }. It never throws for a provider
 * fault; it returns ok:false so the caller can fall back to WhatsApp.
 */

const { getMailbox } = require('./mailbox');
const sms = require('./sms');
const registry = require('./registry');
const { setKey } = require('./env-write');

const KEY_SHAPES = {
  bland: /[A-Za-z0-9_-]{32,}/,
  groq: /gsk_[A-Za-z0-9]{40,}/,
  gemini: /AIza[A-Za-z0-9_-]{35}/,
  inferway: /[A-Za-z0-9_-]{24,}/,
  firecrawl: /fc-[A-Za-z0-9]{24,}/,
  elevenlabs: /[a-f0-9]{32}/,
};

const RECIPES = {
  bland: { url: 'https://app.bland.ai/signup', emailSel: 'input[type=email]', passSel: 'input[type=password]', needsSms: false, keyPage: 'https://app.bland.ai/dashboard?page=api', key: KEY_SHAPES.bland },
  groq: { url: 'https://console.groq.com/signup', emailSel: 'input[type=email]', passSel: 'input[type=password]', needsSms: false, keyPage: 'https://console.groq.com/keys', key: KEY_SHAPES.groq },
  gemini: { url: 'https://aistudio.google.com/apikey', emailSel: null, passSel: null, needsSms: true, keyPage: 'https://aistudio.google.com/apikey', key: KEY_SHAPES.gemini },
  inferway: { url: 'https://inferway.ai/signup', emailSel: 'input[type=email]', passSel: 'input[type=password]', needsSms: false, keyPage: 'https://inferway.ai/keys', key: KEY_SHAPES.inferway },
  firecrawl: { url: 'https://firecrawl.dev/signin', emailSel: 'input[type=email]', passSel: 'input[type=password]', needsSms: false, keyPage: 'https://firecrawl.dev/app/api-keys', key: KEY_SHAPES.firecrawl },
  elevenlabs: { url: 'https://elevenlabs.io/sign-up', emailSel: 'input[type=email]', passSel: 'input[type=password]', needsSms: true, keyPage: 'https://elevenlabs.io/app/settings/api-keys', key: KEY_SHAPES.elevenlabs },
};

function driver() {
  try { return require('./driver'); } catch (e) {
    if (e.code === 'NO_BROWSER') throw e;
    throw e;
  }
}

/** Pick a key out of page text / JSON. */
async function scrapeKey(page, shape) {
  const text = await page.$eval('body', (el) => el.innerText).catch(() => '');
  const hit = shape.exec(text || '');
  if (hit) return hit[0];
  return null;
}

/**
 * @param {string} id      provider id
 * @param {object} [opts]  { drv, useSms, dryRun, envFile }
 */
async function run(id, opts = {}) {
  const e = registry.entry(id);
  const recipe = RECIPES[String(id || '').toLowerCase()];
  if (!e || !recipe) return { ok: false, why: 'no recipe for ' + id };
  if (registry.budgetLeft(id) <= 0) return { ok: false, why: 'attempt budget spent' };
  registry.spend(id);

  const drv = opts.drv || driver();

  // Identity: temp gmail alias, else temp SMS number for forms that demand one.
  const mb = opts.mailbox || getMailbox(opts.mailboxOpts);
  let identity;
  try { identity = await mb.resolve({ count: 1 }); } catch (err) { return { ok: false, why: 'no mailbox: ' + err.message }; }

  let number = null;
  const needSms = opts.useSms === undefined ? recipe.needsSms : opts.useSms;
  if (needSms) {
    try { const got = await sms.acquire(); number = got.number; opts._smsProvider = got.provider; }
    catch (err) { return { ok: false, why: 'no sms number: ' + err.message, email: identity.email }; }
  }

  let page = null;
  try {
    page = await drv.open(recipe.url);
    await drv.fill(page, recipe.emailSel, identity.email);
    if (recipe.passSel) await drv.fill(page, recipe.passSel, opts.password || 'Jarvis!' + Math.random().toString(36).slice(2, 10));
    if (number) await drv.fill(page, 'input[type=tel]', number);
    await drv.submit(page);

    // Verification mail → code.
    const code = await drv.waitCode ? await drv.waitCode(page, mb) : (await mb.waitForCode()).code;
    if (code) await drv.fillCode(page, code);

    if (number) {
      const body = await sms.waitFor(number, opts._smsProvider);
      const digits = (/(\d{4,8})/.exec(body) || [])[1];
      if (digits) await drv.fillCode(page, digits);
    }

    await drv.goto(page, recipe.keyPage);
    const key = await (drv.scrape ? drv.scrape(page, recipe.key) : scrapeKey(page, recipe.key));
    if (!key) return { ok: false, why: 'signed up but found no key on ' + recipe.keyPage, email: identity.email };

    // Verify before it can overwrite a working key.
    const good = await registry.probe(id, key);
    if (good === false) return { ok: false, why: 'new key failed its probe', email: identity.email, key };

    if (!opts.dryRun) setKey(e.env, key, { file: opts.envFile });
    return { ok: true, key, env: e.env, label: e.label, email: identity.email, via: identity.via, verified: good === true };
  } catch (err) {
    return { ok: false, why: err.message, email: identity.email, code: err.code };
  } finally {
    if (page) await drv.close?.(page).catch?.(() => {});
    if (identity.mailbox?.closeBrowser) await identity.mailbox.closeBrowser().catch?.(() => {});
  }
}

module.exports = { run, RECIPES, KEY_SHAPES, scrapeKey };
