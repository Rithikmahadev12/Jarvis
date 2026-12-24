# Leads — the whole lifecycle

One rule above all of it: **nothing dials and nothing sends until the owner says so.**
No automation in this pipeline is allowed to pick up the phone or post an email on its own.

## 1. A lead is found
`lead-finder.js` finds the business. It records name, trade, phone as found, address,
city, zip, a source URL and one industry string. Nothing here is trusted yet.

## 2. The email is found and checked
`email-find.js` harvests candidates from the site, the contact page and the footer
(`mailto:` links first), then runs three filters before an address is allowed:

1. **Shape** — must actually be an address.
2. **Junk** — rejected on sight: the `frame-…@mhtml.blink` saved-page artifact,
   `sentry-*` error keys, `info@site.com@2x.png` image filenames, builder and
   placeholder domains.
3. **Mail** — an MX lookup on the domain. A perfect-looking address on a domain that
   takes no mail is still rejected.

What survives is scored, and the best one wins by ranking: a `info@`/`contact@`/`service@`
on the business's own root domain beats a personal gmail address. `no-reply` scores lower.

**No address survives → the lead is marked `call only`.** It can still be dialled, it just
cannot be emailed, and the owner sees `none found` on the approval card so the choice is
theirs. A lead with no phone *and* no email is refused outright.

## 3. The preview is published
`preview.js` refuses to continue without a real page. It mints a unique slug, copies the
built site under `data/sites/<slug>/`, serves it from `/sites`, and counts hits so the
owner can see whether a business actually opened the link.

**No preview, no approval card** — dialling with no link is dialling with nothing.

## 4. The page has to be complete
`revamp-generic.js` names its required slots (phone, street, city, hours) and `required()`
returns whatever is missing. Publishing is refused while anything is unfilled, so an
incomplete page can never go out under a preview URL.

## 5. The approval gate
`approval-gate.js` is the only door. Two sources, one store, one set of words:

- `source: "lead"` — a new prospect with a preview.
- `source: "reply"` — a business answered and asked us to call. Their exact words, the
  number they gave, their question and a suggested answer ride in the same record and go
  into the dialled brief, so the call opens by answering it.

The owner gets one WhatsApp block: business, number, email or `none found`, what they said,
their question, the suggested answer, the preview link — and `call <id>`, `email <id>` or
`skip <id>`.

`decide()` takes the record out of `pending` the moment it writes, so a second "call"
cannot dial twice. `skip` parks the lead and it does not come back unless asked.

## 6. Sending
- **email** → `mail/send.js` → AgentMail, then Resend, then the queue. One send, no retry
  loop. A bounce sets the flag on the address, and the lead is treated as `call only`
  from then on.
- **call** → `voice/bland.js` → balance preflight, then the dial.

## 7. The enquiry form is the safety net
Every preview page carries a working form (`contact-form.js`, `/api/form/:leadId`).
A submission is **stored before any mail leaves**, then mailed to the business and CC'd to
the owner. If the business address has already bounced, the mail is skipped, the submission
is flagged, and the owner forwards it. A honeypot and a timing trap drop bots; there is no
captcha and it works with JavaScript off.

## 8. When the credit runs out
A 402 mid-batch stops the batch, parks the queue and sends **one** alert — not one per lead.
The alert offers exactly three ways out: recharge the account, paste a key from a new
account, or carry that batch on by email. Low balance is caught by the preflight before the
phone is ever picked up. A pasted key is used on the next dial with no restart and no
redeploy.

## What a lead can be
| state | meaning | can call | can email |
|---|---|---|---|
| `found` | scraped, not checked | – | – |
| `call only` | no valid email | yes | no |
| `ready` | valid email + preview | yes | yes |
| `pending` | approval card sent, waiting | yes | yes |
| `decided` | owner chose call or email | – | – |
| `parked` | owner said skip | – | – |

## Hard limits worth remembering
- Credits are an undocumented unit, not money. The floor starts high and is calibrated
  from one real batch.
- Render must stay warm or a live webhook drops the call mid-sentence.
- The reply mailbox needs IMAP credentials; Gmail needs an app password.
- Start is 100 calls/day and 10 concurrent. Warm the number 20–30 dials a day before a
  big batch, or it gets flagged as spam.
