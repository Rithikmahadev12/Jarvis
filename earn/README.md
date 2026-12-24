# earn

Jarvis trying to make money on its own initiative, on a Solana receive wallet.

```js
const earn = require('./earn');
earn.setNotifier(sendToOwner);
await earn.status();   // address, SOL, guard verdict
await earn.tick();     // one bounded step, never a spin
```

| file | job |
|---|---|
| `wallet.js` | ed25519 keypair (PKCS8 0600), base58 address, `data/solana.json` |
| `rpc.js` | read-only Solana JSON-RPC: balance, lamport maths |
| `guardrails.js` | spend cap (0.02 SOL) + fee reserve (0.01 SOL) — refuse, don't guess |
| `rae.js` | subprocess bridge to reverse-api-engineer: HAR → typed client |
| `bounties.js` | on-disk queue, forward-only status machine |
| `index.js` | scan → build → submit, one job per tick |

## Why a queue, not an in-memory loop

A job is a record: it survives a Render restart, it can be inspected, and
`found → building → built → submitted → paid` cannot slide backwards without
`force`. Nothing claims a payout it hasn't got — `submitted` is not `paid`.

## Safety

- Guardrails run **before** any build. At or below the reserve it stops and says
  so instead of burning the fee balance.
- Balance unknown (RPC down) means read-only work only.
- One job per tick, so one bad listing can't spawn a hundred builds.

## Env

`SOLANA_RPC_URL`, `SOLANA_KEY_FILE`, `EARN_CAP_SOL`, `EARN_RESERVE_SOL`,
`EARN_QUEUE`, `EARN_OUT`, `RAE_CLI`.

## Install RAE

```
pipx install git+https://github.com/oztrkoguz/reverse-api-engineer
```
