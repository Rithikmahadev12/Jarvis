# Apply it to the WhatsApp poller

Three files, all copied into `C:\Users\Rithik\Jarvis` next to the poller:

- `patch-wa-poller.js`  -- edits your existing `whatsapp-poll*.js` in place
- `poller_identity.js`  -- the register (Node side, the one that matters here)
- `poller_identity.py`  -- same thing for the python side, if a python poller runs

## Run it

    cd C:\Users\Rithik\Jarvis
    node patch-wa-poller.js --dry     # shows the 4 lines it would add
    node patch-wa-poller.js           # applies them + node --check
    node poller_identity.js --show    # bucket / endpoint / key picked from .env

Undo:  node patch-wa-poller.js --revert

## What it adds (all inside whatsapp-poll*.js)

    1. const POLLER_ID = require('./poller_identity');
    2. POLLER_ID.bootLine() logged next to the existing "This process:" line
    3. POLLER_ID.beat(true) at boot + a 30 s interval heartbeat
    4. POLLER_ID.reportConflict(...) after the probe-conflict 409 log
    5. POLLER_ID.reportConflict(...) after the mid-run "409 detail" log

## On the next 409 the log will read

    [WA-POLLER] peer session=... role=local-pc machine=RITHIK-PC ip=82.x pid=... last=12s ago
    [WA-POLLER] verdict: the duplicate is YOUR PC -- quit the tray / exe poller.

or `role=render service=jarvis-os`, or `no living peer in the register`.

## Requires

The bucket env vars present on BOTH sides (Render service env + your .env),
otherwise a poller is invisible: `node poller_identity.js --show` shows which
it picked, `(missing)` means none.
