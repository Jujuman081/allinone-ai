# ✂ Editor agent (v2.7) — built by JUJUMAN

Edit videos, photos and documents by saying what you want. Open-source tools only, everything on your PC. **Originals are never changed**: every result is a new file in `data/outputs/edits`.

## Where
- **Launcher → ✂ Editor tab**: drag & drop files, type the instruction (the plan appears as you type), click **Edit ▶**. The result (video / image / audio player, or a download link) shows in the tab and in the chat.
- **Chat**: "trim the first 10 seconds of betrayal.mp4 and add music war-drums.mp3", "remove the background from the last photo". Files are found by name in the Editor uploads and your outputs (videos, images, audio, edits), or the latest file of the kind you mention.
- **Phone (Full control)**: the Editor is in the Full-control allow-list.
- **CLI**: `aio-hub edit FILE... --do "..." [--plan-only] [--json]`, `aio-hub edit check`, `aio-hub edit ops`.
- **OpenClaw**: hand-off skill `aio-edit`.

## Agents work hand to hand
The team planner puts the Editor after the agents that make things and before Voice. Files made by one step are passed to the next (the Watch panel shows "📎 passes …" on each hand-off):

| Ask | Chain |
|---|---|
| make a drama video about …, then trim the first 2 seconds and add a title 'RAIN' | Drama Video → Editor |
| draw a picture of a lion and then remove the background | Image maker → Editor |
| research Lagos tech news and then save it as a PDF | Research → Editor (PDF from the research text) |
| summarise my contract documents and then save it as a Word document | Documents → Editor |
| convert notes.md to a word document and read it aloud | Editor → Voice (reads the new document) |

Any agent can also reply `HANDOFF editor: …`; its output files travel with the hand-off.

## Operations
**Video / audio (ffmpeg)**: trim, cut a section, split (at times / every N s), merge, transitions (fade, dissolve, wipe, slide, zoom, circle), crop (square, 9:16, 16:9, 4:5 or W×H), resize (720p, W×H, %), rotate / flip, speed (0.1–16×), add or replace music (looped, volume), volume / mute, text and titles, fade in/out, attach or burn `.srt` subtitles, **auto-subtitles** with the Whisper voice add-on, extract audio, frames / thumbnail, convert (mp4, webm, mov, mkv, gif, mp3, wav…), **compress for WhatsApp** (fits 16 MB) or phone.

**Photos (Pillow; ImageMagick for HEIC/odd formats)**: crop, resize, rotate / flip, brightness / contrast / saturation, filters (grayscale, sepia, vintage, invert, blur, sharpen, sketch, emboss, posterize), text, watermark (JUJUMAN by default, or your logo), collage, **background removal / replacement** (rembg u2netp), touch-up (local auto-enhance; "AI touch up: …" uses the SD-Turbo image add-on img2img), convert (png, jpg, webp, pdf…). Several photos → the same steps on each (batch).

**Documents (stdlib + pypdf, LibreOffice headless, pandoc, openpyxl)**: find-and-replace (DOCX, ODT, MD, TXT, HTML, CSV, XLSX), add a paragraph, merge / split / extract / rotate PDF pages, fill PDF form fields, convert DOCX ⇄ PDF ⇄ ODT ⇄ MD ⇄ HTML, XLSX ⇄ CSV, PPTX → PDF, spreadsheet edits (set a cell, add a row, sort by a column), make a new DOCX / PDF / MD / HTML from text. Without LibreOffice / pandoc, built-in writers still make DOCX, PDF, HTML and MD (plainer formatting).

## Install
Add-on `editor` (picked by default, ~0.21 GB): uses ffmpeg / pandoc already on the PC or downloads portable builds into `runtime/` (Windows and Linux x64), installs Pillow, openpyxl, rembg + onnxruntime into `runtime/pylibs`, and the 4.7 MB u2netp model. LibreOffice and ImageMagick are system installs, detected in their usual Windows / macOS / Linux places; `install.ps1 -EditorSystemTools` installs both with winget.

| Part | Download |
|---|---|
| ffmpeg (portable) | ~90 MB |
| pandoc (portable) | ~30 MB |
| Pillow + openpyxl | ~20 MB |
| rembg + onnxruntime | ~60 MB |
| u2netp model | 4.7 MB |
| LibreOffice (optional, system) | ~350 MB |
| ImageMagick (optional, system) | ~40 MB |

## Safety
The general content screen and the image maker's stricter screen (no sexual content involving minors, no explicit or deceptive deepfakes of real people, no explicit imagery) run on every photo/video instruction and every AI touch-up prompt. Face swapping is not an Editor operation. Nothing here can turn a guardrail off.
