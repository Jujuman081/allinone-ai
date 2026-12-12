---
name: aio-budget
description: Hand a task to the AIO Hub Budget & Expenses: log spending/income in plain English (naira default), monthly budgets, reports, CSV export.
---
Use this when the user's request matches: Budget & Expenses: log spending/income in plain English (naira default), monthly budgets, reports, CSV export.

Run (exec tool):

```
aio-hub agents run budget "<the user's request, e.g. spent 5k on fuel yesterday>"
```

- Pass the request as given; keep file names exactly as the user wrote them.
- Never pass passwords, API keys, seed phrases or other secrets in the task text.
- Anything that sends, posts, trades or deletes is never done automatically: the agent returns an Approve/Deny card or a draft.
