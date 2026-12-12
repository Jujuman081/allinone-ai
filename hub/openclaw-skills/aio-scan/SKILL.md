---
name: aio-scan
description: Hand a task to the AIO Hub Scan & OCR: text from photos, screenshots, scanned PDFs and receipts.
---
Use this when the user's request matches: Scan & OCR: text from photos, screenshots, scanned PDFs and receipts.

Run (exec tool):

```
aio-hub agents run scan "<the user's request, e.g. scan receipt.jpg>"
```

- Pass the request as given; keep file names exactly as the user wrote them.
- Never pass passwords, API keys, seed phrases or other secrets in the task text.
- Anything that sends, posts, trades or deletes is never done automatically: the agent returns an Approve/Deny card or a draft.
