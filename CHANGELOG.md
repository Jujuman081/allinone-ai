# Changelog — built by JUJUMAN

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
