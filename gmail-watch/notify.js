'use strict';
/**
 * gmail-watch/notify.js — the message the owner gets.
 *
 * One block, in his shape: what arrived, the code, then the two things that
 * can actually be done about it. The reply words carry the record id so two
 * alerts in the same hour cannot be confused for each other.
 */

function when(ts) {
  const d = ts ? new Date(ts) : new Date();
  if (Number.isNaN(d.getTime())) return 'just now';
  return d.toLocaleString('en-GB', { hour: '2-digit', minute: '2-digit', day: '2-digit', month: 'short' });
}

/** The WhatsApp text for a security record. */
function block(rec) {
  const lines = [];
  lines.push(`🔐 Security mail just landed on your Gmail, sir.`);
  lines.push('');
  lines.push(`When: ${when(rec.at)}`);
  if (rec.subject) lines.push(`Subject: ${rec.subject}`);
  if (rec.sender) lines.push(`From: ${rec.sender}`);
  if (rec.code) {
    lines.push('');
    lines.push(`Code: ${rec.code}`);
  }
  lines.push('');
  lines.push(rec.code
    ? `If you asked for it, ignore this. If this wasn't you, tell me.`
    : `If this was you, ignore it. If it wasn't, say so — this one came with no code.`);
  lines.push('');
  lines.push(`"lock ${rec.id}" signs every device out.`);
  lines.push(`"change ${rec.id}" sets a new password — I'll ask you for it.`);
  lines.push(`"ignore ${rec.id}" does nothing.`);
  return lines.join('\n');
}

/** Shown on the exe or the notch, so it is shorter. */
function short(rec) {
  const bits = ['Security mail on Gmail'];
  if (rec.subject) bits.push(rec.subject);
  if (rec.code) bits.push(`code ${rec.code}`);
  return bits.join(' · ');
}

module.exports = { block, short };
