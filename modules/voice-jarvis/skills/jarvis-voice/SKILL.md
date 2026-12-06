---
name: jarvis-voice
description: Local voice - speech-to-text (faster-whisper) and text-to-speech (Piper, British male). Use to transcribe audio or speak a reply.
---
- Speak: `jarvis-say "text"` -> prints a .wav path under ~/allinone-output/voice (play or send it to the owner).
- Transcribe: `jarvis-listen FILE.wav` (also mp3/m4a/ogg) -> prints text. `jarvis-listen FILE small.en` for higher accuracy.
- Everything runs locally on CPU; nothing is uploaded.
