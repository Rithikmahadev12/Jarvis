# Tool module contract

A capability is a folder. Nothing else. Drop it in `tools/generated/` (or
`tools/builtin/` for hand-written ones) and it is live on the next boot — no
edit to `hermes-engine.js`, no keyword in `whatsapp-tools.js`.

```
tools/<builtin|generated>/<folder>/
  manifest.json    required — name, description, args, flags, example
  handler.js       required — module.exports = async (args, ctx) => result
  selftest.js      required — module.exports = async (ctx) => true
```

`tools/quarantine/` is written by the loader, never by hand: a module that
fails validation or its selftest is moved there with a `QUARANTINE.txt` saying
why, and the app boots without it.

## manifest.json

```json
{
  "name": "read_mutes",
  "description": "List which WhatsApp notices are currently muted and when they resume. Use when the user asks what Jarvis is not texting them about.",
  "args": { "type": "object", "properties": {} },
  "flags": ["muteless"],
  "example": "what are you not texting me about",
  "generation": 1
}
```

- `name` — `^[a-z][a-z0-9_]{2,39}$`, unique across the whole registry. The
  folder name is free-form; the manifest name is what the brain calls.
- `description` — the only thing the model reads when choosing. Say what it
  does and *when to use it*, in the user's words. Max 400 chars.
- `args` — JSON Schema object, same shape OpenAI function calling takes.
- `flags` — any of:
  - `screen` — needs a display; hidden from WhatsApp, kept for the web chat.
  - `ownerOnly` — never offered to a non-owner account.
  - `never` — never offered over WhatsApp at all (secrets).
  - `muteless` — the tool itself is not a notification, so it has no mute id.
- `example` — one realistic user sentence. Used by the composer and the docs.

## handler.js

```js
module.exports = async function handler(args, ctx) {
  return { reply: "text to send back" };
};
```

- `args` is already parsed and coerced to an object; never trust its contents.
- `ctx` carries `{ userKey, T, replyTo, registry, now }` — use `ctx.registry.run()`
  to chain other tools rather than requiring them.
- Return `{ reply }` (or a bare string). The scheduler treats `reply` as the
  message body.
- Throw on a real failure. The caller catches, tells the user, and — for a
  generated module — quarantines the folder.

## selftest.js

```js
module.exports = async function selftest(ctx) {
  if (!Array.isArray(require("../../mutes").list())) throw new Error("list() broke");
  return true;
};
```

Runs at boot and again before a generated module is adopted. Return truthy or
throw. It must not touch the network, a display, or `.env` — 4 second timeout.
Anything that needs a key belongs behind a lazy `require` inside the handler,
never at module top level, or the selftest will fail for the wrong reason.

## Limits

- Only Node stdlib and packages already in `package.json`. Render cannot
  `npm install` mid-run, so a new dependency means a package.json change and a
  redeploy.
- `handler.js` ≤ 20 KB, whole module ≤ 32 KB. One capability per folder; if it
  needs two, write two.
- No display on the Render box: anything visual gets the `screen` flag and
  stays Windows-side.
