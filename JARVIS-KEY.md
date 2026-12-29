# jarvis wallet key

## before turning it on
1. the repo is public and `.env` is in it. make the repo private, then replace every token and key in `.env`. history keeps the old ones, so replacing them is what counts.
2. copy the new values into render's environment settings before removing `.env` from git (`git rm --cached .env .env.new`), or the deploy may lose its settings.
3. on render set `WALLET_ENCRYPTION_SECRET` (long, random, saved in a password manager) and `WALLET_WHATSAPP=1`. losing the secret makes the bucket copy unreadable.

## commands (owner only, on whatsapp)
`wallet address` (creates the wallet the first time), `wallet key`, `wallet rotate`, `wallet rotate confirm`

import the key into phantom straight away, so the bucket isn't your only copy.

## old address
`2g38nD9vPxpHLqaxrbZZW6ET3aJisar8BoeXvLoprBP9` is recorded in `data/wallet-history.json` when replaced. this change does not have its key. if it holds funds, find that key first.
