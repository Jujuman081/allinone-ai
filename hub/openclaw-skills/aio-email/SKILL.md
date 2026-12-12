---
name: aio-email
description: Hand a task to the AIO Hub Email Assistant: read-only inbox summary/search with scam flags, reply drafts. Sending always needs the user's Approve card.
---
Use this when the user's request matches: Email Assistant: read-only inbox summary/search with scam flags, reply drafts. Sending always needs the user's Approve card.

Run (exec tool):

```
aio-hub agents run email "<the user's request, e.g. summarise my unread emails>"
```

- Pass the request as given; keep file names exactly as the user wrote them.
- Never pass passwords, API keys, seed phrases or other secrets in the task text.
- Anything that sends, posts, trades or deletes is never done automatically: the agent returns an Approve/Deny card or a draft.
