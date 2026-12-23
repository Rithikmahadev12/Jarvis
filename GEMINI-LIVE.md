# gemini-live as a hands brain

The streaming path already existed in `vendor/freefall/providers/gemini_live.py`: continuous frames from the ring buffer, clamped to 1 fps, plus `contextWindowCompression` and `sessionResumption` so a session outlives the 2-minute uncompressed limit and the ~10-minute socket rotation. This work makes it *selectable*, hardens it, and puts inferway behind it. It does not make it the default.

## Turning it on

```json
{
  "hands": {
    "provider": "gemini-live",
    "live_model": "gemini-4-live"
  }
}
```

`provider: "gemini-live"` expands to `gemini-live:<live_model>`, so the model is a plain config string and swapping it is not a code change. `DEFAULT_PROVIDER` is still `inferway:qwen/qwen4-35b-a3b-uncensored` — with `gemini-live` unset in config, nothing about the exe changes.

Key: `GEMINI_API_KEY` in the repo-root `.env`. It is read before anything else; `~/.jarvis-cat/.env` is a fallback only for a frozen build with no repo beside it.

## The chain, and why it is not the old one

    gemini-live  ->  inferway  ->  ollama (sandbox)

The old chain was primary + `gemini:gemini-3.1-flash-lite`. Promote a Gemini path and Gemini holds both slots: one 429 takes the primary *and* the way out. `provider_specs()` now returns a different-vendor fallback plus the local box whenever the primary is `gemini-live:`, and the old pair for every other primary.

## What fails closed

- **429 / `RESOURCE_EXHAUSTED` / any `QUOTA` status** — latched immediately, `ProviderError` raised, turn handed to inferway. While latched the provider does not dial at all, so a hundred steps cost a hundred no-ops instead of a hundred dead round trips.
- **Session-drop storm** — 3 drops inside 60 s is a dead path, not a slow one; the turn goes to fallback rather than reconnecting forever. Reconnects are separately capped at 3 by `max_reconnects`.
- Either latch clears at the daily reset, or on `ProviderError` today's allowance is gone and `quota_state` rolls the day itself.

## Frames: dropped, never queued

`send_frame(..., wait=False)` increments `frames_dropped_rate_limit` instead of sleeping. The pump feeds it through a one-slot queue that overwrites, so a slow socket costs a dropped frame rather than a growing backlog.

Measured, not asserted: 90 frames pushed at 30 fps through the clamp give 3 sent and 87 dropped with queue depth 0, in `bench.py`. A clamp that queues looks fine for the first five seconds and floods on a long job.

After a reconnect the newest frame is pushed once (the reseed hook) — never the backlog. A fresh socket has no screen history, and replaying stale frames means planning against pixels that already moved.

## Free-tier realities

- **It trains on what you send it.** For this tool that means desktop frames and anything on screen. Assume so on a free key.
- **Daily reset at midnight Pacific.** The ledger's boundary is 08:00 UTC, so it drifts an hour under daylight saving; every warning says it is an estimate. Only a real 429 is exact.
- **Concurrent sessions may be very low** — one is plausible on a free key. Two parallel hands jobs would contend.
- **Sessions expire** (about ten minutes on audio, less with video). Reconnection is the design, not an afterthought.

## Caveat that matters more than the limits

Live models are speech-tuned and weak at strict JSON. The numbered-target pipeline (UIA + OCR → `pick 7 of 48`) must carry the structure; a long instruction block expecting clean JSON will wander. Keep the model's answer to one integer and a short command line.

## Commands

- `/quota` — last reported count, state and reset time (estimate)
- `/retry gemini` — clears the latch before the reset if you topped up
