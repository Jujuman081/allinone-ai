---
name: aio-social
description: Hand a task to the AIO Hub Content Planner: drafts of posts, captions, hashtags and weekly calendars (drafts only; never posts; lints misleading finance claims).
---
Use this when the user's request matches: Content Planner: drafts of posts, captions, hashtags and weekly calendars (drafts only; never posts; lints misleading finance claims).

Run (exec tool):

```
aio-hub agents run social "<the user's request, e.g. plan a week of X and Instagram posts for my crypto exchange>"
```

- Pass the request as given; keep file names exactly as the user wrote them.
- Never pass passwords, API keys, seed phrases or other secrets in the task text.
- Anything that sends, posts, trades or deletes is never done automatically: the agent returns an Approve/Deny card or a draft.
