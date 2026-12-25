'use strict';
/**
 * gmail-watch/extract.js — pull the code out of the body, and nothing else.
 *
 * Deliberately narrow. A code is:
 *   - prefixed        G-123456, G 123456, ABC-123456
 *   - a bare 6-8 digit run
 *   - six digits split by a single space or dash
 * and it has to sit near the top of the message, because the bottom of a
 * Google mail is full of reference numbers that are also digits.
 *
 * Order ids, tracking numbers and years are the false positives to avoid, so
 * the bare-6 rule only runs on the first 600 characters and refuses runs that
 * are longer than 8 digits.
 */

const ENTITIES = { '&amp;': '&', '&nbsp;': ' ', '&#39;': "'", '&quot;': '"', '&lt;': '<', '&gt;': '>' };

function cleanText(s) {
  return String(s || '')
    .replace(/<style[\s\S]*?<\/style>/gi, ' ')
    .replace(/<script[\s\S]*?<\/script>/gi, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&[a-z#0-9]+;/gi, (m) => ENTITIES[m.toLowerCase()] || ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

const PREFERRED = [
  /\b([A-Z]-\d{6})\b/,          // G-123456
  /\b([A-Z]{2,4}-\d{5,8})\b/,   // ABC-123456
  /\b([A-Z]-\s?\d{6})\b/,       // G 123456
  /\b(\d{3}[ -]\d{3})\b/,       // 123 456 / 123-456
  /(?<!\d)(\d{6})(?!\d)/,        // bare 6
  /(?<!\d)(\d{7,8})(?!\d)/,     // bare 7-8
];

/**
 * extractCode(...texts) → { code, kind: 'prefixed'|'bare' } | null
 * Pass the subject and the body; the subject wins when both have one.
 */
function extractCode(...texts) {
  const parts = texts.map(cleanText).filter(Boolean);
  for (const text of parts) {
    const head = text.slice(0, 600);
    for (const re of PREFERRED) {
      const m = head.match(re);
      if (m) {
        const code = m[1].replace(/\s+/g, '').toUpperCase();
        return { code, kind: /[A-Z]/.test(code) ? 'prefixed' : 'bare' };
      }
    }
  }
  return null;
}

module.exports = { extractCode, cleanText };
