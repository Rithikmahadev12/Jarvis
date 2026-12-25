'use strict';
/**
 * gmail-watch/scope.js — what is worth waking the owner up for.
 *
 * Three answers only:
 *   security — a Google (or other provider) security mail: sign-in, 2-step,
 *              password change, recovery change. Always told.
 *   code     — a message whose whole job is a verification code, from a
 *              sender that is an auth system. Told.
 *   routine  — everything else. Not told.
 *
 * A security mail with no code still gets told (a new sign-in has no code but
 * is exactly the thing you want to hear about). A "code" with no code in the
 * body is downgraded to routine so the owner is never texted an empty block.
 */

const SECURITY_SENDERS = [
  'no-reply@accounts.google.com',
  'no-reply@google.com',
  'google-security-noreply@google.com',
  'account-security-noreply@accountprotection.microsoft.com',
];

const SECURITY_DOMAINS = [/@accounts\.google\.com$/i, /@google\.com$/i];

const SECURITY_SUBJECT = [
  /2[- ]step verification/i,
  /two[- ]step verification/i,
  /security alert/i,
  /new sign-?in/i,
  /sign-?in attempt/i,
  /password (?:was )?(?:changed|reset|updated)/i,
  /recovery (?:email|phone|method)/i,
  /app password/i,
  /backup codes?/i,
  /suspicious (?:sign|login|activity)/i,
  /was this you/i,
  /verify (?:it'?s|it is) you/i,
];

const CODE_SUBJECT = [/\bcode\b/i, /verification/i, /verify/i, /one[- ]time/i];

const AUTH_SENDER = /^(?:no-?reply|security|account|accounts|verify|noreply|auth)/i;

const clean = (v) => String(v || '').replace(/\s+/g, ' ').trim();

/**
 * classify({ fromEmail, from, subject })
 * → { kind: 'security'|'code'|'routine', why }
 */
function classify(msg = {}) {
  const email = clean(msg.fromEmail || msg.from).toLowerCase();
  const bare = (email.match(/[^\s<>,;]+@[^\s<>,;]+/) || [email])[0] || '';
  const subject = clean(msg.subject);

  if (SECURITY_SENDERS.includes(bare)) return { kind: 'security', why: 'known security sender' };
  if (SECURITY_DOMAINS.some((re) => re.test(bare))) {
    if (SECURITY_SUBJECT.some((re) => re.test(subject))) return { kind: 'security', why: 'google account mail on a security subject' };
    if (CODE_SUBJECT.some((re) => re.test(subject))) return { kind: 'code', why: 'google account mail carrying a code' };
    return { kind: 'routine', why: 'google account mail, nothing security-shaped' };
  }

  if (SECURITY_SUBJECT.some((re) => re.test(subject))) return { kind: 'security', why: 'security subject line' };

  const local = bare.split('@')[0] || '';
  if (CODE_SUBJECT.some((re) => re.test(subject)) && AUTH_SENDER.test(local)) {
    return { kind: 'code', why: 'auth sender on a code subject' };
  }

  return { kind: 'routine', why: 'not security mail' };
}

module.exports = { classify, SECURITY_SENDERS, SECURITY_SUBJECT };
