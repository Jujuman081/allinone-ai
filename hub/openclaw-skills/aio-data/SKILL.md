---
name: aio-data
description: Hand a task to the AIO Hub Data Analyst: analyse a CSV/Excel/JSON file (stats, totals by group, SVG chart, insights; numbers computed in code).
---
Use this when the user's request matches: Data Analyst: analyse a CSV/Excel/JSON file (stats, totals by group, SVG chart, insights; numbers computed in code).

Run (exec tool):

```
aio-hub agents run data "<the user's request, e.g. analyse sales.csv: total amount by region>"
```

- Pass the request as given; keep file names exactly as the user wrote them.
- Never pass passwords, API keys, seed phrases or other secrets in the task text.
- Anything that sends, posts, trades or deletes is never done automatically: the agent returns an Approve/Deny card or a draft.
