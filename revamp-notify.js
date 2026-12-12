"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — WEBSITE REVAMP: tell the owner on WhatsApp
//
// Works in two places:
//   • Render server — uses the owner account's WhatsApp key from
//     whatsapp-manager (same one the Earn reports use).
//   • GitHub Action — uses WHATSAPP_OWNER_API_KEY. The recipient comes from the
//     owner account's saved WhatsApp id (or WHATSAPP_USER_ID if set).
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

// The Agent API requires a "to" on every send. Order of preference:
//   1. WHATSAPP_USER_ID env (explicit override)
//   2. the owner's WhatsApp id saved by the poller on their first message
//      (data/whatsapp-accounts.json, restored from B2 before the build runs)
function ownerRecipient(key) {
  const fromEnv = String(process.env.WHATSAPP_USER_ID || "").trim();
  if (fromEnv) return fromEnv;
  try {
    const Manager = require("./whatsapp-manager");
    const acct = (key && Manager.getAccountByApiKey(key)) || Manager.getOwnerAccount();
    return String((acct && acct.whatsappUserId) || "").trim();
  } catch { return ""; }
}

async function notifyOwner(text) {
  const key = ownerKey();
  if (!key) {
    console.warn("[REVAMP-NOTIFY] No WhatsApp owner key available — message not sent:\n" + text);
    return { sent: false, reason: "no_key" };
  }
  const to = ownerRecipient(key);
  if (!to) {
    console.warn("[REVAMP-NOTIFY] No WhatsApp recipient yet. Send your Jarvis one message on WhatsApp (after deploying the updated poller) or set WHATSAPP_USER_ID. Not sent:\n" + text);
    return { sent: false, reason: "no_recipient" };
  }
  try {
    const Sender = require("./whatsapp-send");
    await Sender.sendText(key, text, to);
    return { sent: true };
  } catch (e) {
    console.warn("[REVAMP-NOTIFY] WhatsApp send failed:", e.message);
    return { sent: false, reason: e.message };
  }
}

module.exports = { notifyOwner, ownerKey, ownerRecipient };
