# JarvisPixel

The island is OpenPixel v0.5.152, vendored at `third_party/openpixel/`, renamed to
JarvisPixel on everything a person sees: the assembly and product name (`JarvisPixel.exe`),
the window title, the tray tip, About and the notifications. C# namespaces stay
`OpenPixel.*` so the tree still diffs against upstream.

## Behaviour

* `jarvis_cat/openpixel.py` builds the exe once from the vendored source into
  `%LOCALAPPDATA%\JarvisApp\openpixel` and caches it by version.
* `jarvis_cat/notch_host.py` prefers the island and falls back to the Tk notch when the exe
  or the loopback port is missing. `JARVIS_NOTCH_BACKEND=tk` forces the fallback.
* OpenPixel's own hover-out collapses the island to its pill; there is no click-outside
  clear on that backend.

## The two added tabs

**Reminders** — reads `/api/reminders` from your Jarvis server for the account you link,
shows the next few by local time, and puts the soonest one on the island's live tile. The
account field is the same identity the nudges already use.

**Workflows** — lists `/api/github/workflows` and dispatches with
`POST /api/github/dispatch`. Both are served by `routes/notch.js`, which spends the existing
`GITHUB_TOKEN` and refuses anything but the owner of `GITHUB_REPO` (a real `GET /user`
compared against the repo owner, cached five minutes). The island holds no key.

## Removed

The phone QR card (`PhoneTransferQrWindow`) is gone: the Phone Deck tab, its panel, and the
"Send to phone" action. The shelf pill now copies the deck link to the clipboard instead.
