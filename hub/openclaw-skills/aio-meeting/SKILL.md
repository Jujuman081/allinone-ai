---
name: aio-meeting
description: Hand a task to the AIO Hub Meeting Notes: recording or transcript to summary, decisions and action items (local Whisper).
---
Use this when the user's request matches: Meeting Notes: recording or transcript to summary, decisions and action items (local Whisper).

Run (exec tool):

```
aio-hub agents run meeting "<the user's request, e.g. summarise meeting.m4a into notes and action items>"
```

- Pass the request as given; keep file names exactly as the user wrote them.
- Never pass passwords, API keys, seed phrases or other secrets in the task text.
- Anything that sends, posts, trades or deletes is never done automatically: the agent returns an Approve/Deny card or a draft.
