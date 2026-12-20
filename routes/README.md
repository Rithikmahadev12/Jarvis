# Routes

`/api/notify` — one place to send a task-mode message, so the exe never holds a
token. Payload is `{ "event", "cycle", "url", "screenshot?" }`.

Events are exactly four: `blocked`, `confirmed`, `done`, `capped`. One message
each, never repeats.

Set the sender's own env vars on the host and keep them out of the repo. Without
them the adapter falls through the discovery order below and, failing that, the
run continues with no feed — the loop never depends on notifications.

Discovery order in `adapters/notify.py`: a `module`/`func` pinned in the run
profile, then a `send_whatsapp`-style function anywhere in the tree, then a route
this server already exposes, then a provider whose env keys are set. `python
taskmode.py notify-probe` prints what it would pick without sending anything.
