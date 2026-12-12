---
name: aio-music
description: Hand a task to the AIO Hub Music & Sound: original instrumental music/soundtracks (official MusicGen or built-in synth); no voice cloning.
---
Use this when the user's request matches: Music & Sound: original instrumental music/soundtracks (official MusicGen or built-in synth); no voice cloning.

Run (exec tool):

```
aio-hub agents run music "<the user's request, e.g. make a 20 second sad war soundtrack>"
```

- Pass the request as given; keep file names exactly as the user wrote them.
- Never pass passwords, API keys, seed phrases or other secrets in the task text.
- Anything that sends, posts, trades or deletes is never done automatically: the agent returns an Approve/Deny card or a draft.
