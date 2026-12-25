'use strict';
/**
 * initiative/ideas.js — where an idea comes from.
 *
 * Not a model call. A model asked "how do we make money" produces the same
 * four platitudes every time and cannot see what the code already does. So the
 * candidates are written here against real state: the wallet balance, what the
 * earn and keysupply modules already cover, and the ledger of what was already
 * put to him and turned down.
 *
 * Each idea carries its own patch targets. A target is either literal code
 * (`body`, so the plan is deterministic) or a description for safe-deploy to
 * generate against, which still has to pass all four guards.
 */

const state = require('./state');

/**
 * candidates(ctx) → [{ key, title, why, targets }]
 * ctx = { sol, busy, sold, leads, bounties }
 */
function candidates(ctx = {}) {
  const sol = Number(ctx.sol || 0);
  const out = [];

  if (!ctx.sold) {
    out.push({
      key: 'close-existing-leads',
      title: 'Chase the leads already in LEADS.md before finding new ones',
      why: 'We have leads on file and nothing sold. Follow-up on the ones that opened the preview is cheaper than a fresh hunt, and it is the shortest path to a first payment.',
      targets: [{
        relFilePath: 'revamp-generic.js',
        bugDescription: 'Add a second follow-up pass: after a preview has been sent, if there is still no reply after 3 days, send one short reminder naming the preview link. Do not change the existing first-send path, the template, or any export.',
      }],
    });
  }

  if (!ctx.bounties) {
    out.push({
      key: 'bounty-board',
      title: 'Work the Superteam bounty board instead of waiting for lead replies',
      why: 'Bounties pay on delivery, not on a conversation. The earn queue and the RAE bridge are already built for it and nothing has used them, so this is mostly wiring rather than new work.',
      targets: [{
        relFilePath: 'earn/bounties.js',
        bugDescription: 'Add a ranking helper that sorts open jobs by reward descending and marks anything already attempted. Keep every existing export and do not change storage format.',
      }],
    });
  }

  if (sol < 0.01) {
    out.push({
      key: 'wallet-dust',
      title: 'Meter the proxy and take payment per call',
      why: 'There is almost nothing in the wallet, so the only way it grows is a product that takes payment. The proxy already exists and runs — it just has no counter or paywall on it.',
      targets: [{
        relFilePath: 'server.js',
        bugDescription: 'Add a request counter on the proxy routes, keyed by caller token, exposing GET /api/meter/:token. Do not change existing routes or exports.',
      }],
    });
  }

  out.push({
    key: 'lead-cold-email',
    title: 'Email the business before building the preview',
    why: 'Right now a full site is built for every business before anyone has replied. Emailing first would cut the wasted builds to only the ones that answer.',
    targets: [{
      relFilePath: 'revamp-generic.js',
      bugDescription: 'Add a first-contact step that emails the business before the preview build runs, gated behind a flag defaulting to off so current behaviour is unchanged.',
    }],
  });

  out.push({
    key: 'price-test',
    title: 'Put a price in the first email instead of asking them to make an offer',
    why: 'An open-ended offer stalls. A number either gets a yes or a counter, and both are faster than silence.',
    targets: [{
      relFilePath: 'revamp-generic.js',
      bugDescription: 'Add a price line to the outbound preview email, read from a PRICE_GBP env var with a sane default. Do not touch the template or the enquiry form.',
    }],
  });

  return out;
}

/** The first candidate that was never put to him before, or null. */
function pick(ctx) {
  for (const idea of candidates(ctx)) {
    if (!state.alreadyTried(idea.title)) return idea;
  }
  return null;
}

module.exports = { candidates, pick };
