---
name: api-map
description: Map the APIs, endpoints, hosts, keys and architecture of an APK or a code folder (static analysis), then explain how it works.
---
- Run: `aio-api-map TARGET` (TARGET = .apk or a folder). Add `--llm` for a short local-LLM architecture summary.
- Output: Markdown report printed (and saved to ~/allinone-output/api-map/NAME/REPORT.md): package, launcher activity, permissions, exported components, network libs, hosts, base URLs, REST (Retrofit) endpoints, server routes, outgoing calls, possible secrets (masked).
- After running, read REPORT.md and explain to the owner in plain English: what the app does, how it talks to the network, risks, next files to inspect (use `read` on the cited paths).
- Findings stay on this machine. Never send keys or data anywhere; mask secrets when quoting.
