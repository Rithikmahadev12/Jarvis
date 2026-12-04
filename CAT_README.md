# Jarvis Cat

A native desktop companion for Jarvis (Python + Qt, no Electron, no browser).

## Install (once, from the Jarvis folder)

    pip install -e .

That gives you the terminal command `jarvis-cat`. Without installing: `npm run cat`,
`./bin/jarvis-cat`, or `bin\jarvis-cat.cmd` on Windows.

## Use

    jarvis-cat

It starts the Jarvis server if one isn't already running, then listens for a double clap.

| Do this | Get this |
|---|---|
| Clap twice | The cat appears with a command bar |
| Tap the cat | It teleports somewhere else on your screens |
| Hold the cat (~1.4 s, ring fills) | Cat powers down, the Jarvis server it started stops, the terminal command exits |
| Right-click the cat | Menu: talk, teleport, hide, shut down |
| Clap twice while it's out | Toggles the command bar |
| Ctrl+C in the terminal | Same clean shutdown as holding the cat |

Hand-off buttons: "Finish this for me", "Draft a reply", "What's next?", or type anything.
Hold "Hold to talk" to dictate (uses Jarvis /api/transcribe). When Jarvis wants approval
(shell commands, calls, etc.) the cat shows Allow / Deny / Always cards. Calendar nudges
arrive as "Jarvis noticed" cards with a Hand it off button.

## Build UI by asking (overlay widgets)

Ask the cat for a widget and it appears on top of whatever you're doing, including a full-screen game.
Nothing is pre-built: the request is turned into a small spec and drawn on the spot.

| Say or type | You get |
|---|---|
| "show me a counter for every chest I open" | a "Chests opened" counter |
| "count my kills" / "bring up a kills counter up to 10" | counter, optional goal bar |
| "start a 5 minute timer" / "make a storm timer for 2 minutes 30" | countdown timer |
| "start a stopwatch" | stopwatch |
| "make a checklist for land, loot up, rotate" | tickable checklist |
| "pin a note saying rotate before storm 3" | sticky note |
| "make me a scoreboard with my squad kills" | the server designs it (needs the updated server) |

Every widget: drag to move, pull any edge or corner to resize (the text scales), click the **X** to remove it.
Clicking one never steals focus from the game.

Counting without leaving the game: each counter gets a global hotkey, **Ctrl+Alt+F1** for the first, **F2**
for the next, and so on (add **Shift** to take one off). Say a key to pick your own: "... on F8".
You can also tap the number, scroll over it, or say "plus one" / "minus one" / "reset the chest counter" /
"close the chest counter" / "close all widgets". Counters and timers come back next launch
(`"widgets": {"restore": false}` in `~/.jarvis-cat.json` turns that off).

## Teach it what to watch for (no per-game code)

Nothing in this project knows what a chest is. You teach Jarvis by showing it:

1. "Show me a counter for every chest I open." A counter appears.
2. When the thing is on screen, say **"learn it"** (or press **Ctrl+Alt+L**). The last few seconds of your game
   freeze on a full-screen picker. Step back with the arrow keys to the moment it was up, drag a tight box around it.
   If capture was not running yet, Jarvis starts it, says so, and you say "learn it" again once it is on screen.
3. From then on every captured frame is checked locally. Each time it appears the counter goes up by one.

"Learn it as a chest", "learn it, it moves" (search the whole screen instead of near where you showed it),
"what are you watching for", "forget the chest cue", "stop auto counting". Closing the counter with its X also
stops its cue. Cues are saved in `~/.jarvis-cat/cues.json` and come back next launch.

Tips: pick a part with text or an icon (a plain colour block is rejected as too plain); keep the box tight; if the
game is windowed, keep it the same size. The hotkeys (Ctrl+Alt+F1..) still work as a backup.

## Screen capture (what the coach and cues see)

The cat follows your GeForce NOW window (`"capture": {"window_hints": ["GeForce NOW"]}`, else the window you are
in) and grabs it at the best rate your PC can sustain: it aims for 60 fps, measures what each frame really costs
(grab plus all analysis plus CPU use), and settles where it has 20% headroom. It idles to 12 fps only while the
picture is completely still. Backends: **dxcam** (GPU, fastest, primary monitor; `pip install dxcam`) then **mss**.
Your counters and the COACH window are hidden from capture so they never confuse it. Use borderless fullscreen;
exclusive fullscreen can capture black. Everything stays on your computer until the coach decides to ask the server.

## Game coach

"Hey Jarvis, be my Fortnite coach for this game." A COACH window appears (red dot = live, X = stop).
The coach watches locally and only sends your server a frame when something is worth asking about:
you ask ("coach, where should I land?" or the Ask button), the scene changed sharply and then settled (death
screen, new area, match start), a cue you taught it asks for coaching, or a check-in while the action is live
(`"coach": {"heartbeat_seconds": 20}`, 8 to 300, skipped while the screen is still). A minimum gap
(`min_gap_seconds`, 6) and a cap (`max_per_minute`, 6; your own questions get double) protect your vision quota.
It replies PASS when there is nothing worth saying. Say "stop coaching" or close the window to end it.
`"coach": {"speak": false}` keeps callouts on the window only. Needs the updated server (`cat-widgets.js`).

## Flags

    jarvis-cat --now             show the cat immediately
    jarvis-cat --test-mic        live meter, to tune claps
    jarvis-cat --sensitivity 2   easier clap trigger (default 1.0)
    jarvis-cat --no-server       attach to a server you started yourself
    jarvis-cat --url http://localhost:3000

Settings file (optional): `~/.jarvis-cat.json`. Server log: `~/.jarvis-cat/server.log`.

## Notes

- The mic is only analysed for loudness. Audio is never saved or sent, except the clip you
  record on purpose with "Hold to talk".
- macOS: allow your terminal under Privacy > Microphone (and Accessibility for window titles).
- Linux/Wayland: the app forces XWayland so the cat can move around.
- The cat launches the server with SANDBOX_PREWARM=0 so it doesn't boot a cloud desktop each time.
- Tests: `python tests_cat/...` (clap detector, server client, controller logic).
