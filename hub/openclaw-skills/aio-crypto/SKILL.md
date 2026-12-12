---
name: aio-crypto
description: Hand a task to the AIO Hub Crypto Watcher: read-only crypto prices, 24h change, RSI/trend and a holdings tracker. Never trades or connects to wallets/exchanges.
---
Use this when the user's request matches: Crypto Watcher: read-only crypto prices, 24h change, RSI/trend and a holdings tracker. Never trades or connects to wallets/exchanges.

Run (exec tool):

```
aio-hub agents run crypto "<the user's request, e.g. BTC and ETH price with technical analysis>"
```

- Pass the request as given; keep file names exactly as the user wrote them.
- Never pass passwords, API keys, seed phrases or other secrets in the task text.
- Anything that sends, posts, trades or deletes is never done automatically: the agent returns an Approve/Deny card or a draft.
