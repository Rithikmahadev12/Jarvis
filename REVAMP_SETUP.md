# Website Revamp — setup guide

Jarvis finds local businesses with dated websites, builds each a free preview site, **WhatsApps you the link**,
and only after you reply `yes <code>` fills in that business's own contact form with a short message.
If they want it: **$25 one-time, we keep it hosted** or **$20 one-time, moved to their own Vercel account**,
paid in USDC via Solana Pay.

```
cat / web / WhatsApp: "run website outreach"
        │  (GitHub workflow_dispatch)
        ▼
 revamp-build (GitHub Action)  ── Firecrawl search+scrape → weak sites with a contact form
        │                         → build site (no AI) → deploy to Vercel → check it opens publicly
        ▼
 WhatsApp to you:  "Preview ready: Joe's Electric  https://…  Reply "yes 4bed" or "no 4bed""
        │  you reply "yes 4bed"
        ▼
 revamp-send (GitHub Action, headless Chromium) ── fills their contact form, clicks Submit ONCE
        ▼
 WhatsApp to you: "Sent to Joe's Electric"   (or the details to send yourself if it couldn't)
        │  they reply / call and say yes
        ▼
 "send Joe's Electric a payment link"  →  Solana Pay link   →  "deliver Joe's Electric's site"
```

## 1. Install (5 minutes)

1. Copy everything in this zip over your Jarvis repo (same folder layout). **Seven existing files are modified**
   (`persistence.js, outreach-agent.js, hermes-engine.js, server.js, whatsapp-poller.js, whatsapp-tools.js,
   inbound-agent.js`). They're based on the Jarvis-main zip you sent. If you've changed any of them since,
   apply `CHANGES.diff` instead of overwriting: `patch -p1 < CHANGES.diff`.
2. **Commit and push to your default branch (`main`).** GitHub only lets you start a workflow from the default branch.
3. Redeploy Render so the new tools and the WhatsApp/inbound edits go live.
4. No new npm packages. (Playwright is installed inside the send workflow only, never on Render.)

## 2. Keys — where to get each

| Key | Where it goes | How to get it |
|---|---|---|
| **`VERCEL_TOKEN`** (required) | GitHub secret + Render | vercel.com → click your avatar → **Account Settings → Tokens → Create Token**. Name it "jarvis", pick the account/team the sites should live in, copy it (shown once). If your projects live in a **team**, also set `VERCEL_TEAM_ID` (Team Settings → General → *Team ID*, starts with `team_`). |
| **`VERCEL_TOKEN2` … `VERCEL_TOKEN5`** (later) | GitHub secret + Render | Same steps on another Vercel account. Jarvis fills account 1 up to `REVAMP_VERCEL_MAX_PROJECTS`, then uses the next, and **WhatsApps you when one is nearly full**, naming the exact variable to add. For tokens beyond 5, add two lines per token to both workflow files (copy the `VERCEL_TOKEN5` / `VERCEL_TEAM_ID5` lines). |
| **GitHub token** (required) | Render | Your `.env` already has `GITHUB_TOKEN` and `GITHUB_BOUNTY_TOKEN`; Jarvis tries them in that order. They must be allowed to start workflows. If a run fails with "needs Actions: read and write", make a new one: GitHub → Settings → Developer settings → Personal access tokens → **Fine-grained tokens → Generate**; Repository access: *Only select repositories* → your Jarvis repo; Permissions → Repository → **Actions: Read and write**. Save it as `GITHUB_DISPATCH_TOKEN` on Render. |
| **`FIRECRAWL_API_KEY`** (required) | GitHub secret | firecrawl.dev → sign up → dashboard → **API Keys** → copy the `fc-…` key. Check their current free allowance; each prospect costs a few credits (one search + ~2 page scrapes). |
| **`GROQ_API_KEY`** (+ `GROQ_API_KEY2`, `GROQ_API_KEY3`) | GitHub secret | Same values as on Render. Writes the copy for non-electrician sites. Without it those sites get plain fallback wording. |
| `PEXELS_API_KEY` (optional) | GitHub secret | pexels.com/api, free. Adds stock photos for the trade when the business's own site has no usable photos. |
| `B2_ENDPOINT, B2_BUCKET, B2_KEY_ID, B2_APP_KEY` | GitHub secret | Already in your `.env`. Copy the values into GitHub secrets (same names). The Action and Render share job state through your B2 bucket. |
| `AGENTMAIL_API_KEY` (+ `AGENTMAIL_DOMAIN` if you use one) | GitHub secret | Already in `.env`. Jarvis reuses the `business-outreach` inbox as the sender email, so there's no `SENDER_EMAIL` to set. |
| `WHATSAPP_OWNER_API_KEY` (+ `WHATSAPP_USER_ID` if your WhatsApp setup needs it) | GitHub secret | Already in `.env`. Lets the Action message you. |

**Where to add GitHub secrets:** your repo → Settings → Secrets and variables → Actions → *New repository secret*.
Unset secrets are fine — empty means "use the default".

## 3. Settings (all optional)

| Setting | Default | What it does |
|---|---|---|
| `SENDER_NAME` | `Jarvis` | Name in the message sign-off and form name field. |
| `REVAMP_DEFAULT_CITY` | none | Used when you say "run website outreach" without a city. Otherwise Jarvis asks. |
| `REVAMP_DEFAULT_INDUSTRY` | `electrician` | Any trade works now: electricians get the electrician template, every other trade gets the generic template with AI-written copy. |
| `REVAMP_TEMPLATE` | `auto` | `auto` picks the template from the industry. Only set this to force one. |
| `REVAMP_BATCH_SIZE` | `5` | Previews per run. |
| `REVAMP_MAX_PER_RUN` | `10` | Hard cap per run. |
| `REVAMP_PRICE_HOSTED_USD` / `REVAMP_PRICE_TRANSFER_USD` | `25` / `20` | The two one-time prices. |
| `REVAMP_VERCEL_MAX_PROJECTS` | `150` | Projects per Vercel account before moving to the next. |
| `REVAMP_VERCEL_WARN_BUFFER` | `10` | Warn you this many slots before full. |
| `REVAMP_CONTACT_PHONE` | auto | Number shown in the message. Default = your AgentPhone number (from `data/agentphone-state.json`). **In the files you sent that number was empty (`null`)**, so the phone line would be left out until AgentPhone has one. Set this to override. |
| `REVAMP_SENDER_EMAIL` | auto | Override the AgentMail address. |
| `REVAMP_MIN_WEAKNESS` | `3` | How dated a site must look to qualify. Raise it to be pickier. |
| `REVAMP_INBOUND` | on | Set `0` to stop Jarvis treating callers about a preview as business callers (otherwise it hangs up on non-users as before). |

Render needs: the GitHub token(s), `GITHUB_REPO`, WhatsApp (already there), `SENDER_NAME` and the price settings (used for payment links and the phone prompt), and `VERCEL_TOKEN` (used only to delete previews you decline).

## 4. First run (recommended order)

1. Optional local check: `node tests/revamp.test.js` (32 tests; the 8 browser tests need Playwright).
2. GitHub → Actions → **Website Revamp - Build Previews** → *Run workflow* → city "Austin, TX", count **1**.
3. You should get a WhatsApp: *Preview ready … Reply "yes xxxx"*. Open the link; check it looks right with no Vercel login.
4. Reply `yes xxxx` → Actions starts **Website Revamp - Send Approved** → you get "Sent to …" or manual details.
   Download the form screenshot from that run's *Artifacts* to see what was submitted.
5. Then try by voice: "hey jarvis run website outreach".

Voice/chat commands: *run website outreach*, *yes/no send the Bright Electric one*, *how's the website outreach going*,
*send Bright Electric a payment link* (add "the cheaper one" / "transfer" for the $20 tier; "email it to them" to send),
*deliver Bright Electric's site*.

## 5. Safety defaults (built in)

- **Nothing goes to a business without your `yes <code>`.** Only `yes`/`no` + a code that matches a waiting preview, or `yes all`, counts. A bare "yes" never sends.
- One Submit per business, never retried. The job is saved as `contacting` *before* the form is touched, so a crash or rerun can't double-send.
- CAPTCHA, a required checkbox/dropdown/file, an unknown required field, or no email/phone field → it stops and WhatsApps you the details instead. It never tries to get around a CAPTCHA and never falls back to email/text.
- Skips directories/social sites, sites that say "no soliciting", and anyone already contacted or opted out (shares the list `outreach-agent.js` already keeps).
- A caller who says stop on the phone is added to that opt-out list automatically.
- Previews are `noindex` so they don't appear in Google. For a paid hosted site, remove the `robots` meta line in `index.html` and the `X-Robots-Tag` block in `vercel.json`, then redeploy. The same note is in the customer's HOW-TO file.

## 6. Things to know

- **Replies:** the message tells businesses to reply to your AgentMail address or call your AI line. I didn't find code that watches that inbox, so check it (or the WhatsApp heads-up after calls) for answers.
- **Vercel's free Hobby plan is meant for non-commercial use.** You decided to proceed; if Vercel ever objects, a paid plan is the clean fix, and the token pool works with team/Pro tokens too. Using several free accounts to spread load may also run against their terms, so check before relying on it.
- **Solana Pay is one transfer per link**, and many small businesses won't have a wallet. Expect some to ask for another way.
- **Other trades** use the generic template (`revamp-generic.js`): a plain static page whose headline, services and about text are written by the AI from the business's current homepage (`revamp-copy.js`). It never invents prices, years, hours or reviews, and falls back to plain wording if the AI is unavailable. Photos are the business's own where usable, topped up with free Pexels stock photos if `PEXELS_API_KEY` is set.
- The "dated site" check is deliberately simple and conservative (missing mobile tag, legacy HTML, table layouts, fixed widths). It judges the HTML, not how the site looks, so skim previews before approving.
- **Not tested against live services:** Firecrawl (written to their v2 docs), Vercel's API, WhatsApp replies, AgentMail attachments (transfer-tier zip), and the GitHub dispatch call. Everything else, including a real headless browser submitting a local form exactly once, was tested. The first live run with count 1 is the real test.
