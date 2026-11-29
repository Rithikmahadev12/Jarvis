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
