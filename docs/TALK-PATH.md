# Talk path: where typed input goes, and where it died

`didn't catch that` was never a chat error. It is the empty-transcript line in
`controller.on_transcript`, and typed text was reaching it.

## The chain, in order

1. `submit(text)` in `jarvis_cat/controller.py`.
2. `voice.is_start_phrase(text)` — "hey jarvis", "jarvis" and friends. If it matches, the
   bar closes and a listening turn starts; the text is consumed, no chat is sent.
3. Otherwise `_chat_worker` POSTs `{server_url}/api/chat` and reads `.reply`.

`JarvisClient` reads `server_url`, whose default is `http://localhost:3000`. That server is
spawned by `ServerManager.ensure_running`, which needed `node` on PATH and `server.js` under
`config.repo_root()`. Frozen, `repo_root()` walked up from `__file__` inside PyInstaller's
temp dir and returned `None`, so the server was never started.

Then, with no brain:

* `voice_up` failed, `_stt_worker` emitted `""` for **any** exception, and `on_transcript`
  said "didn't catch that" — swallowing the real reason.
* `start_phrase` still matched first, so a typed "hey jarvis" opened the mic on a dead brain.

## What changed

* `repo_root(cfg)` tries `JARVIS_HOME`, the `jarvis_home` setting, the data dir,
  `~/Jarvis`, the source tree, the bundle, and the cwd — and only returns a folder that
  actually holds `server.js`. `server_problem()` names the missing file (or missing
  `node_modules`) instead of returning a bare `None`.
* `ServerManager.preflight()` POSTs a real `/api/chat` and a real `/api/transcribe` and
  returns `(chat_ok, stt_ok, why)`. `_boot_server` only sets `brain_ok` when the chat route
  answers, so "server up, route missing" is no longer health.
* `submit()` checks `brain_ok` before `is_start_phrase`, so a typed wake word says the reason
  instead of opening a deaf mic.
* `_textbar_submit` opens the in-cat bar and says the reason when the brain is down.
* `_stt_worker` keeps the exception text (and the offline reason) instead of emitting `""`;
  `on_transcript` prints it. `didn't catch that` now means silence, nothing else.

## If it still fails

The exe needs a checkout with `node_modules` present, or a hosted `JARVIS_URL`. Set
`JARVIS_HOME` (or `jarvis_home` in the config) to the Jarvis folder. The preflight line in
the log names the hop that failed.
