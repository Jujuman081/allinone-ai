---
name: aio-tools
description: Hand a task to the AIO Hub tools engine. Work with files, run shell commands or Python inside the AIO workspace folder and report the result.
---
Use this when the user's request needs the **tools** engine (Work with files, run shell commands or Python inside the AIO workspace folder and report the result.).

Run (exec tool):

```
aio-hub ask --engine tools "<the task, self-contained, in one line>"
```

- The first output line shows which engine answered and whether a local or API model was used.
- Relay the answer to the user in your own words and keep any numbered sources [1], [2] with their URLs.
- Do not pass passwords, API keys or other secrets in the task text.
