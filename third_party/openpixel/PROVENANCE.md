# Vendored: OpenPixel

This folder is the OpenPixel source tree, kept whole so Jarvis's notch is
OpenPixel's island and can be rebuilt from what is in the repo.

| | |
| --- | --- |
| Upstream | https://github.com/JustNightt/OpenPixel |
| Version | 0.5.152 (`version.txt`) |
| Taken | 2026-12-25, from the `main` branch zip export |
| Commit | not recorded — the export carried no `.git`; `version.txt` is the pin |
| Licence | Source-Available Personal Use & Mandatory Attribution, v1.0 (2026), see `LICENSE` |

## Rules that come with it

- `LICENSE` stays exactly where it is. It is not Jarvis's licence and does not
  change Jarvis's.
- Attribution is mandatory under that licence. The credit lives in the README
  ("Built with") and in `docs/OPENPIXEL-NOTCH.md`; keep both when editing.
- Personal use, no resale of OpenPixel itself. Jarvis calling it over loopback
  is ordinary use of a separate app.

## Unmodified

Nothing in this tree was edited to fit Jarvis. The integration lives entirely
outside it (`jarvis_cat/openpixel.py`, `jarvis_cat/notch_host.py`,
`tools/openpixel/build.ps1`), so updating is a straight replacement.

## Not here

`.git`, `bin/`, `obj/`, `build/`, `releases/` and `publish/` are excluded:
they are build output. `*.exe` is also absent — `tools/openpixel/build.ps1`
publishes it, and `.gitignore` keeps the result out of git.

## Updating

1. Replace this folder with the new tree, keeping `LICENSE` and `version.txt`.
2. Update the version above.
3. Rebuild with `pwsh -File tools/openpixel/build.ps1`.
4. Check the five endpoints in `docs/OPENPIXEL-NOTCH.md` still exist in
   `csharp/Services/LocalNetworkServers.cs`. If they moved, fix
   `jarvis_cat/openpixel.py` — the Tk fallback covers the gap until you do.
