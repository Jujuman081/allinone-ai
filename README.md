<div align="center">

# J U J U M A N
**Built by JUJUMAN** · MIT licence

# AIO Hub v2.10.0: one assistant, fifteen+ cooperating agents, self-extension, model installer, local + API, USB-portable

</div>

**You just ask. The agents team up on their own.** AIO Hub runs on your own PC with local models, uses an OpenAI-compatible API model
when you add a key, and can live entirely on a **USB drive** you plug into any Windows 10/11 PC (Linux/macOS too). Free and open source
(MIT). Guardrails always on. Nothing leaves your computer unless you add an API key.

![tour](docs/screenshots/tour.gif)

## Everything works together

The picker defaults to **Auto**. A weighted router picks the agent for simple requests. When a request needs several agents, the **team
planner** splits it into steps, runs them in order (or side by side when the hardware allows), hands each result to the next agent, and a
**reviewer** pass writes the final answer. Agents share the same memory, the same context and the same Watch view.

```mermaid
flowchart LR
    U([You: text, voice, phone, schedule]) --> R{Router + Team planner}
    M[(Memory<br/>facts, preferences, past chats)] -. context .-> R
    R -->|one agent is enough| A1[Brain / Research / Coding / Documents / Vision / Image / Forex / Browser / Tools / Translator / Screen]
    R -->|several agents needed| P[Plan: research → forex → voice]
    P --> S1[Step 1 agent] -->|result| S2[Step 2 agent] -->|result| S3[Step 3 agent]
    S3 --> V[Reviewer: checks the results, writes the answer]
    V --> T[Voice agent: speaks it]
    A1 --> OUT([Reply + sources + audio + images])
    T --> OUT
    S1 & S2 & S3 & V & A1 -. live events .-> W[Watch view: plan, tools, stdout, browser, thinking, controls]
    OUT -->|multi-step job worked| K[Offer: save as a skill]
    K -.-> R
```

```
 "research EURUSD news, analyse the chart, and tell me the summary by voice"
   router -> planner:  research -> forex -> (reviewer) -> voice
   research : searches the web, reads pages, cites sources
   forex    : live Yahoo candles, RSI / EMA / ATR / support+resistance, trade idea with ATR stop
   reviewer : checks both results, writes a 3-sentence spoken summary
   voice    : Piper speaks it, the launcher plays it
   measured on a 16 GB CPU-only box: 152 s end to end (research 38 s, forex 92 s, reviewer 21 s, voice 1 s)
```

Single-agent requests with "answer by voice" or "read it aloud" automatically get the voice agent appended; "fix this bug and run it" hands
from coding to tools by itself. Turn the planner off with `team.auto = false` in `data/config/engines.json`.

## The agents

| Agent | What it does | Default local model (8B tier / 16 GB laptop) | Download | With an API key |
|---|---|---|---|---|
| 🧠 **Brain** | chat, planning, memory; routes everything; OpenClaw runtime for deep brain tasks when installed | Qwen3 8B q4 (deep) · Qwen3 4B-Instruct (light) | 5.2 GB (+2.6 GB light) | `AIO_API_MODEL` |
| 🔎 **Research** | keyless web search (DuckDuckGo, Wikipedia, SearXNG), reads pages, cites [1] [2] | Qwen3 | – | `AIO_API_MODEL` |
| 🛠 **Tools** | files, shell and Python in a sandbox folder; opt-in **Full PC access** | Qwen3 | – | `AIO_API_MODEL` |
| 🧮 **Reasoning** | maths, logic, careful decisions | DeepSeek-R1 8B | 5.2 GB | `AIO_API_REASONING_MODEL` |
| 👥 **Team** | planner → agents in sequence/parallel → reviewer | Qwen3 | – | `AIO_API_MODEL` |
| 🎬 **Drama Video** | story / script → **movie mode** (v2.8): shot list, characters with their own voices, sound effects + score, title card and credits, JUJUMAN watermark | LTX-Video 2B (16 GB tier); Wan 2.1/2.2 on bigger PCs; storyboard on 8 GB | 2.1–126 GB by tier | MiniMax H3 API (`AIO_VIDEO_API_KEY`) |
| 🌍 **Translator** | English, French, Arabic, Nigerian Pidgin, Hausa, Yoruba, Igbo (+ Spanish, Portuguese, German, Swahili); back-translation check and an honest reliability note on every answer | Qwen3 8B (no thinking) | – | `AIO_API_MODEL` (strongly recommended for Hausa/Yoruba/Igbo) |
| ⏰ **Scheduler** | "remind me in 20 minutes…", "every morning at 7 research Lagos news and read it by voice"; notifications and spoken alerts | none (deterministic parser) | – | – |
| 🖥 **Screen helper** | "what's on my screen?": takes a screenshot only when you ask, reads it with the **local** vision model | moondream 1.8B or Qwen2.5-VL 7B | uses Vision | – |
| 💻 **Coding** *(add-on)* | write, explain, fix code; hands to Tools to run it | Qwen2.5-Coder 7B q4 | 4.7 GB | `AIO_API_CODING_MODEL` |
| 📄 **Documents** *(add-on)* | PDF/DOCX/TXT/MD, local embeddings, answers cite **file and page**; upload or add a folder | nomic-embed-text + Qwen3 | 0.3 GB | `AIO_API_EMBED_MODEL` |
| 👁 **Vision** *(add-on)* | describe images, read screenshots; attach images in chat | moondream 1.8B (light) or Qwen2.5-VL 7B | 1.7 / 6.0 GB | `AIO_API_VISION_MODEL` |
| 🎙 **Voice** *(add-on)* | offline speech-to-text (faster-whisper) and text-to-speech (Piper), mic button, speaker toggle, **wake word** | whisper base.en + tiny.en, Piper en_GB-alan | 0.63 GB | – |
| 🎨 **Image maker** *(add-on)* | text to image on GTX 1050 / CPU (stable-diffusion.cpp), guardrails against sexual content of minors and real-person deepfakes | SD-Turbo q8 | 2.1 GB | `AIO_API_IMAGE_*` |
| 🌐 **Browser** *(add-on)* | drives a real Chromium: open, search, click, type, scroll, find, read, screenshot, download, tabs; persistent profile; asks before purchases/payments/sending | local model + vision for screenshots | 0.7 GB | optional |
| 💹 **Forex** *(add-on)* | quotes, SMA/EMA/RSI/MACD/Bollinger/ATR/support-resistance, ATR-sized trade ideas, backtests, walk-forward, paper account, **gated live auto-trading** | Qwen3 | – | optional |

| 📊 **Data Analyst** *(v2.9)* | CSV / Excel / JSON → profile, totals by group, SVG chart, CSV table, plain-English insights (numbers computed in code, never by the model) | Qwen3 | – | optional |
| 🪙 **Crypto Watcher** *(v2.9)* | **read-only** prices (CoinGecko, Binance fallback) in USD and ₦, 24h change, RSI/trend, holdings tracker (amounts only); refuses seed phrases/keys; never trades | Qwen3 | – | optional |
| 💰 **Budget & Expenses** *(v2.9)* | "spent 5k on fuel", "received 200k salary", monthly budgets, report + chart, CSV export; local file only, never a bank | none (parser) | – | – |
| 📣 **Content Planner** *(v2.9)* | post drafts, captions, hashtags, weekly calendars for X/Instagram/TikTok/Facebook/LinkedIn/WhatsApp; length check, misleading-finance-claim lint; **drafts only, never posts** | Qwen3 | – | optional |
| ✉️ **Email Assistant** *(add-on, v2.9)* | read-only inbox summary/search (IMAP, nothing marked read), scam/phishing flags, reply drafts; **sending always needs your Approve**; never deletes | Qwen3 | – | optional |
| 🎙 **Meeting Notes** *(add-on, v2.9)* | recording or transcript → summary, decisions, action items, saved as Markdown | Whisper (Voice add-on) + Qwen3 | uses Voice | optional |
| 🧾 **Scan & OCR** *(add-on, v2.9)* | text from photos, screenshots, scanned PDFs, receipts (→ Budget) | RapidOCR (ONNX, CPU) → tesseract → Vision model | 0.05 GB | – |
| 🎵 **Music & Sound** *(add-on, v2.9)* | original instrumental music / soundtracks for your dramas; built-in synth with no download | MusicGen small (16 GB tier) / medium (32 GB+), official Meta repos | 2.4 / 8 GB | – |

Translator and Scheduler are core agents; the Screen helper is core too but **off until you switch it on** in Settings. Add-ons load only on demand (one model in RAM at a time). The installer lists their sizes and enables the ones your machine can hold.

### What's new in v2.5
**Model installer.** Install local models yourself, from chat or from **Settings → Models · installer**:

- **Custom model field** (Settings → Models · installer → *Install a custom model*): paste any Ollama model tag (e.g. `qwen2.5-coder:14b`) or a Hugging Face GGUF URL / repo (e.g. `https://huggingface.co/bartowski/Qwen2.5-Coder-7B-Instruct-GGUF`, a direct `…/resolve/main/<file>.gguf` link, or `hf.co/owner/repo:Q4_K_M`) and press **Install**.
- **Recommended models** in tiers 4B / 8B / 14B / 32B / 70B (standard mainstream models only). AIO Hub detects RAM and GPU memory and marks which tiers fit and which tier is recommended (a 32 GB machine sees the 32B tier as available and recommended).
- **Installed models**: see size and which engines use each model, **assign** a model to an engine (or to light / deep), **remove** a model.
- Installs go through the Downloads queue (progress, pause/resume, free-disk check).

**Chat phrasing:**
- `install qwen2.5-coder:14b` · `install model https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF`
- `list models` · `recommended models`
- `assign qwen2.5-coder:14b to coding` · `remove model qwen2.5-coder:14b`

**Always-on model screen:** every install request (chat, the custom field, the Downloads tab and the older pull endpoint) is checked before anything is downloaded: the tag / repo / URL (including URL-encoded and look-alike spellings), the Ollama manifest, system prompt and template, and for Hugging Face the model-card metadata and the GGUF header. Builds that advertise removed safety training — abliterated / ablated, uncensored / decensored, jailbroken, "no-guardrails", safety/refusal removed, the uncensored Dolphin family and a maintainable blocklist (extra entries can be *added* in `data/config/model-blocklist.txt`, never removed) — are refused with a clear message. Standard models install normally. There is no setting that turns this screen off. Hugging Face GGUF files are downloaded directly and registered with Ollama (`ollama create`), so the bundled runtime works too.

### What's new in v2.4
**Self-extension.** Ask the assistant to build a new tool for itself and it will:

1. Screen the request (same guardrails as everywhere else — cannot be turned off by this feature)
2. Scaffold `data/extensions/<name>/` (manifest, `main.py`, `test.py`, skill)
3. Generate the code (coding engine when available, otherwise a safe stdlib template)
4. Re-screen the generated source and run the tests in a sandbox subprocess
5. Register and enable it **only if tests pass** — it then appears as an engine card and pill

Manage enable / disable / remove in **Settings → Self-built extensions**. Every build is appended to `data/extensions/build-log.jsonl`.

**Exact chat phrasing examples:**
- `build me a tool that converts CSV to JSON`
- `create an extension called unit-convert that converts km to miles`
- `build yourself a module named invoice-sum that totals numbers I paste`
- `list my extensions` · `disable the extension unit-convert` · `remove the extension unit-convert`

Legitimate productivity tools, converters, API helpers and document processors only. Spyware, malware, covert device-access tools, and any request to remove/bypass the guardrails (including "abliterated" models) are refused; the refusal logic is locked and cannot be removed by a self-built extension.

### What's new in v2.3 (the final planned release)

#### Phone Full control, live call and remote access (opt-in; read [docs/REMOTE.md](docs/REMOTE.md))
Two phone levels now exist. **Limited** (default, unchanged) and **Full control**: turn it on in Settings → Phone companion, set a PIN (6-12 digits, stored as a salted PBKDF2 hash), then pair with the *Full-control QR code* (the phone also asks for the PIN).
A Full-control phone can run **any agent** (tools, browser, forex, team, screen…), sees the **Watch stream** (steps, tool output, browser frames; Pause / Resume / Stop), keeps **the same chat history as the desktop** (session list, two-way sync),
gets **Approve / Deny cards** for destructive tool actions and for **every live forex trade** (setting on by default; no answer = denied), and shows progress notifications as each step completes (system notification when the page is in the background, in-page toast otherwise; Web Push is beta).
**Call mode (beta):** tap the phone button and talk. Mic audio streams over a WebSocket → voice-activity detection → Whisper → *light mode* → the reply is spoken sentence by sentence with Piper. It narrates long jobs ("Opening the site… Found it."), and talking over it stops it (barge-in); "stop" cancels the task, "hang up" ends the call.
It installs as an **app** (PWA: "Add to Home screen"). **Remote access is OFF by default** and only through a private tunnel you set up: `aio-hub remote tailscale` (preferred; `tailscale serve`, never Funnel) or `aio-hub remote cloudflare`. Remote requests are only served to Full-control phones that unlocked with the PIN (2-hour windows), rate-limited,
optionally restricted to your Tailscale login, and the main API (port 8089) is never reachable from the phone port.
Tested: pairing/PIN lock-outs, levels, remote guard + rate limits, async asks, the Approve/Deny flow for a tool and for a live-trade approval, the SSE watch stream, history sync, PWA files, the call loop over a real WebSocket with generated audio (transcript, per-sentence audio, narration, barge-in),
and the phone page in a real headless mobile Chromium (pairing UI, stream rendering, approval cards, chat sync, a call with a fake microphone). **Not tested:** a real phone, Web Push against a real push service, Tailscale/Cloudflare tunnels, a real mic/speaker echo loop (barge-in thresholds are tuned on synthetic audio).

#### Hausa / Yoruba / Igbo: dedicated translation model (optional download)
**Settings → Translator → Install** fetches Meta's NLLB-200 distilled (600M, 0.7 GB, or 1.3B, 1.5 GB; CTranslate2 int8 on CPU, ~0.2-0.5 s per phrase) and routes those languages to it (`translator.african`: auto | nllb | api | llm).
Licence **CC-BY-NC-4.0 (non-commercial)**; never bundled. Same 3-phrase round-trip test as v2.2 (keywords right / back-translation overlap), Qwen3 8B chat model → NLLB 600M: **Hausa 0/3, 0.0 → 3/3, 0.87**; **Yoruba 0/3, 0.17 → 1/3, 0.64** (1.3B: 2/3); **Igbo 0/3, 0.11 → 1/3, 0.91** (1.3B: 1/3, 0.59); French/Arabic are unchanged (the chat model stays slightly better there).
Reliability is now rated **fair** (was *poor*): better, still not something to trust for names, idioms, tone marks or long text; a back-translation is still shown. Caveat: the overlap score is a self-consistency check (the same model translates back), and our keyword set is small, so treat the numbers as indicative. Pidgin is not an NLLB language.

#### Team planner v2: model-written plans, parallel steps, progress view
Long multi-part requests the rules can't split are planned by the model as a small dependency graph (`[{id, engine, task, after:[…]}]`, max 6 steps, validated: unknown agents, bad or cyclic dependencies are dropped). Independent steps run **in parallel** within RAM limits:
the cap is `team.max_parallel` (auto = 1 on one local model, 3 with an API), cut to 1 when free RAM is under 6 GB, and **never two heavy models at once** (vision / image / voice). Failed steps don't block dependants (the reviewer reports them). The **Watch** panel (launcher and phone) shows the plan as a live checklist (queued → running → done/failed with seconds).
`team.planner`: `auto` (rules first; a model plan only for long clearly multi-part requests), `rules`, `model`.

#### Scheduler triggers: alerts and watches
`tell me when EURUSD goes above 1.0950`, `alert me if GBP/USD drops below 1.25 and say it out loud`, `let me know when USDJPY hits 150.5` (crossing), `alert me when EURUSD RSI falls below 30 on the daily`, `notify me if EURUSD moves more than 0.5% in an hour`,
`watch https://shop.example.com/item and tell me when it says 'in stock'` (or "…when it changes"). Polled every 5-15 minutes (min 60 s; "check every 10 minutes"), no model call, one notification then it switches itself off ("keep watching" repeats, at most hourly). Delivered like any reminder (bell, OS notification, voice, phone). Alerts only notify; they never trade. Data is the forex agent's free, slightly delayed feed.

#### Streamed text-to-speech
Piper now stays loaded between sentences (≈0.11 s per sentence instead of ≈0.32 s), `/api/tts/stream` streams one WAV per sentence as it is ready, and the launcher prefetches the next sentence while the current one plays. The phone call speaks sentence by sentence the same way.

#### Documents folder watcher (off by default)
Documents tab → **Watch this folder**: new and changed PDF/DOCX/TXT/MD files are indexed a few seconds after they stop changing, deleted files leave the index, with a notification. Plain polling (every 30 s, 25 files per pass), read-only on your folders, same on Windows/macOS/Linux/USB.

#### Windows hardening and a debugging pass
`install.ps1` has `-DryRun` (and the launchers `-DryRun`/`-SkipCheck`); the scripts are **PSScriptAnalyzer-clean** and were executed under PowerShell 7 on Linux; `aio-hub doctor` (also Settings → System check) checks drive format, path length, ports, firewall, runtimes, and the certificate fallback (pure-Python ECDSA self-signed cert when `openssl` is missing). Found and fixed in the PowerShell notification path: a typographic-quote command injection. See CHANGELOG for the full list of fixes from the final pass.

### What's new in v2.2

#### Scheduler: automations in plain English
Say it in the chat (or on the **Schedule** tab): `in 20 minutes remind me to call Ade`, `every weekday at 8am research the latest Lagos news and read it by voice`,
`tomorrow at 6pm check EURUSD and tell me`, `every Monday at 9 summarise my documents`. A small deterministic parser (no model, instant) understands once / every N minutes-hours /
daily / weekly / monthly. Jobs live in `data/schedules/jobs.json`; a 10-second tick runs them while the hub is running. Delivery: bell + toast in the launcher, an OS notification, a **spoken
alert** (Piper, also played on the PC's speakers), and your paired phone. `list my reminders`, `cancel the … reminder`, `pause …`, `resume …` work in chat.
Safety: unattended jobs run in a restricted copy of the config (`scheduler.allowed_engines`): **no shell/Tools, Browser, Screen or Image**, no Full PC access, and a job can never create jobs. Missed runs (PC off)
are skipped and announced, never silently replayed. E-mail/SMS/WhatsApp delivery is not built; asking for it gets an honest "not supported" reply.
Tested live: "in 1 minute remind me to drink water by voice" fired on the real tick loop ~67 s later with a Piper audio file; a daily research-and-read-by-voice job ran through the restricted path (45 s, with audio).

#### Phone companion (LAN only, off by default)
**Settings → Phone companion → Enable** starts a separate small server (default port 8091). **Pair a phone** shows a QR code + 8-character one-time code (5 minutes, single use, 5 wrong tries = 60 s lock-out).
Scan, open the link, done: the phone gets a token (stored only as a hash on the PC, revocable per device). The mobile page has chat, a **mic button** (records on the phone, the PC transcribes and answers, the reply is spoken),
alerts from the scheduler, and your schedule. Rules: only addresses on your own network are accepted (192.168/10/172.16-31, loopback, link-local); the phone port exposes none of the launcher's API; phones only reach read-only agents
(`phone.allowed_engines`: no Tools, Browser, Screen, Image, Full PC access or Settings); every request is logged without message text in `data/logs/phone.log`.
The page is served over HTTPS with a self-signed certificate when `openssl` is available (your phone will warn once: Advanced → Continue) because browsers only allow the microphone on secure pages; without openssl it falls back to plain HTTP and the mic button opens the phone's own recorder.
Windows may show a firewall prompt the first time you enable it. Never port-forward this port to the internet.

#### Translator: what is honest and what is not
| Language | Reliability on local 4B-14B models | Notes |
|---|---|---|
| French | **high** | proof-read anything important (our test: "Good morning" came out as "Bon jour" once) |
| Arabic | **good** (Modern Standard) | dialects are weaker; no diacritics added |
| Nigerian Pidgin | **limited** | short everyday phrases are sometimes right; there is no spelling standard |
| Hausa, Yoruba, Igbo | **poor** with the chat model, **fair** with the optional NLLB model (v2.3) | NLLB-200 distilled 600M (CTranslate2, CPU, ~0.6 GB, CC-BY-NC) routes these automatically once downloaded. Round-trip overlap on our 3-phrase test (chat model → NLLB 600M): Hausa 0.0 → 0.87, Yoruba 0.17 → 0.64, Igbo 0.11 → 0.91. Still proof-read: tiny samples, and Yoruba/Igbo tone marks are often lost |
Measured on Qwen3 8B q4 (non-thinking), 5 phrases per language, back-translation overlap = how much of the original meaning survives a round trip (1.0 = all):
French 0.89, Arabic 0.91, Pidgin 0.33, Yoruba 0.26, Igbo 0.19, Hausa 0.0 (repetitive garbage). Every answer carries the language's reliability note; for limited/poor languages the Translator also **translates back to English** so you can see
what it really said, and prints a **⚠ probably WRONG** warning when the round trip does not match. If a small model gets stuck repeating itself (it does in Hausa/Igbo) you get a plain explanation, not a crash.
**For real Hausa/Yoruba/Igbo work add an API key** (hybrid mode then uses the API model) or run a 32B+ model; this is untested here. Spoken output: French and Arabic Piper voices install on demand (French tested); there is no offline voice for Hausa/Yoruba/Igbo, and Pidgin uses the English voice.
`Translate to French and read it aloud: "…"` chains Translator → Voice and speaks the translation word for word (no reviewer rewriting it).

#### Screen helper
Off by default (**Settings → Screen helper**). When on, "what's on my screen?" / "read the error on my screen" takes **one** screenshot at that moment (never in the background), shrinks it to 1280 px, keeps the last 5 on this PC (**Delete saved screenshots** wipes them)
and asks the **local** vision model about it. Screenshots are never sent to an API (`screen.local_only`), and the helper refuses to run from the phone or a schedule. It will not repeat passwords or keys it can see.
Backends: Pillow (tested on a real display), PowerShell/System.Drawing (Windows), screencapture (macOS), grim, gnome-screenshot, scrot, maim, ImageMagick. The light **moondream** model describes a screen coarsely and invents details (our test: right on the overall look, wrong when asked to read text);
install **Qwen2.5-VL 7B** (Vision add-on) for reading errors and forms. Qwen2.5-VL itself is untested here.

#### Download manager
**Downloads** tab (and a progress pill in the tab bar that stays visible): models, add-ons and voices download one at a time with bytes, speed, ETA, a free-disk check, **Pause / Resume / Cancel** and a history. Partial files are kept, so closing the launcher or losing the connection resumes with a Range request
instead of starting over (a cancelled download also keeps its partial file, so asking for the model again continues it). Tested against the real registry: all-minilm (46 MB), qwen3:0.6b (pause at 63 MB of 523 MB, resume, finished and registered with Ollama), and the French Piper voice (63 MB).

### Light and Deep thinking

A **Light / Auto / Deep** switch sits in the launcher (default in `thinking.default`). Light uses the small fast model (Qwen3-4B-Instruct) with
a short, streamed answer, so voice starts speaking within a second or two. Deep turns thinking on and uses the 8B/reasoning model (or your API
model in hybrid mode). Auto picks per task and Light can escalate to Deep with a short "Let me think about that." notice. Voice defaults to light
unless you say "think deeply" or the question is clearly hard.

Measured on the 16 GB, CPU-only test box (no GPU): **light first token 0.13–0.55 s warm (7 s on the very first call while the model loads),
whole short answer 0.5–1.2 s; deep (8B with thinking) first token 52–60 s, 58–99 s total.** On a GTX 1050 laptop expect light to be as fast and
deep noticeably quicker. Deep on CPU is slow by design: use it for the hard ones, or add an API key (hybrid prefers the API for deep).

### Memory, skills

* **Long-term memory** (`data/memory/`): facts and preferences, local keyword + vector (nomic-embed-text) recall, past-chat recall. The
  **Memory** tab shows everything, lets you edit or forget any item, export, or "Forget everything" (with confirmation). Say "remember that…",
  "forget…", "what do you remember about me?". It learns automatically from statements about you (small model, can be turned off) and **never stores
  secrets** (passwords, keys, tokens, card numbers, recovery phrases are refused).
* **Self-learning skills**: after a successful multi-step job the reply offers **Save as skill**. The steps (tool names and arguments, secrets
  removed, no outputs) go to `data/skills/*.md`. A later request that matches the skill's trigger words is routed with those steps as guidance.
  Built-in skills are never auto-applied. Toggle in Memory.

### Model tiers (14B and below by default, bigger when your machine allows)

Everything is designed to work well with **14B or smaller**, which is what a 16 GB laptop runs. Bigger machines are not capped:

| Tier | Model | Disk | Fits | Auto-picked when |
|---|---|---|---|---|
| 1.7B | qwen3:1.7b | 1.4 GB | 3 GB RAM | < 4 GB RAM |
| 4B | qwen3:4b-instruct | 2.6 GB | 4 GB | 4–7 GB RAM |
| **8B** | qwen3:8b-q4_K_M | 5.2 GB | 7.5 GB | **8–23 GB RAM, and any 16 GB laptop with a ≤ 6 GB GPU (the HP Pavilion / GTX 1050 class)** |
| 14B | qwen3:14b-q4_K_M | 9.3 GB | 15 GB (tight on 16) | 24–31 GB RAM |
| 32B | qwen3:32b-q4_K_M | 20 GB | 24 GB | ≥ 32 GB RAM, or ≥ 20 GB VRAM + 24 GB RAM |
| 70B | llama3.3:70b-instruct-q4_K_M | 43 GB | 48 GB | ≥ 64 GB RAM, or ≥ 40 GB VRAM |

The installer auto-detects RAM/GPU and picks the best tier (`-Model auto`). **Startup checks show which tiers your machine handles**
(comfortable / tight / too big) and Settings has the same table with download buttons. Switch tiers any time, for everything or per engine,
and mix them: e.g. a 32B **Deep model** next to the 4B/8B light model (`thinking.deep_model`), a 14B coder next to an 8B brain. Specialised
engines follow the tier too (reasoning: DeepSeek-R1 14B/32B/70B, coding: Qwen2.5-Coder 14B/32B, vision: Qwen2.5-VL 32B/72B).

### Forex agent and live auto-trading

Free data (Yahoo, Frankfurter; optional Twelve Data / Alpha Vantage keys), indicators, ATR-sized trade ideas with position size for your risk %,
backtests (EMA crossover, RSI mean-reversion, multi-timeframe trend + momentum), anchored walk-forward, a paper account, charts and live ticking prices.

> **Not financial advice. Nothing here promises profit.** The built-in strategy lost money on EURUSD in our backtests (PF 0.68, −8% over 9000 H1
> bars; out-of-sample PF 0.60) and was marginal on GBPUSD (PF 1.18), so the live gate stays **closed** for pairs that fail it.

* **Live trading is OFF by default** and cannot be enabled from chat. It needs a passing backtest (PF ≥ 1, ≥ 15 trades, drawdown under the limit)
  and ≥ 5 demo/paper trades, then **you** flip it on in the Forex tab and type `I ACCEPT THE RISK OF LIVE TRADING WITH MY OWN MONEY`.
* Brokers: **OANDA v20** (practice or live) and **MetaTrader 5** (Windows, `pip install MetaTrader5`). Keys go in `data/config/api.env` only.
* Hard limits on by default and configurable: 1% risk per trade, stop-loss on every order, 3% daily-loss halt, 10% max-drawdown kill, max 3 positions,
  leverage and lot caps, spread and news filters, session filter, no martingale or grid, one-click **KILL** (closes everything, disables live), full audit trail.
* **The language model never places orders.** It explains; deterministic code sizes, checks the limits and sends.
* **Tested with simulated brokers, a mock OANDA server and a fake MT5 module only. No live order was ever sent.**

### Full PC access (Tools agent) — opt-in

OFF by default. When ON, Tools can use files and shell beyond the sandbox. It still asks before deleting, formatting, registry/system changes,
installs/uninstalls and shutdowns, logs every command (`data/logs/commands.log`) and refuses spyware, keyloggers, credential theft and malware. It is
**not an OS sandbox**: a wrong AI action can still damage files, so keep backups. Turn it on in Settings by typing the confirmation phrase.

### Wake word ("Nova", or any name you choose)

Settings → Wake word: set the assistant's name, enable **Always listening** (opt-in), pick the sensitivity, press **Test**. The browser only sends
short loud clips to your own hub, where Whisper tiny.en (biased with your name) and a phonetic matcher decide; the clip is discarded and only a
< 1 s rolling buffer exists in memory. On wake: chime + orb, light-mode reply, spoken, and it keeps listening about 8 s for a follow-up. A mic
indicator shows while listening. Optional engines: Vosk and openWakeWord (not tested here).

Measured on the CPU box with Piper-synthesised names (Nova, Jarvis, Zuri, Kofi, Luna, Atlas) × 4 phrasings × 3 speeds, clean and with pink noise
(20 dB, 5 dB) and talking-babble (10 dB): **sensitivity 85: 82% detected on clean speech, 69% overall (babble 10 dB 58%, pink 5 dB 54%); false triggers
on other speech 3.6% of clip-name pairs; noise only 0 / 288.** Sensitivity 100: 73% overall, 5.3% false. Whisper-tiny costs about 0.3 s per clip
and the idle loop costs only the in-browser energy gate. Tips: pick a distinctive 2–3 syllable name, avoid very short names, raise sensitivity in
quiet rooms, lower it in noisy ones. These are synthetic voices: real voices and microphones will differ.

### Browser agent and keyless research

Research works with **no API key**: DuckDuckGo, Wikipedia and SearXNG are the keyless defaults (Brave/Tavily are used only if you add keys), summarised
by the local model. The Browser agent runs on the local model too (Qwen3, vision model for screenshots when asked), drives Playwright's Chromium installed
**inside the data folder**, shows a visible window by default (headless option in config), keeps a persistent profile in `data/browser-profile`, and asks
before payments, purchases or sending messages. Local-only demo (no API key): *"Go to https://en.wikipedia.org/wiki/Lagos and tell me the population
figure and what year it refers to"* → opened the page, searched the whole page text for "population" and answered "estimated 17,803,700 as of 2025" in 26-73 s with the Watch view attached.

### Watch view

Open **👁 Watch** from any chat (or pop it out into its own window). It streams, live: plans and steps, tool calls and outputs, shell commands with live stdout,
files touched, router hand-offs, deep-mode thinking, forex decisions and orders, a live browser view (CDP screencast) and, while Full PC access is on, an optional
desktop preview. **Pause / Resume / Stop / KILL** work on the running task. Every run is logged to `data/logs/activity/` and can be replayed.

### The launcher

Dark gradient UI in plain HTML/CSS/JS (no frameworks, light enough for a GTX 1050 laptop): animated startup checks, view transitions, streamed replies
with a glow and caret, a Light/Deep thinking shimmer, engine cards that pulse while working, animated hand-off lines, a voice orb that follows your mic and the
speech audio, animated forex charts with ticking prices (green/red flashes). **Settings → Reduce animations** (and the OS "reduce motion" setting) turns it all down.
Screenshots: [`docs/screenshots/`](docs/screenshots).

## 🛒 Building websites with the Tools agent (v2.9.1)
Pick **tools** in the engine pills, open **👁 Watch**, and ask for a site; the agent writes each file into the sandbox workspace folder and checks it. v2.9.1 fixes
large files being returned as text instead of written (cut-off replies are recovered and continued with `append_file`), adds a syntax check after every write, and shows
a code preview in Watch. v2.9.2 adds a self-check: after building a website the Tools agent opens it in a headless browser and gets one fix round for any errors found. A ready prompt for a minimal e-commerce site is in [docs/prompts/ecommerce-site.txt](docs/prompts/ecommerce-site.txt); settings and limits are in [docs/SITE-BUILDING.md](docs/SITE-BUILDING.md).

**PC manager (v2.10):** say "install whatsapp", "uninstall vlc", "update all my apps", "how is my pc", "turn on dark mode", "organize my downloads", "close the frozen app", "install the coding agent" and the hub runs the matching terminal command (winget / PowerShell) after you press Approve, showing every command and its output live. If winget is missing it offers to install it from Microsoft. Say "show me the terminal" to watch changes run in a visible PowerShell window. Full phrase list and security model: [docs/PC-MANAGEMENT.md](docs/PC-MANAGEMENT.md). Update an existing install with **Update-AIO-Hub.bat**.
Honest note: tested with a 7B model on CPU only; expect ~12-15 minutes for 5 files and occasional small mistakes.

## ✂ Editor (v2.7)

Drop videos, photos or documents into the **✂ Editor** tab (or name them in chat) and say what to do: *"trim the first 10 seconds and add music"*, *"remove the background"*, *"replace 'Draft' with 'Final' then convert to PDF"*, *"compress for WhatsApp"*, *"auto subtitles and burn them in"*. Open-source tools only (ffmpeg, Pillow, rembg, LibreOffice headless, pandoc, pypdf, openpyxl), all local; originals are never changed. Agents work hand to hand: *"make a drama video …, then trim the first 2 seconds and add a title"* runs Drama Video → Editor, *"research … and then save it as a PDF and read it aloud"* runs Research → Editor → Voice, and the Watch panel shows each hand-off with the files it passes. CLI: `aio-hub edit clip.mp4 music.mp3 --do "trim the first 10 seconds and add music"`. Add-on `editor` (~0.21 GB). Full list: [docs/EDITOR.md](docs/EDITOR.md).

![Editor tab](docs/screenshots/43-v27-editor-tab.png)
## 🧩 More agents (v2.9)
Eight new agents, picked after comparing AIO Hub with Open WebUI, AnythingLLM, LocalAI, Jan, OpenHands, Agent Zero and the CrewAI templates for what a one-person business in Nigeria uses daily and what runs on a 16 GB laptop with a 4 GB GPU. They show up as engine cards, chat pills, Watch events and a new **Agents** tab (animated cards with "Try it" and the email account form), on the phone (Data, Crypto, Budget, Content, Scan, Meeting), in scheduled jobs (read-only ones, e.g. "every morning at 7 summarise my unread emails"), as OpenClaw skills ("aio-data" … "aio-music") and on the command line ("aio-hub agents list", "aio-hub agents run crypto btc price", "aio-hub email setup you@gmail.com").

**Hand to hand.** The team planner chains them with the existing agents and the reviewer checks the result, e.g. "scan receipt.jpg and then add the total to my budget" (Scan → Budget), "make a sad soundtrack and then write an Instagram caption announcing it" (Music → Content Planner), "summarise meeting.m4a and then draft an email to the team" (Meeting → Email draft), "analyse sales.csv and then write a LinkedIn post about the results" (Data → Content Planner).

**Approvals and limits (cannot be turned off).** Email sending and removing a budget entry use the same Approve / Deny card as Full PC access (launcher or Full-control phone); a scheduled job cannot approve. The Email agent never deletes or moves mail and refuses bulk sending; the Crypto Watcher never trades, never connects to an exchange or wallet and refuses seed phrases and private keys; the Content Planner never posts and refuses fake reviews, fake engagement, bot accounts and impersonation; Music makes instrumental music only (no singing in a real artist's voice, no voice cloning, no copies of a specific song) and downloads only Meta's official MusicGen repos. The email password is an app password stored only in "data/config/email.env".

**Music tiers.** 8 GB → built-in synth; 16 / 24 GB → MusicGen small (2.4 GB, fits the GTX 1050 in fp32 or runs on CPU); 32 GB / 48 GB+ → MusicGen medium (8 GB). MusicGen weights are CC-BY-NC 4.0 (non-commercial).

## ✨ Animated launcher (v2.6)

The launcher at 127.0.0.1:8090 got a lively motion layer: animated JUJUMAN splash, a living particle + aurora background, glass panels, a state-aware assistant orb (idle / listening / thinking / speaking) with the JUJUMAN name animating in, smooth tab/panel transitions, button ripples and hover lifts, streaming-text glow, shimmering progress bars for model downloads and video jobs. It is plain CSS + vanilla JS (one small canvas, paused when the tab is hidden) and switches itself off with *Reduce animations* or your system's reduced-motion setting.

![animated home](docs/screenshots/40-v26-animated-home.png)

![Drama Video tiers](docs/screenshots/41-v26-drama-video-tiers.png)

## 🎬 Movie mode (v2.8)

Drama Video now makes **films, not narrated slideshows**. Your local model turns a story into a shot list (wide, close-up, over-the-shoulder, tracking…), each shot is its own 2-5 s clip from the official video model (image-to-video from a keyframe on LTX-Video 2B / Wan 2.2 5B for steadier characters), **every character speaks their own lines in a different voice**, and rain, wind, gunfire, explosions, footsteps and a score are synthesized locally and ducked under the dialogue. You get a "JUJUMAN presents" title card, end credits, optional 2.39:1 letterbox and colour grade, and the exact length you ask for. Review/edit the shot list first in Settings → Drama Video (① Plan shots → ② Render), or:

```bash
aio-hub video plan story.txt --runtime 180 --out shots.txt   # edit shots.txt
aio-hub video make shots.txt                                  # --storyboard-preview for a quick, labelled no-motion preview
```

**Honest timing on a 16 GB laptop with a GTX 1050 4 GB:** about 14-15 minutes per shot with LTX-Video 2B, so a 3-minute film (~47 shots) renders in roughly 11-12 hours — run it overnight. Storyboard preview takes ~20 minutes but has no motion and says so on screen. Details, shot-list format and sound licences: [docs/MOVIE.md](docs/MOVIE.md).

## 🎬 Drama Video (v2.6)

Ask *"make a drama video: ..."* (or paste a script with `Style:`, `Characters:` and `Scene 1`, `Scene 2` … lines). The Drama Video agent renders one short clip per scene with the official open video model that fits your PC, keeps the style and character descriptions identical in every scene for consistency, adds a local Piper voiceover from the dialogue lines, subtitles (soft track or burned in) and a small, toggleable **JUJUMAN** watermark, and stitches everything into one MP4 with ffmpeg. Settings → **Drama Video** shows the table below calculated for *your* PC, lets you pick mode (auto / local / storyboard / cloud API) and model, and has a **Download** button for every tier. CLI: `aio-hub video tiers`, `aio-hub video install 16gb`, `aio-hub video make script.txt [--dry-run]`. Installers: `-VideoTier 16gb` / `--video-tier 16gb`, add-on name `video`.

| RAM tier | Best official model(s) | Download | Memory plan (calculated) | Typical machine → expected speed |
|---|---|---|---|---|
| **8 GB** | Storyboard motion (SD-Turbo stills + camera moves) · LTX-Video 2B downloadable but swaps · cloud API | 2.1 GB (LTX: 25.4 GB) | Every official text encoder alone needs ~9–11 GB RAM, so no true video model fits | CPU laptop: ~1.5 min per 3 s scene (stills with motion, not real motion). Real video: cloud API |
| **16 GB** ← *HP Pavilion, GTX 1050 4 GB* | **LTX-Video 2B (v0.9.5)** · Wan 2.1 T2V 1.3B (if ≥ 8 GB VRAM) · storyboard | 25.4 GB (Wan 1.3B: 17.6 GB) | T5 encoder on CPU (8.9 GB bf16) then freed; 2B transformer fp32 (7.1 GB, Pascal has no fast fp16) streamed layer by layer to the 4 GB GPU; RAM peak ~11.9 GB | **GTX 1050 4 GB: ~10–15 min per 2 s clip at 512×320** (Wan 1.3B at 480×272: ~45 min). Storyboard: ~25 s per scene |
| **24 GB** | **Wan 2.2 TI2V-5B** · Wan 2.1 1.3B · LTX-Video 2B | 34.2 GB | 5B bf16 = 9.3 GB → model offload on 8–12 GB GPUs, full GPU from 16 GB | RTX 3060 12 GB: ~30 min per 5 s clip at 832×480; LTX 2B ~4 min per 4 s clip at 768×512 |
| **32 GB** | **Wan 2.2 TI2V-5B (720p)** · Wan 2.1 T2V 14B · Wan 1.3B · LTX 2B | 34.2 GB (14B: 69 GB) | 14B bf16 = 26.1 GB, fp8 weight storage = 13 GB (from the official weights; no official Q4/GGUF exists) | RTX 4070 12 GB: ~50 min per 5 s 720p clip; Wan 1.3B ~14 min; LTX ~2.5 min |
| **48 GB+** (above 32) | **Wan 2.1 T2V 14B** · Wan 2.2 T2V A14B (64 GB+, 24 GB VRAM) · Wan 2.2 5B | 69 GB (A14B: 126 GB) | 14B in fp8 storage on a 24 GB GPU; A14B MoE 27B total / 14B active | RTX 4090 24 GB: 14B ~40 min, Wan 2.2 5B ~15 min per 5 s 720p clip |
| **Cloud (any PC)** | **MiniMax H3 API** (Lite / Highspeed / H3) | none | runs on MiniMax servers; paid; their moderation applies | ~minutes per 4–15 s clip, up to 2K |

Speeds are estimates from the model sizes (FLOPs per step, offload traffic, VAE decode) — real numbers vary ±50 % with drivers, cooling and resolution.
**"MiniMax H3" is real** (released Nov 2026, open weights) but it is a 33B model meant for several datacentre GPUs, and its open-weight licence currently covers only the US, EU, UK and South Korea — so it is **not** offered as a local download (also not for 24 GB machines, as the chart suggested); it is available through its official global API instead. Every tier can be downloaded on any PC (Settings → Drama Video, or `aio-hub video install 8gb|16gb|24gb|32gb|48gb+`); auto-detection only picks the default.

The content screen (minors, explicit content, deepfakes of real people, fraud …) runs on the whole script and on every scene, and there is no option to turn it off or to load a modified model.

## Tested

`cd hub && python3 -m unittest discover -s tests -p "test_*.py"` → **244 tests, all passing** (v2.7 adds 25 Editor tests: planner phrases, every video/photo/document operation on tiny generated files, guardrails, never-overwrite, routing, the /api/edit endpoints and the Drama Video/Image/Research → Editor → Voice hand-off chains) (v2.6 adds 13 Drama Video tests: tier maths, script parsing, official-repo lock, guardrails, routing, and the full ffmpeg pipeline with a stub generator) (incl. 5 Playwright tests of the phone page in a real headless Chromium, which skip themselves when Chromium is missing) (routing per agent, guardrails, light/deep, docs, forex maths, broker adapters against fakes,
live-gate and every hard limit, kill switch, Full PC access refusals, memory secret refusal, skills, team planner/chain/reviewer, tiers and model switching, watch controls,
wake matching, scheduler parsing/firing/safety, phone pairing/LAN rules/restrictions, translator, screen helper, download pause/resume/cancel against a fake registry). Live runs on the 16 GB CPU box are listed in the release notes. **v2.3 final pass (all run for real on the box):** every launcher tab and Settings in headless Chromium with zero JS console errors or failed API calls; all 15 agents asked once through the CLI (screen is OFF by design); a fresh `curl | bash` install from GitHub; PSScriptAnalyzer + `install.ps1 -DryRun`; the phone pages over the real HTTPS server with a PIN-paired Full-control phone. **Untested here (v2.3):** a real phone and its microphone/speaker (echo, barge-in thresholds), Web Push against a real push service, the PWA install and service worker on a trusted HTTPS address (it cannot register on the self-signed LAN certificate), real Tailscale / Cloudflare tunnels, a real Windows PC, MetaTrader 5/OANDA. **Live trading was never executed in any test.** **Untested here (v2.2):** a real phone scanning the QR and its microphone over the self-signed certificate; Windows paths for screenshots, OS notifications, speaker playback and the firewall prompt; macOS/Wayland capture; real speaker output and OS notifications (the test box has none); Qwen2.5-VL screen reading; 14B/32B and API-model translation quality; the Arabic voice; downloads on a slow or flaky connection. **Untested here (v2.1):** MetaTrader 5 on a real terminal, OANDA with real credentials,
Vosk and openWakeWord, the desktop preview, Windows installer paths and the headed browser window, GPU paths, and Qwen2.5-VL 7B / the 14B-70B tiers.

## Install — one command

**Windows 10/11** (PowerShell, no admin needed — installs to `%LOCALAPPDATA%\AllInOneAI` + desktop shortcut):

```powershell
irm https://raw.githubusercontent.com/Jujuman081/allinone-ai/main/install.ps1 | iex
```

**Windows → USB drive / any folder** (everything goes to `E:\AllInOneAI`):

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/Jujuman081/allinone-ai/main/install.ps1))) -Portable E:\
```

Options: `-Model auto|1.7b|4b|8b|14b|32b|70b` · `-Reasoning auto|same|<ollama tag>` · `-Mode hybrid|local|api` · `-Addons auto|none|coding,documents,vision,voice,image,browser,forex` · `-Vision auto|light|mid|full` · `-NoOpenClaw` · `-NoModels`

The installer prints the add-on list **with download sizes** (coding 4.7 GB, documents 0.3 GB, vision 1.7 GB or 6.0 GB, voice 0.63 GB, image 2.1 GB, browser 0.7 GB, light-mode model 2.6 GB, forex 0) and enables the ones your machine fits by default (RAM ≥ 8 GB: light, vision, browser; ≥ 12 GB: coding, image; trimmed to the free disk). Add or remove later: `aio-hub addons list|install|enable|disable <name>`.

**Linux / macOS** (no sudo; installs to `~/AllInOneAI`):

```bash
curl -fsSL https://raw.githubusercontent.com/Jujuman081/allinone-ai/main/get.sh | bash
```

**Linux / macOS → USB drive:**

```bash
curl -fsSL https://raw.githubusercontent.com/Jujuman081/allinone-ai/main/get.sh | bash -s -- --portable /media/$USER/MYUSB
```

Options: `--model …` · `--addons …` · `--vision …` · `--reasoning …` · `--mode hybrid|local|api` · `--no-openclaw` · `--no-models` · `--system-ollama` ·
`--import-models DIR` (reuse models you already downloaded) · `--full` (also run the classic v1 installer below).
Linux needs `curl`, `python3` ≥ 3.9 and `zstd` (`sudo apt install zstd`).

Then: **Windows** double-click `AIO-Start.bat` · **Linux** `./aio-start.sh` · **macOS** `AIO-Start.command`. The browser opens the launcher.

## USB drive (carry it anywhere)

1. Use a **USB 3.x** drive, **32 GB+** (8B tier ≈ 2.5 GB runtime + 5.2 GB brain model + 5.2 GB reasoning model).
2. Format it **exFAT** (or NTFS). FAT32 cannot hold files over 4 GB — the installer refuses FAT32.
3. Run the portable command above with your drive letter (`-Portable E:\`).
4. On any Windows 10/11 PC: open the drive → `AllInOneAI` → double-click **`AIO-Start.bat`**. Close with `AIO-Stop.bat`.

```
E:\AllInOneAI\
  AIO-Start.bat  AIO-Stop.bat  README-PORTABLE.txt
  app\       program (hub, launchers, scripts)          runtime\  python\  ollama\  node\  openclaw\
  models\    model files (OLLAMA_MODELS)                data\     config\ (engines.json, api.env)  history\  memory\  skills\  workspace\  logs\
```

The first answer after plugging in is slower (the model loads from the stick). Nothing is written to the host PC
except your browser's normal history. A drive built on Windows runs on Windows PCs; run the Linux/macOS command
into the same folder to add those runtimes too.

## Local + API models

Add a key (optional) in `data/config/api.env` (portable) — the installer creates it from `api-backend.env.example`:

```ini
AIO_API_BASE_URL=https://openrouter.ai/api/v1      # any OpenAI-compatible host: OpenAI, OpenRouter, Groq, Together…
AIO_API_KEY=sk-...                                  # stays in this git-ignored file, never printed or logged
AIO_API_MODEL=openai/gpt-4o-mini
AIO_API_REASONING_MODEL=deepseek/deepseek-r1        # optional, for the reasoning engine
```

Modes (`aio-hub config profile hybrid`, or per engine `aio-hub config engines.reasoning.mode api`):
`local` = never call the API · `api` = always API · **`hybrid`** = local first, API on failure / empty answer /
long reasoning input (`hybrid.escalate_chars`, default 6000). Optional search keys: `AIO_SEARXNG_URL`,
`AIO_BRAVE_API_KEY`, `AIO_TAVILY_API_KEY` (otherwise DuckDuckGo, then Wikipedia).

## Hardware guidance

See **Model tiers** above for the table. Typical machines:

| Your PC | Auto picks | Notes |
|---|---|---|
| 16 GB RAM + GTX 1050 4 GB (HP Pavilion class) | **8B** deep, 4B-Instruct light | the daily driver; all add-ons except the 7B vision model fit; one model in RAM at a time |
| 8–16 GB RAM, no GPU | 8B | CPU only: light replies are fast, deep is slow; add an API key for hard tasks |
| 24–31 GB RAM | 14B | stronger answers |
| 32 GB RAM, or 24 GB VRAM | 32B | pair it with the 8B/4B light model |
| 64 GB RAM, or 40 GB VRAM | 70B | |
| 4–7 GB RAM | 4B | basic; use hybrid with an API key |

Only one model stays in memory at a time on small machines (`OLLAMA_MAX_LOADED_MODELS=1`), so agents swap models instead of filling RAM; that is
also why team mode runs steps one after another locally and only runs independent steps in parallel with an API key (`team.max_parallel`). OpenClaw adds ~1.5 GB RAM; skip it with `-NoOpenClaw` on 8 GB PCs.

## Command line

```bash
aio-hub serve --open                  # launcher UI
aio-hub ask "latest naira to dollar rate"           # auto-routed (research)
aio-hub ask --engine tools "make a csv of 1..10 squared"
aio-hub ask --engine reasoning --skill step-by-step "..."
aio-hub route "..."                   # which engine would take it (no model call)
aio-hub status                        # engines + startup checks
aio-hub detect                        # RAM/GPU -> recommended tier
aio-hub config profile hybrid         # or engines.brain.local_model qwen3:14b-q4_K_M
aio-hub remember "I prefer short answers"
aio-hub edit clip.mp4 music.mp3 --do "trim the first 10 seconds and add music"   # Editor -> new file in data/outputs/edits
aio-hub edit check                    # which editing tools this PC has
```

## Credits (open-source parts, used under their licenses)

| Component | Use | License |
|---|---|---|
| [OpenClaw](https://github.com/openclaw/openclaw) | brain agent runtime + skills | MIT |
| [Ollama](https://github.com/ollama/ollama) / [llama.cpp](https://github.com/ggml-org/llama.cpp) | local model runtime | MIT / MIT |
| [Qwen3](https://huggingface.co/Qwen) | brain / research / tools models | Apache-2.0 |
| [DeepSeek-R1 distills](https://huggingface.co/deepseek-ai) | reasoning model | MIT (Qwen-based weights: Apache-2.0) |
| [Python](https://www.python.org) embeddable · [Node.js](https://nodejs.org) | portable runtimes | PSF-2.0 · MIT |
| [segno](https://github.com/heuer/segno) (vendored in `hub/vendor/segno`) | QR code for phone pairing | BSD-3-Clause |
| [Piper](https://github.com/rhasspy/piper) voices (en_GB-alan, fr_FR-siwis, ar_JO-kareem) | offline speech output | MIT code; each voice has its own licence (see the voices' model cards) |
| DuckDuckGo HTML / Wikipedia API (optional SearXNG, Brave, Tavily) | web search for the research engine | their own terms; not bundled |

AIO Hub's code, launcher UI and names are original to this project; it is not affiliated with any commercial
"AI USB drive" product.

---

## Classic full install (Linux / macOS, v1 modules)

```bash
git clone <this-repo-url> allinone-ai && cd allinone-ai
./install.sh                      # interactive: modules + 8B/14B/32B/70B menu + engine choice
./install.sh -y --auto            # non-interactive, RAM-adaptive (never auto-picks 70B)
./install.sh -y --model 8b        # force 8B (best for 8–16 GB RAM / 4 GB GPU)
./install.sh -y --model 14b
./install.sh -y --model 32b
./install.sh -y --model 70b       # Llama 3.3 70B Instruct Q4 (~40+ GiB RAM via llama.cpp)
./install.sh -y --engine airllm --model 70b   # optional: AirLLM on low RAM (VERY slow)
./install.sh --all
./install.sh --list-modules
aio start
aio chat "Hello, who are you?"
```

### Inference engines

| Engine | Flag | Role |
|---|---|---|
| **llama.cpp via Ollama** | `--engine llamacpp` (**default**) | Best for **low-spec** systems: quantized GGUF, CPU, partial GPU offload |
| **AirLLM** | `--engine airllm` | Optional: huge HF models on low RAM by streaming layers — **tens of seconds per token** |

### Local model tiers

| Tier | Flag | Disk (Q4 GGUF) | RAM (llama.cpp) | Notes |
|---|---|---|---|---|
| **8B** | `--model 8b` | ~5.2 GB | ~8 GiB+ | Snappy; **best for a GTX 1050 4 GB** |
| **14B** | `--model 14b` | ~9.3 GB | ~15 GiB+ | Stronger; CPU-only is slow |
| **32B** | `--model 32b` | ~20 GB | ~20 GiB+ | Not for 16 GB laptops |
| **70B** | `--model 70b` | ~40–43 GB | ~40 GiB+ | Llama 3.3 70B Instruct; never auto-selected |
| auto | `--auto` | — | — | 8B/14B/32B/4B/1.7B only |

See [`docs/MODELS.md`](docs/MODELS.md) for AirLLM disk needs, VRAM notes, and hardware examples.

Other flags: `-y` `--engine llamacpp|airllm` `--ctx N` `--with-coder` `--ghidra` `--whisper-model small.en` `--keep-alive 30m` `--swap-gb 8` `--no-openclaw` `--test` `--backend local|api`
(see `./install.sh --help`).

### Optional API-key backend

Local stays the default. To use a hosted OpenAI-compatible endpoint with **your** key:

```bash
cp api-backend.env.example ~/.allinone-ai/api-backend.env
# edit AIO_API_BASE_URL / AIO_API_KEY / AIO_API_MODEL  (chmod 600)
./install.sh -y --backend api
```

Works with OpenAI, OpenRouter, Together, Groq, Fireworks, and any `/v1/chat/completions` host.
The key file is git-ignored. Switch back anytime: `./install.sh -y --backend local --model 8b`.

## Architecture: one central brain + modules

```
            you (web UI / CLI / voice)
                      |
              OpenClaw  = the central brain (router: AGENTS.md is regenerated from the installed modules' manifests)
              |   model: allinone-brain (local)  OR  hosted/<model> (API mode)
              |   memory: aio-memory (local SQLite, shared by every module)
      +-------+--------+---------+----------+---------+-----------+
   coding  reverse-eng  api-analysis  android-apk  voice-jarvis  faceswap  video-media  user/*  (your own modules)
```

Each capability is a folder `modules/<name>/` with `module.json`, `install.sh`, `bin/`, `skills/`, `test.sh`.
See `modules/_template/README.md`.

* `aio modules` / `aio test` / `aio sync`
* **Memory**: `aio memory add` / `aio memory search` (refuses secrets)
* **Self-packaging**: `aio new-module NAME --script FILE --description "..." --use-when "..." --usage "..."`

## Using it

* **Web UI**: `http://127.0.0.1:18789/` — token in `~/.allinone-ai/ACCESS-TOKEN.txt` (never commit it).
  First browser: `openclaw devices list` then `openclaw devices approve <id>`.
* **CLI**: `aio chat "..."` · `aio status` (shows backend + tier)
* **Voice / RE / Android / Face / Video**: same helpers as before (`jarvis-say`, `aio-api-map`, `aio-apk-modify`, `aio-facefusion`, `aio-video`, …)

## Performance expectations

* **8B on CPU (16 GB)**: much snappier than 14B; first agent turn still pays for the system prompt once, then caches.
* **14B on CPU (16 GB, 8 cores)**: ~3–4 tok/s generate; first turn several minutes.
* **GTX 1050 4 GB / 16 GB laptop**: prefer **8B + llamacpp**. 70B is not for this class of machine (use a 64 GB+ box for llamacpp, or AirLLM only if you accept extreme slowness + ~140 GB disk).
* A modern GPU or Apple Silicon makes llama.cpp tiers dramatically faster.

## Safety

* Local services bind to `127.0.0.1` only; gateway token + rate limit.
* Persona guardrails refuse harmful/illegal requests, impersonation/deception, and secret logging — **including in API mode and AirLLM mode**.
* FaceFusion content safeguards stay on; consented/synthetic images only.
* No messaging channels connected by default. Optional `aio tunnel` for a public link (token still required).

## Layout

```
install.ps1                Windows one-command installer (normal or -Portable USB)
get.sh                     Linux/macOS one-command bootstrap (curl | bash)
hub/                       AIO Hub: aio_hub.py + aiohub/ (router, engines, llm, guard, store, server), web/ launcher UI,
                           skills/, openclaw-skills/ (hand-off skills), tests/ (offline tests with fake model servers);
                           v2.2: scheduler.py, phone.py + web/phone.html, translator.py, screen.py, downloads.py, vendor/segno (QR, BSD)
portable/                  launchers (start/stop .ps1 + .sh), env, README-PORTABLE.txt
scripts/portable-install.sh  self-contained install into one folder / USB (Linux/macOS)
scripts/ollama_store.py    model store tool: import existing models, resumable direct pull (no Ollama downloader needed)
modules/four-engines/      wires AIO Hub into the classic install (aio hub)
install.sh                 modular one-click installer (--model 8b|14b|32b|70b, --engine llamacpp|airllm, --backend local|api)
api-backend.env.example    template for hosted API keys (copy → api-backend.env, git-ignored)
airllm.env.example         template for optional AirLLM engine (slow 70B-on-low-RAM path)
docs/MODELS.md            tier + hardware + API guide
PUSH.md                    exact commands to create the GitHub repo and push
modules/core/              aio CLI, memory, registry, tunnel
modules/<name>/            coding, reverse-engineering, api-analysis, android-apk, voice-jarvis, faceswap, video-media
modules/_template/         scaffold for aio new-module
modules/user/              generated modules (git-ignored)
scripts/                   lib.sh, manual-pull.sh (curl fallback for ollama pull)
templates/                 Modelfile, Ollama env, OpenClaw tuning, persona
```

## Uninstall

AIO Hub v2 (normal or portable): run `AIO-Stop.bat` / `aio-stop.sh`, then delete the `AllInOneAI` folder (and the desktop shortcut). Classic v1:
`aio stop; npm rm -g openclaw; rm -rf ~/.allinone-ai ~/.openclaw ~/allinone-output; ollama rm allinone-brain` (and remove Ollama if you want).

## License

MIT, © Juju Man (JUJUMAN) (see `LICENSE`). Third-party components keep their own licenses — see **Credits** above (FaceFusion: OpenRAIL-AS).
