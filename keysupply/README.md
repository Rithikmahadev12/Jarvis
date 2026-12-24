# keysupply

Jarvis refills its own keys before it bothers you.

```js
const ks = require('./keysupply');
ks.setNotifier(sendToOwner);            // once, at boot
const r = await ks.resupply('bland', { reason: '402 at dial' });
```

## Order of operations

1. `registry.isExhausted(id, { status, body })` — only a real empty signature
   counts (402, credit/quota copy). A 500 or a timeout does not.
2. Budget gate — per-provider attempts, so a broken recipe can't spin.
3. `signup.run` — temp gmail alias from mailticking, temp SIM only for forms
   that demand one, recipe driver, code off the inbox, key off the dashboard.
4. Probe the new key. It never overwrites a working key unverified.
5. `env-write.setKey` — replace the line, `.env.bak`, no duplicate, no
   unrelated lines touched.
6. One WhatsApp: the key, where to set it (`Render → Environment`), done.

If any step fails you get asked, not left guessing.

## mailticking detail

The Gmail branch is types `1,2,3` (dot / plus / googlemail). All three land in
one base inbox, so a burned mailbox burns the set — that is why the WhatsApp
fallback exists rather than retrying another type. `429` is a captcha, not a
throttle: `mailbox-browser.js` drives `/change`, clicks the change icon, clicks
`a.b.c@gmail.com`, activates, and reads `#active-mail` instead.

## Files

| file | job |
|---|---|
| `mailbox.js` | create / activate / read aliases, code extraction, JSON → browser fallback |
| `mailbox-browser.js` | the path that survives Cloudflare |
| `sms.js` | temp numbers behind one interface, bounded waits |
| `signup.js` | recipes, identity burn, key scrape, probe, one retry |
| `env-write.js` | atomic in-place `.env` rewrite |
| `registry.js` | refillable list, exhaustion signatures, budgets, probes |
| `driver.js` | Playwright wrapper (`INSTALL.md`: `npx playwright install chromium`) |

## Adopting a key you send back

``call` / `email` gate replies are unaffected; for keys the owner pastes:

```js
ks.adopt('bland', 'THE_KEY');   // rewrites .env and clears the budget
```

## Tests

`node --test tests/keysupply.test.js` — offline, fixture-driven.
