---
name: aio-reasoning
description: Hand a task to the AIO Hub reasoning engine. Hard maths, logic, proofs and careful multi-step decisions using the dedicated reasoning model.
---
Use this when the user's request needs the **reasoning** engine (Hard maths, logic, proofs and careful multi-step decisions using the dedicated reasoning model.).

Run (exec tool):

```
aio-hub ask --engine reasoning "<the task, self-contained, in one line>"
```

- The first output line shows which engine answered and whether a local or API model was used.
- Relay the answer to the user in your own words and keep any numbered sources [1], [2] with their URLs.
- Do not pass passwords, API keys or other secrets in the task text.
