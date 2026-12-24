 "use strict";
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
  // Respect the mute list: reminders are one notice id among many.
  try { if (require("./mutes").isMuted("reminders")) return; } catch (_) {}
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
