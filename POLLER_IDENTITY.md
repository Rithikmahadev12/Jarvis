# poller_identity -- which other Jarvis is polling your WhatsApp

The 409 the poller gets names nobody (code, type, fbtrace_id). So each poller
registers itself in the bucket every 30 s, and whoever gets the 409 reads that
register and says who is still alive and from where. Same file for Python and
Node -- use the one your poller is written in.

Storage: S3-compatible. Works with Tigris (`AWS_ENDPOINT_URL_S3`, `AWS_REGION=auto`,
`BUCKET_NAME`, `AWS_ACCESS_KEY_ID=tid_...`, `AWS_SECRET_ACCESS_KEY=tsec_...`) and
with Backblaze B2 (`B2B_*`, `B2_*` or the AWS names). It reads the names your
.env already has; nothing new to configure if the memory sync is working.

## 1. Check what it found

    cd C:\Users\Rithik\Jarvis
    python poller_identity.py --show
    node poller_identity.js --show

Five lines: endpoint, bucket, region, access (masked), secret (masked).
If something says `(missing)`, list the names you do have and set those:

    Get-Content .env | % { ($_ -split '=')[0] }

## 2. Wire it into the poller (3 lines)

Python poller:

    from poller_identity import boot_line, beat, report_conflict
    log.info(boot_line())                    # once, at start
    beat()                                   # top of each poll iteration
    for line in report_conflict(str(exc)):   # where the 409 is caught
        log.warning(line)

Node poller:

    const { bootLine, beat, reportConflict } = require('./poller_identity');
    log.info(await bootLine());                    // once, at start
    await beat();                                  // top of each poll iteration
    for (const line of await reportConflict(err))  // where the 409 is caught
      log.warn(line);

Find the spot:

    Select-String -Path *.py,*.js -Pattern 'WA-POLLER|409' | Select Path,LineNumber,Line

## 3. What the log then says

| Line | Meaning | Move |
|---|---|---|
| `ident ... role=local-pc machine=RITHIK-PC ip=82.x.x.x` | a poller on your home connection | quit the exe/tray poller |
| `peer ... role=render service=jarvis-os` | jarvis-os still has WA_* set | strip WA_* from the proxy service |
| `peer ... role=render service=jarvis-6tig` while you are render | two replicas of the assistant | scale to one instance |
| `no living peer in the register` | poller without the bucket env vars | check your PC, then old deploys |
| `verdict: ...` | the conclusion, already worked out | follow it |

Both sides need the bucket env vars, or each one is invisible to the other.

## Housekeeping

    python poller_identity.py --peers     # list everyone alive now
    python poller_identity.py --prune     # drop rows older than a day
