# Camera effects: what to do with this zip

## Once

1. Unzip over the repo (the commands are below), then install the virtual camera:
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install-vcam.ps1
   Windows asks for admin once, on the regsvr32 line. It is a ~1 MB filter and nothing else on the machine is touched.
2. Rebuild the exe: python launcher\build.py
3. Start Jarvis, then in Teams: Settings > Devices > Camera > Unity Video Capture.

## Using it

Say "hey jarvis, start camera effects". The panel opens, take a step back so the room is
empty for a second, then:

- "use effect endgame snap" (or click it) - it previews on the panel, Teams still sees you
- "go live" to keep it, "discard" to drop it
- "snap" fires it, "for the next two snaps" arms two, "stop camera effects" ends the mode.
  A bare "hey jarvis, snap" starts the mode on the Endgame snap even from cold, and the
  next snap after a finished run starts it again
- "make an effect where I melt into a puddle" - Jarvis writes it, previews it, and you keep or drop it

## If the snap does not fire

The snap detector is tuned for a sharp broadband click and it needs one pass on your mic.
Softer snaps mean lowering MIN_RMS in jarvis_cat/camfx/snap.py (0.012 default) or raising the
mic gain; hum and fans mean raising it. "jarvis, snap" always works while you tune it.

## Without admin

Skip step 1. Jarvis then renders to an on-screen preview instead, and you screen-share
the window in the call. The panel still drives everything.

## Effects as files

Each effect is effects/<name>/effect.yaml, plain JSON, layered top to bottom. Copy
effects/_skeleton to start one by hand. Nothing in an effect is Python.

## Where the phrases work

All three places, same rules:

- said aloud after "hey jarvis"
- typed in the island (Chat / Skydive / Show me tabs) — the island checks with
  `route.is_command` before the chat brain sees it, returns "On it." and hands the
  work to the Qt thread
- typed in the text bar

Nothing about camera effects goes through Skydive.
