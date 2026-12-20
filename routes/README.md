# routes/ — server-side notification

Task mode sends four events to WhatsApp: `blocked`, `cause_confirmed`, `done`, `capped`.
Nothing else. The token lives in Render's environment, not in the exe.

## Mount it

In `server.js`, once, after the body parser and before the catch-all:

```js
app.use(require('./routes/notify')(process.env));
```

If `server.js` builds the app as `const app = express()`, that is the whole change.
If it exports a router instead, mount it the same way on that router.

## Environment (Render → Environment)

Only needed if you have no sender of your own. Task mode looks for one first:
an explicit `module`/`func` in the profile, then a `send_whatsapp()`-style
function in the tree, then a route the server already exposes, then a provider
whose env keys are present. `channel: "repo"` is the default and sends nothing
you have not already got.

| var | value |
| --- | --- |
| `JARVIS_WHATSAPP_TO` | your number, country code, no `+`, no spaces (or put it in the profile as `notify.to`) |

Explicit channels, if you would rather not reuse a sender:

| channel | vars |
| --- | --- |
| `callmebot` | `CALLMEBOT_KEY` — free, one `allow` message to +34 621 27 21 81 from your number |
| `twilio` | `TWILIO_SID` / `TWILIO_TOKEN` / `TWILIO_FROM` |
| `waha` / `ultramsg` / `greenapi` / `meta` | the provider's own keys |

Check what it would use, without sending anything:

```powershell
python taskmode.py --profile profiles\scramjet\profile.json notify-probe
```

## Check it

```powershell
curl.exe https://jarvis-os-48qr.onrender.com/api/notify/health
```

`{"ok":true,"hasKey":true,"hasTo":true}` means it is wired. With no sender found anywhere it reports that once and the loop carries on —
the feed is a convenience, not a dependency.
