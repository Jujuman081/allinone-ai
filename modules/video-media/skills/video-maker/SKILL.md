---
name: video-maker
description: Make a drama/explainer video from a script - real text-to-video clips through the AIO Hub Drama Video agent, or a storyboard slideshow.
---
1. Write the script (skill script-writing). Optional header lines: "Style: ...", "Characters:" with "- Name: look", then "Scene 1", "Scene 2" ... with one line of action and "Name: dialogue" lines.
2. Real video: aio-hub video make script.txt (or ask the hub "make a drama video: ..."). It picks the official model for this PC's tier
   (aio-hub video tiers shows the table), renders one clip per scene, adds Piper voiceover, subtitles and the JUJUMAN watermark, and stitches them with ffmpeg.
3. No video model installed: aio-video OUT.mp4 --voice "narration" img1.png img2.png ... (ffmpeg slideshow).
4. Report the output path and duration. Only official, safety-intact models are used.
