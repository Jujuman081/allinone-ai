---
name: video-maker
description: Make a simple explainer/drama video from a script - storyboard images, local narration, ffmpeg assembly.
---
This machine has no text-to-video model; build videos from parts:
1. Write the script (skill `script-writing`) and split into scenes of 1-2 sentences.
2. Create images per scene (user-supplied, or via any image tool the owner has configured); put them in ~/allinone-output/video/NAME/.
3. Assemble: `aio-video ~/allinone-output/video/NAME.mp4 --voice "full narration text" img1.png img2.png ...` (local Piper voice + ffmpeg slideshow).
4. Report the output path and duration.
