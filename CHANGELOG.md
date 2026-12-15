# Changelog — built by JUJUMAN

## v2.10.0
- **PC manager** (new, docs/PC-MANAGEMENT.md): "install whatsapp", "uninstall vlc", "update all my apps" now work end to end without depending on the model choosing a tool. The request is recognised deterministically (typos and capitals fine), the app is resolved with `winget search` (Store source included), the exact command is shown, and it runs only after the user presses Approve (existing PENDING / Approve flow).
- **winget bootstrap**: if winget is missing (China-ROM Windows), the hub offers to install Microsoft's App Installer (aka.ms/getwinget + VCLibs + UI.Xaml, resumable) and then continues; if that fails it falls back to the app vendor's official installer (signature checked, official domain only). macOS: brew, Linux: flatpak/apt (sudo needed).
- **Missing add-ons**: "(hand-off limit reached)" is gone. When an agent hands work to an add-on that isn't installed (browser, coding, ...), the hub offers to install it (size shown, resumable download, Approve) and the current agent still does what it can. New phrases: "install the coding agent", "add browser agent". The screen helper offers to switch itself on.
- **PC management by terminal command**: system health (RAM/CPU/GPU/disk/battery), running programs, startup apps, Windows Update status, drivers, Wi-Fi/IP info, find files, biggest files, open apps/folders/Settings pages (no approval); dark mode, display language, region, brightness, volume, sleep/screen timeout/power plan, Wi-Fi connect, close/force-close a frozen program, organize/clean Downloads (moves, undoable), clean temp files, move a file (Approve first).
- **Visible terminal**: every command and its live output appear in the Watch panel and as steps in the chat; "show me the terminal" runs approved changes in a visible PowerShell window.
- Approval box now shows "Working..." during long installs and can chain a second approval (winget first, then the app).
- Installer: banner shows the real version; live download progress lines pass PSScriptAnalyzer. New **Update-AIO-Hub.bat** updates only the app code (keeps models, chats, settings).
- Guardrails unchanged: ALWAYS_REFUSE / DENY / PROTECTED / SECRETS_RE / CONFIRM_RE untouched; the PC manager runs fixed templates, not model-written commands.
- Tests: hub/tests/test_v210.py (40 tests, all external commands mocked). The phone-approval browser test now clears leftover approvals first.

## v2.9.2
- **Tools agent self-check for web apps**: when the Tools agent finishes and wrote a web app (a folder with index.html), AIO Hub opens it in a headless browser (bundled Chromium, if the browser add-on is installed; otherwise node --check on the JavaScript). It loads the page and every navigation route, opens the first product page, clicks "Add to cart" and opens the cart, and collects JavaScript errors, console errors and failed requests. If it finds problems it gives them back to the model for ONE fix round, then checks again. Results show in Watch as web_check steps. Turn off with engines.tools.web_smoke = false. Nothing leaves the PC (served on 127.0.0.1 only).
- **Launcher**: old chat entries whose screenshot was pruned (only the newest few are kept) showed a 404 in the browser console; a missing image now returns a small "image no longer stored" placeholder.
- Tests: hub/tests/test_v292.py and test_v292b.py. Full suite 301 passing (1 skipped: browser check when Chromium is not in the test environment).
- E-commerce test: the AI-built shop needed hand fixes to the router and the cart page; the final version passes 26 of 26 browser checks. Details in docs/SITE-BUILDING.md.

## v2.9.1
- **Fix: a large write_file was returned as plain text instead of being executed.** When a model's JSON tool call was cut off by the token limit, had raw newlines, or was wrapped in prose/fences, `json.loads` failed and the whole call came back as the "answer", so the file was never written. The Tools agent now recovers the path and content by hand, saves what it has, and asks the model to continue with the new `append_file` tool. `engines.tools.max_tokens` is configurable (was fixed at 1200).
- **Syntax check after every file write** (JS via node, JSON, Python): the model sees "SYNTAX ERROR in app.js: ..." and is told to rewrite that file. Double-escaped files (one line full of literal backslash-n) are decoded automatically.
- **Watch panel**: file writes show a code preview.
- **Launcher fixes**: the "👁 Watch" button could ignore the first click while the splash overlay was still up (the splash now never blocks clicks and gives up waiting for the status call after 5 s); `/favicon.ico` no longer returns 401 (public icon, no token needed).
- Test fix: test_v25 no longer depends on the OLLAMA_MODELS of the machine running it. New tests: hub/tests/test_v291.py (14). Full suite: 292 passing.
- Docs: docs/SITE-BUILDING.md and docs/prompts/ecommerce-site.txt. Live e-commerce test (7B on CPU): built in 12.8 min, 8/12 browser checks passed; with one hand-replaced router 20/25 (details and remaining bugs in docs/SITE-BUILDING.md). E-commerce test: a local Qwen2.5-Coder 7B (CPU only) was asked to build a 5-file shop; the failures found while testing (cut-off file, repeated variable, double escaping) are what the fixes above address.

## v2.9.0
- **Eight new agents**: Data Analyst (CSV/XLSX/JSON → stats, group totals, SVG charts, insights), Crypto Watcher (read-only prices in USD/₦, RSI/trend, holdings tracker), Budget & Expenses (plain-English ledger in naira, budgets, report + chart, CSV export), Content Planner (post drafts and calendars, length checks, misleading-finance-claim lint; drafts only), Email Assistant add-on (read-only IMAP summary/search, phishing flags, reply drafts; sending needs Approve), Meeting Notes add-on (recording/transcript → summary, decisions, action items), Scan & OCR add-on (RapidOCR / tesseract / vision model; receipts → Budget), Music & Sound add-on (official MusicGen small/medium by RAM tier, built-in synth fallback).
- Wired into the router (images with "extract the text" go to Scan), team planner stages and reviewer (hand-offs visible in Watch), approval cards, the phone and scheduler allow-lists (read-only agents only), installer add-ons with sizes (auto-picks Email + Meeting everywhere, Scan from 12 GB), OpenClaw skills "aio-data" … "aio-music", CLI "aio-hub agents" and "aio-hub email setup", and a new animated **Agents** tab. Chat now shows downloadable files ("files_out") and serves SVG charts.
- Routing change: "bitcoin/BTC price" now goes to the Crypto Watcher instead of Research (existing tests were updated accordingly).
- Guardrails unchanged; new locked refusals listed in the README. Tests: "hub/tests/test_v29.py" (fake price feed, fake IMAP/SMTP, no model weights).

## v2.8.0
- **Movie mode for the Drama Video agent** (default): stories become real short films instead of narrated slideshows. Screenplay shot list (establishing / wide / medium / close-up / over-the-shoulder / tracking / insert, 2-5 s each, camera move + action) written by the local model or edited by hand; **characters speak their own lines** with different Piper voices (male/female, pitch/speed variants), no narrator by default; dialogue timed to shots, speaker-labelled subtitles.
- **Sound design**: rain, wind, crowd beds and gunfire / explosion / footstep hits plus a simple score, all synthesized locally by ffmpeg (no samples, nothing copyrighted), ducked under dialogue.
- **Editing**: cuts, fades between scenes, "JUJUMAN presents" title card, scrolling end credits, 2.39:1 letterbox, colour grade presets or your own .cube LUT, requested runtime hit exactly (e.g. 3:00) with cutaway coverage shots.
- **Watermark fix**: the JUJUMAN watermark now sits top-right (inside the letterbox bar), so it never overlaps subtitles, in movie and classic mode.
- **Motion**: real model is the default (LTX-Video 2B on 16 GB, Wan above); image-to-video from a per-shot keyframe for LTX-Video 2B and Wan 2.2 TI2V-5B (official I2V pipelines), fixed per-character seeds and a character reference sheet. Storyboard is fallback only and stamped "PREVIEW - storyboard stills, not motion".
- **Hand-off to the Editor agent**: every film comes with timeline.json (shot cut points, lines) and a handoff record for the team chain.
- **UI**: Settings → Drama Video → Movie mode toggles, ① Plan shots (editable shot list + honest time estimate), ② Render with animated per-shot progress. CLI: aio-hub video plan / make --runtime 180 [--classic | --storyboard-preview]. API: /api/video plan | render, /api/video/job.
- Guardrails unchanged plus refusal of voice/face cloning, face swap and deepfakes. Tests: hub/tests/test_v28.py. Docs: docs/MOVIE.md.
- Honest expectation on a GTX 1050 4 GB: ~14-15 min per shot, ~11-12 h for a 3-minute film (estimate, not yet measured on real hardware).

## v2.7.0
- **Editor agent** (add-on `editor`, ~0.21 GB, open-source tools only): videos/audio with ffmpeg (trim, cut, split, merge, transitions, crop/resize/rotate, speed, add/replace music, volume, titles/text, fades, attach/burn subtitles, **auto-subtitles via the Whisper voice add-on**, extract audio/frames, convert, **compress for WhatsApp/phone**), photos with Pillow/ImageMagick (crop, resize, rotate, brightness/contrast/saturation, filters, text, watermark, collage, **background removal/replacement with rembg**, convert, batch, local or **AI touch-up via the SD-Turbo add-on**), documents with LibreOffice headless/pandoc/pypdf/openpyxl (find-and-replace in DOCX/ODT/MD/TXT/HTML/CSV/XLSX, add paragraphs, merge/split/extract/rotate PDFs, fill PDF forms, convert DOCX/PDF/ODT/MD/HTML/XLSX/CSV/PPTX, set cells/add rows/sort), with built-in DOCX/PDF writers when those tools are missing.
- **Plain-English planning**: "trim the first 10 seconds and add music" → ordered operations (rule planner; the local model only as a validated fallback). **Never overwrites originals**: every result is a new file in `data/outputs/edits`.
- **Agents hand to hand**: the team planner places the Editor after Research/Documents/Image/Drama Video and before Voice; files made by a step travel to the next step (and with `HANDOFF editor:` replies). Tested chains: Drama Video → Editor, Image → Editor, Research/Documents → Editor (DOCX/PDF), Editor → Voice (reads the new document). The **Watch** panel shows each hand-off with the files it passes.
- **Launcher ✂ Editor tab**: animated drag-and-drop zone, live plan chips, example prompts per file type, tool status, result preview (video/image/audio/download), recent files; results also appear in chat. Phone Full-control allow-list includes the Editor. Router, OpenClaw skill `aio-edit`, CLI `aio-hub edit FILE... --do "..."` / `check` / `ops`, `install.ps1 -EditorSystemTools` (winget LibreOffice + ImageMagick), docs/EDITOR.md.
- Guardrails: the general screen + the image maker's screen run on every photo/video instruction and AI touch-up prompt; face swaps/deepfakes are refused; nothing weakened. Tests: `hub/tests/test_v27.py` (25 tests on tiny generated samples); full suite 244 passing.
## v2.6.1
- **Fix (storyboard mode)**: each still's camera move was a fixed 3 s and the last frame was then frozen for the rest of the narration, so a long narrated scene (15-20 s) sat on a frozen image. The voiceover is now generated first and every storyboard clip lasts as long as its narration, with one slow push-in spread over the whole clip. Verified end to end on a CPU-only 8-CPU/16 GB box: 10-scene war-drama script, SD-Turbo stills, Piper voiceover, burned subtitles, JUJUMAN watermark -> 2:35 MP4 in about 9 minutes.

## v2.6.0
- **Drama Video agent is back**: script or idea → scene-by-scene clips → one MP4 (ffmpeg), with style/character consistency, Piper voiceover, subtitles and a toggleable JUJUMAN watermark. Routed automatically ("make a drama video …"), OpenClaw hand-off skill `aio-video`, launcher Settings → Drama Video, CLI `aio-hub video`, add-on `video`.
- **Hardware tiers 8 / 16 / 24 / 32 / 48+ GB**, each downloadable on any PC (auto-detection only picks the default): storyboard motion, LTX-Video 2B, Wan 2.1 1.3B / 14B, Wan 2.2 TI2V-5B / T2V-A14B — official upstream repos only. Memory planner (text encoder on CPU then freed; gpu / fp8 storage / model offload / sequential offload / CPU; fp32 on Pascal GPUs) with honest per-clip time estimates.
- **Cloud mode**: official MiniMax H3 API (H3 open weights are 33B multi-GPU and region-licensed, so they are never downloaded).
- **Animated launcher**: JUJUMAN splash, particle + aurora background, glass panels, state-aware hero orb (idle/listening/thinking/speaking), panel transitions, ripples, hover lifts, progress shimmer, video playback in chat. Lightweight CSS/vanilla JS; honours reduced motion.
- Guardrails unchanged and applied to every scene; no option to disable content filtering; no non-official or safety-removed models. Tests: `hub/tests/test_v26.py` (stub generator, real ffmpeg).

## v2.5.0
- **Model installer**: install models from chat (`install qwen2.5-coder:14b`, `install model <Hugging Face GGUF URL>`) or in **Settings → Models · installer**, which has a **custom paste field** for any Ollama tag or Hugging Face GGUF URL / repo, a **recommended list** in tiers 4B/8B/14B/32B/70B with RAM/VRAM detection (32 GB machines see 32B as available/recommended), and an **installed models** table with assign-to-engine and remove. Chat also supports `list models`, `recommended models`, `assign <model> to <engine>`, `remove model <name>`.
- **Always-on screen for safety-removed builds**: tag, repo, URL, Ollama manifest/system prompt/template, Hugging Face model-card metadata and GGUF header are checked before download; abliterated / ablated / uncensored / jailbroken / no-guardrails / safety-removed builds and the uncensored Dolphin family are refused on every path (chat, paste field, Downloads tab, pull endpoint, download worker, engine model assignment). Not disableable from the app. Standard models are unaffected.
- Hugging Face GGUF repos/URLs are downloaded directly (Q4_K_M preferred, or the requested quant) and registered with Ollama.
- Existing guardrails, including the v2.4 self-extension guardrail, unchanged. JUJUMAN branding unchanged. Tests: `hub/tests/test_v25.py`.

## v2.4.0
- **Self-extension**: ask in chat and AIO Hub builds a new tool/engine for itself — scaffolds under `data/extensions/<name>/`, generates code (coding engine when available, safe stdlib template otherwise), runs sandbox tests, and only enables the extension when tests pass. It shows up as an engine card and pill. Manage enable / disable / remove in **Settings → Self-built extensions**; every build is logged to `data/extensions/build-log.jsonl`.
- **Chat phrases**: `build me a tool that converts CSV to JSON`, `create an extension called unit-convert that converts km to miles`, `list my extensions`, `enable/disable/remove the extension NAME`.
- **Hard safety (cannot be disabled by this feature)**: the same `guard` refusals apply; extra locked checks refuse spyware / malware / covert device-access requests and any request to remove, weaken or bypass the guardrails (including "abliterated"/jailbreak models). Generated code is re-screened (forbidden imports and patterns); extensions run in a subprocess and cannot modify `guard.py`, `selfext.py` or `data/config` secrets. The feature cannot turn its own lock off.
- JUJUMAN branding unchanged. Tests: `hub/tests/test_v24.py`.

## v2.3.0 (final planned release)
- **Phone Full control** (opt-in): second pairing level with its own QR code + PIN (PBKDF2), any agent from the phone, live **Watch stream** (SSE, long-poll fallback, browser frames, Pause/Resume/Stop), **Approve / Deny** cards for destructive tool actions and **every live forex trade** (`phone.confirm_live_trades`, default on; no answer = no trade), chat **history synced** with the desktop, progress notifications per step (system notification / in-page toast; Web Push **beta**, RFC 8291 verified with the test vector), installable **PWA**.
- **Live call mode (beta)** over a WebSocket (own RFC 6455 implementation): VAD → Whisper → light mode → sentence-streamed Piper, narration of long tasks, barge-in, "stop" / "hang up" voice commands.
- **Remote access** (off by default): `aio-hub remote tailscale|cloudflare` + docs/REMOTE.md; remote requests only for Full-control phones unlocked with the PIN, rate limited, optional Tailscale-login allow-list, phone port only (never the main API).
- **Hausa / Yoruba / Igbo**: optional NLLB-200 distilled 600M / 1.3B (CTranslate2, int8, CPU; CC-BY-NC) with sha256-pinned downloads; African languages route to it (`translator.african`), new "fair" rating, round-trip scores re-measured (Hausa 0.0 → 0.87, Yoruba 0.17 → 0.64, Igbo 0.11 → 0.91; see README).
- **Team planner v2**: model-written dependency graphs (validated), parallel steps within RAM limits (never two heavy models), live progress checklist in Watch (launcher + phone).
- **Scheduler triggers**: forex price / crossing / RSI / big-move alerts and web-page watches ("tell me when…"), notify only.
- **Streamed TTS**: persistent Piper process, `/api/tts/stream`, next-sentence prefetch in the launcher.
- **Documents folder watcher** (off by default).
- **Windows hardening**: `-DryRun` on install.ps1 and the launchers, PSScriptAnalyzer-clean, `aio-hub doctor` + Settings → System check, pure-Python certificate fallback without openssl, stale-PID safety, DPI-aware screen capture. **Fixed:** PowerShell notification text with typographic quotes (‘ ’) could break out of the string (command injection); data now travels via environment variables and `-EncodedCommand`.
- Final debugging pass: see the release notes.

## v2.2.0
- **Scheduler** (new core agent): natural-language reminders and automations (once / every N / daily / weekly / monthly) with launcher bell + toasts, OS notification, spoken alerts (Piper) and phone delivery. Unattended jobs run restricted (no Tools, Browser, Screen, Image, Full PC access); a job cannot create jobs; missed runs are skipped and announced. List / cancel / pause / resume in chat or on the new Schedule tab.
- **Phone companion** (off by default, LAN only): separate small server, QR + one-time code pairing, hashed revocable device tokens, read-only agent set, mobile page with chat, mic, alerts and schedule, HTTPS via a self-signed cert when openssl is present, audit log without message text.
- **Translator** (new core agent): English, French, Arabic, Nigerian Pidgin, Hausa, Yoruba, Igbo (+ Spanish, Portuguese, German, Swahili). Per-language reliability notes (Hausa/Yoruba/Igbo rated **poor** on small local models), back-translation check with a "probably wrong" warning, stuck-generation handling, Translator → Voice chain that speaks the translation verbatim, French/Arabic Piper voices on demand.
- **Screen helper** (new core agent, off by default): screenshot on request only, local vision model only, last 5 kept, purge button, refuses phone/schedule sources.
- **Download manager**: one queue for models, add-ons and voices with progress, speed, ETA, free-disk check, pause / resume / cancel, resumable partial files, a Downloads tab and a progress pill in the launcher.
- 15 agents. 34 new tests (107 total).
- **Fix (affects v2.1.0):** the launcher chat box did nothing in the browser because `send()` assigned `prevEng` before declaring it (a JavaScript "cannot access before initialization" error). The CLI, API, phone page and scheduler were not affected. Fixed here, with a regression test. If you are on v2.1.0, update.

## v2.1.0
- 12 cooperating agents: core (brain, research, tools, reasoning, team) + add-ons (coding, documents, vision, voice, image, forex, browser). Add-ons load on demand; installer lists sizes.
- Auto engine picker by default; router + team planner chain agents; shared context and memory; reviewer pass.
- Light / Auto / Deep thinking modes with streaming and escalation.
- Forex agent, backtests, walk-forward, paper account, gated live trading (OANDA v20 + MT5), hard limits, kill switch, audit trail. Live trading is OFF by default.
- Opt-in Full PC access with confirmations, command log and guardrails.
- Wake word with custom name (local, opt-in), Browser agent (Playwright + portable Chromium), Watch view (live SSE, browser screencast, controls, replay).
- Long-term memory (secrets never stored), self-learning skills, model tiers 1.7B-70B with auto-detect, per-engine switching.
- Animated, reduce-motion-aware UI; JUJUMAN branding (splash, corner mark, About, footer, installer banners).

Next (planned small releases): see the backlog in the v2.2.0 release notes.
