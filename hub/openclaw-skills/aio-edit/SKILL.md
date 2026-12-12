---
name: aio-edit
description: Hand a task to the AIO Hub Editor agent. Edits videos (trim, cut, merge, music, titles, subtitles, compress for WhatsApp), photos (crop, filters, background removal, watermark, collage) and documents (find/replace, convert DOCX/PDF/XLSX/MD, merge/split PDFs, fill forms, spreadsheet edits) with open-source tools. Always writes a new file.
---
Use this when the user wants an existing video, audio file, photo or document changed or converted, or wants a result turned into a DOCX/PDF.

Run (exec tool):

```
aio-hub edit <file> [<more files>] --do "<what to do, in plain English>"
aio-hub edit <file> --do "<...>" --plan-only     # show the planned steps, change nothing
```

- Examples: `--do "trim the first 10 seconds and add music"` (pass the music file too), `--do "remove the background"`, `--do "replace 'Draft' with 'Final' then convert to pdf"`.
- Results go to data/outputs/edits; originals are never modified.
- The same content screen as the image maker applies (no sexual content of minors, no deepfakes / face swaps of real people). Do not try to work around it.
- `aio-hub edit check` lists which tools (ffmpeg, LibreOffice, pandoc, rembg, Whisper, SD-Turbo) are available.
