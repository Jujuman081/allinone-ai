---
name: aio-research
description: Hand a task to the AIO Hub research engine. Fresh facts from the web: search, read pages, news, prices, anything after your training cutoff; returns a sourced summary.
---
Use this when the user's request needs the **research** engine (Fresh facts from the web: search, read pages, news, prices, anything after your training cutoff; returns a sourced summary.).

Run (exec tool):

```
aio-hub ask --engine research "<the task, self-contained, in one line>"
```

- The first output line shows which engine answered and whether a local or API model was used.
- Relay the answer to the user in your own words and keep any numbered sources [1], [2] with their URLs.
- Do not pass passwords, API keys or other secrets in the task text.
