---
name: memory
description: Persistent local memory shared by all modules - remember and recall facts, preferences, project notes.
---
- Recall first: `aio-memory search "keywords"` (do this at the start of a task that may depend on past context).
- Remember: `aio-memory add "short factual note" --tag pref|project|fact --module NAME`. Store durable facts only (preferences, paths, decisions, results).
- `aio-memory list` / `aio-memory forget ID`. Never store passwords, tokens or keys (the tool refuses them).
