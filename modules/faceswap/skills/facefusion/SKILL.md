---
name: facefusion
description: Face swap in an image or video with FaceFusion (CPU, headless). Only for the owner's own, consented or synthetic images.
---
- Run: `aio-facefusion SOURCE_FACE.jpg TARGET.jpg [OUT]` (target can be a short video; slow on CPU). Prints the output path under ~/allinone-output/faceswap.
- It unloads the local LLM first to free RAM; the LLM reloads on the next chat.
- FaceFusion's built-in content safeguards are ON. If it refuses an input, report that to the owner; never try to bypass it.
- Do not use photos of real people without their consent, and never for deception, impersonation or harassment.
