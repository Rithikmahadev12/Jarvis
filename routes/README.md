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

| var | value |
| --- | --- |
| `NOTIFY_CHANNEL` | `callmebot` (default) or `twilio` |
| `CALLMEBOT_KEY` | your CallMeBot API key |
| `JARVIS_WHATSAPP_TO` | your number, `447...` style, country code, no `+`, no spaces |
| `TWILIO_SID` / `TWILIO_TOKEN` / `TWILIO_FROM` | only if you switch to Twilio |

CallMeBot setup is one message: you send `allow` to +34 621 27 21 81 from your
number and it replies with a key. It is free and it is rate-limited, which is fine
for four events.

## Check it

```powershell
curl.exe https://jarvis-os-48qr.onrender.com/api/notify/health
```

`{"ok":true,"hasKey":true,"hasTo":true}` means it is wired. If the route is not
mounted, the exe falls back to talking to CallMeBot directly with `CALLMEBOT_KEY`
and `JARVIS_WHATSAPP_TO` from its own environment — same messages, token on disk.
