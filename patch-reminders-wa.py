#!/usr/bin/env python3
"""patch-reminders-wa.py
Send reminders from the MAIN reminder store (reminders.js) out over WhatsApp.

  python patch-reminders-wa.py --check
  python patch-reminders-wa.py --write

New file : reminder-wa-bridge.js
Patches  : reminders.js  (setDueHook + call it from getDue)
           server.js     (start the bridge after EarnBrain.startScheduler())
"""
import argparse, io, os, sys

BRIDGE = r''' "use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — WhatsApp reminder bridge
//
// Reminders created in the main store (reminders.js) used to alert
// only inside the web UI: getDue() was called by the browser poll
// and nothing ever texted them. This bridge makes every due item
// go out over WhatsApp too, with no setup needed — it uses the
// owner's WhatsApp Agent key and the number Jarvis learned from
// the first message (or WHATSAPP_USER_ID, if you set one).
// ═══════════════════════════════════════════════════════════════

const Reminders = require("./reminders");
const Manager   = require("./whatsapp-manager");
const Sender    = require("./whatsapp-send");

let _timer  = null;
let _busy   = false;
let _hooked = false;

function _target() {
  let owner = null, accounts = [];
  try { owner = Manager.getOwnerAccount(); } catch (_) {}
  try { accounts = Manager.getAllAccounts() || []; } catch (_) {}
  if (!owner) owner = accounts.find(a => a.whatsappUserId) || accounts[0] || null;
  let apiKey = (owner && owner.whatsappApiKey) || "";
  if (!apiKey) { try { apiKey = Manager.envOwnerKey() || ""; } catch (_) {} }
  const to = (owner && owner.whatsappUserId) || process.env.WHATSAPP_USER_ID || null;
  return { apiKey, to };
}

async function deliver(items) {
  if (!items || !items.length) return;
  const { apiKey, to } = _target();
  if (!apiKey) {
    console.warn("[WA-REMIND] reminder due, but there is no WhatsApp Agent key — leaving it to the web app");
    return;
  }
  for (const it of items) {
    try {
      await Sender.sendText(apiKey, it.text, to);
      console.log(`[WA-REMIND] sent over WhatsApp: "${it.label}"`);
    } catch (e) {
      console.warn(`[WA-REMIND] could not send "${it.label}": ${e.message}`);
    }
  }
}

async function tick() {
  if (_busy) return;
  _busy = true;
  try {
    const out = await Reminders.getDue();
    if (out && out.length && !_hooked) await deliver(out);
  } catch (e) {
    console.warn("[WA-REMIND] tick error:", e.message);
  } finally {
    _busy = false;
  }
}

function start() {
  if (_timer) return;
  try {
    if (typeof Reminders.setDueHook === "function") {
      Reminders.setDueHook(deliver);
      _hooked = true;
    }
  } catch (_) {}
  _timer = setInterval(tick, 15_000);
  if (_timer.unref) _timer.unref();
  setTimeout(tick, 5000);
  console.log("[WA-REMIND] reminder → WhatsApp delivery active (no setup needed)");
}

module.exports = { start, deliver, tick };
'''


def read(p):
    with io.open(p, "r", encoding="utf-8") as f:
        return f.read()


def write(p, s):
    with io.open(p, "w", encoding="utf-8", newline="") as f:
        f.write(s)


def patch_reminders(src):
    if "setDueHook" in src:
        return "ALREADY", src
    if "function getDue() {" not in src:
        return "MISSING", src
    src = src.replace(
        "function getDue() {",
        "let _dueHook = null;\nfunction setDueHook(fn) { _dueHook = fn; }\n\nfunction getDue() {",
        1,
    )
    start = src.find("  return due.map(it => ({")
    if start == -1:
        return "MISSING", src
    end = src.find("  }));", start)
    if end == -1:
        return "MISSING", src
    block = src[start:end + len("  }));")]
    newblock = block.replace("  return due.map(it => ({", "  const out = due.map(it => ({", 1)
    newblock += ("\n  if (out.length && _dueHook) { try { Promise.resolve(_dueHook(out)).catch(() => {}); } catch (_) {} }\n"
                 "  return out;")
    src = src[:start] + newblock + src[end + len("  }));"):]
    if "\n  getDue,\n" not in src:
        return "MISSING", src
    src = src.replace("\n  getDue,\n", "\n  getDue,\n  setDueHook,\n", 1)
    return "MATCH", src


def patch_server(src):
    if 'require("./reminder-wa-bridge")' in src:
        return "ALREADY", src
    anchor = "  EarnBrain.startScheduler();"
    if anchor not in src:
        return "MISSING", src
    add = ('\n  try { require("./reminder-wa-bridge").start(); } '
           'catch (e) { console.warn("[WA-REMIND] bridge not started:", e.message); }')
    src = src.replace(anchor, anchor + add, 1)
    return "MATCH", src


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    if not a.check and not a.write:
        a.check = True

    rfile = os.path.join(root, "reminders.js")
    sfile = os.path.join(root, "server.js")
    bfile = os.path.join(root, "reminder-wa-bridge.js")

    for f in (rfile, sfile):
        if not os.path.exists(f):
            print("missing file:", f)
            sys.exit(2)

    rsrc = read(rfile)
    ssrc = read(sfile)

    rstate, rnew = patch_reminders(rsrc)
    sstate, snew = patch_server(ssrc)
    bstate = "ALREADY" if os.path.exists(bfile) else "NEW"

    print("reminders.js  %d bytes" % len(rsrc))
    print("  %-8s setDueHook + getDue fires the WhatsApp bridge" % rstate)
    print("server.js     %d bytes" % len(ssrc))
    print("  %-8s start the bridge after EarnBrain.startScheduler()" % sstate)
    print("reminder-wa-bridge.js")
    print("  %-8s new file" % bstate)

    if rstate == "MISSING" or sstate == "MISSING":
        print("\nanchor missing — nothing written")
        sys.exit(1)

    if not a.write:
        print("\nnothing written - rerun with --write to apply")
        return

    if rstate == "MATCH":
        write(rfile, rnew)
    if sstate == "MATCH":
        write(sfile, snew)
    if bstate == "NEW":
        write(bfile, BRIDGE)
    print("\nwritten")


if __name__ == "__main__":
    main()
