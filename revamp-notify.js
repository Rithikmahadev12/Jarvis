"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — WEBSITE REVAMP: tell the owner on WhatsApp
//
// Works in two places:
//   • Render server — uses the owner account's WhatsApp key from
//     whatsapp-manager (same one the Earn reports use).
//   • GitHub Action — uses WHATSAPP_OWNER_API_KEY (+ WHATSAPP_USER_ID
//     if your WhatsApp setup needs an explicit recipient).
// Never throws: a failed ping must not break a build or a send.
// ═══════════════════════════════════════════════════════════════

function ownerKey() {
  const fromEnv = String(process.env.WHATSAPP_OWNER_API_KEY || "").trim();
  if (fromEnv) return fromEnv;
  try {
    const Manager = require("./whatsapp-manager");
    const owner = Manager.getOwnerAccount && Manager.getOwnerAccount();
    return (owner && owner.whatsappApiKey) || "";
  } catch { return ""; }
}

// The Agent API requires a "to" on every send. sendText reads WHATSAPP_USER_ID
// (format user:<id>, or just the id). Without it every call is a guaranteed 400.
function ownerRecipient() {
  return String(process.env.WHATSAPP_USER_ID || "").trim();
}

async function notifyOwner(text) {
  const key = ownerKey();
  if (!key) {
    console.warn("[REVAMP-NOTIFY] No WhatsApp owner key available — message not sent:\n" + text);
    return { sent: false, reason: "no_key" };
  }
  if (!ownerRecipient()) {
    console.warn("[REVAMP-NOTIFY] WHATSAPP_USER_ID is not set — the WhatsApp API needs a recipient, so this message was not sent:\n" + text);
    return { sent: false, reason: "no_recipient" };
  }
  try {
    const Sender = require("./whatsapp-send");
    await Sender.sendText(key, text);
    return { sent: true };
  } catch (e) {
    console.warn("[REVAMP-NOTIFY] WhatsApp send failed:", e.message);
    return { sent: false, reason: e.message };
  }
}

module.exports = { notifyOwner, ownerKey, ownerRecipient };
