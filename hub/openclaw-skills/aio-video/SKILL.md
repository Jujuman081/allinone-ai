---
name: aio-video
description: Hand a task to the AIO Hub Drama Video agent. Turns a drama script or scene idea into short video clips (scene by scene) stitched into one MP4 with voiceover, subtitles and a JUJUMAN watermark, using the official open video model that fits this PC.
---
Use this when the user wants a video, clip, short film or drama scene made from a script, story or idea.

Run (exec tool):

```
aio-hub ask --engine video "<the script or scene idea; keep Style:/Characters:/Scene N lines if the user gave them>"
```

- The answer names the MP4 file (in data/outputs/videos) and how it was made (local model, storyboard motion or cloud API).
- Local video generation is slow on small GPUs (minutes per clip on a 4 GB card); tell the user before starting a long script.
- Only official, safety-intact models are used. Never ask for or suggest uncensored / "restrictions removed" models; the content screen cannot be turned off.
- Do not pass passwords, API keys or other secrets in the task text.
