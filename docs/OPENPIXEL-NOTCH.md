# The notch is OpenPixel's island

Jarvis's notch used to be a hand-drawn Tk window. It is now OpenPixel's island:
the real thing, glass and springs and cards, because OpenPixel is a whole app
whose entire job is that island. Jarvis drives it over its loopback API, and the
Tk island stays in the tree as the fallback.

## What is where

| Path | What it does |
| --- | --- |
| `third_party/openpixel/` | The whole OpenPixel source tree (v0.5.152), unmodified. Its own `LICENSE` applies to it. |
| `third_party/openpixel/PROVENANCE.md` | Where it came from, which version, how to update it. |
| `jarvis_cat/openpixel.py` | The bridge: finds or builds the exe and talks to `127.0.0.1:47823`. |
| `jarvis_cat/notch_host.py` | Picks a backend and keeps the controller's `wake`/`open`/`dismiss`/`enabled` interface identical. |
| `jarvis_cat/notch.py`, `notch_cards.py` | The Tk island, unchanged. Used whenever OpenPixel cannot run. |
| `tools/openpixel/build.ps1` | Publishes `OpenPixel.exe` from the vendored source. |

## Using it

Nothing to switch on. `wake()` starts OpenPixel if it is installed but closed,
and pushes the state. Settings live in `~/.jarvis-cat.json`: do not edit
`.jarvis-cat.json` wholesale.

```json
{
  "notch": {
    "backend": "openpixel",
    "peek_note": "",
    "openpixel": { "path": "", "port": 47823 }
  }
}
```

- `backend`: `openpixel` (default) or `tk`. `JARVIS_NOTCH_BACKEND` overrides it.
- `peek_note`: what the peek says for a bare `wake()`. Empty means `Ready`.
- `openpixel.path`: a specific `OpenPixel.exe`. Empty means search.
- `openpixel.port`: its loopback port. Only change it if you changed it in OpenPixel.

## The API the bridge uses

From `csharp/Services/LocalNetworkServers.cs`. All GET, all query parameters:

| Call | Effect |
| --- | --- |
| `/notify?app=&title=&text=` | A notification card. It also makes the island peek, which is what `wake()` and `card()` use. |
| `/tile?id=&title=&value=&sub=` | A live tile: a counter, a stat, a status line. `counter()` uses it. |
| `/agent?name=&status=&step=&progress=&almost_done=&needs_input=` | A row on the agent tab for a long job. `progress()` uses it; `progress` of 80-99 marks it almost done. |
| `/convert?path=` | Hands a file to its converter. Not used by Jarvis yet. |
| `/status` | `{"app":"OpenPixel","version":"..","loopback":true}`. How reachability is tested: `loopback` must be `true`. |

**There is no hide.** Nothing on the loopback retracts the island, so `dismiss()`
is Jarvis-local: the tray stops calling it up and OpenPixel's own auto-hide
clears the pixels. If you need a real retract, add an endpoint upstream rather
than polling a window handle.

## Where the exe comes from

1. `notch.openpixel.path`, `OPENPIXEL_EXE`, the folder beside the exe, `openpixel-out/`.
2. `%LOCALAPPDATA%\JarvisApp\openpixel\OpenPixel.exe`.
3. `%LOCALAPPDATA%\Programs\OpenPixel\OpenPixel.exe`, then `PATH`.

If none exists and the vendored source is present, `ensure_built()` runs
`tools/openpixel/build.ps1` once into `%LOCALAPPDATA%\JarvisApp\openpixel` and
stamps the version there, so this costs one compile ever. The published
`Jarvis-windows.zip` already carries the exe, so a normal user never compiles.

Building by hand:

```powershell
pwsh -File tools/openpixel/build.ps1 -OutputDir openpixel-out
```

Needs the .NET 10 SDK. `-FrameworkDependent` gives a much smaller output but the
machine must then have the .NET 10 desktop runtime.

## When it falls back

`_resolve()` degrades to the Tk island, for the rest of the session, when:

- the backend is set to `tk`;
- OpenPixel is not installed and does not build;
- `wake()` or `open()` cannot reach the port.

It says which one and why on stdout (`notch   : ...`), so a silent failure is not
possible. `dismiss()` and `visible()` still work on the Tk backend; the
controller and tray call sites need no changes.

## Updating OpenPixel

Replace `third_party/openpixel/` with the new tree, update
`PROVENANCE.md`, and rebuild. The bridge calls five endpoints; if a release
renames one, the Tk fallback catches it until the bridge is fixed. Keep the
vendored `LICENSE` and `version.txt`.

## Not verified here

No `dotnet` and no Windows in the sandbox that assembled this patch: the C#
compile and how the island actually looks were not run there. CI compiles it;
the first launch on Windows is the real test.
