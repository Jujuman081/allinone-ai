# All-in-One AI — AIO Hub v2 (four engines, local + API, USB-portable)

**One assistant, four cooperating engines, one launcher.** Runs on your own PC with local models, uses an
OpenAI-compatible API model when you add a key, and can live entirely on a **USB drive** you plug into any
Windows 10/11 PC (Linux/macOS too). Free and open source (MIT). Guardrails always on.

| Engine | What it does | Default local model (8B tier) | With an API key |
|---|---|---|---|
| 🧠 **Brain** (router) | chats, plans, remembers; picks the engine for each task; runs on **OpenClaw** when installed | Qwen3 8B (Q4_K_M) | your `AIO_API_MODEL` |
| 🔎 **Research** | web search → reads pages → sourced summary with [1] [2] citations | Qwen3 8B | your `AIO_API_MODEL` |
| 🛠 **Tools** | files, shell (PowerShell/bash) and Python inside a sandboxed workspace folder | Qwen3 8B | your `AIO_API_MODEL` |
| 🧮 **Reasoning** | maths, logic, careful multi-step decisions; thinking shown separately | DeepSeek-R1 8B distill (`deepseek-r1:8b`) | `AIO_API_REASONING_MODEL` |

| Feature | Details |
|---|---|
| **Routing + hand-offs** | Fast rules pick the engine; ambiguous tasks are classified by the brain model. Any engine can reply `HANDOFF <engine>: <task>` and the hub passes it on (max 2 hops). OpenClaw gets `aio-research` / `aio-tools` / `aio-reasoning` skills so it can call the other engines itself. |
| **Local + API together** | Per engine `mode`: `local`, `api` or **`hybrid`** (default): local first, falls back to the API if the local model fails or is missing, and escalates long reasoning jobs to the API. No key = fully local. |
| **Portable / USB** | Runtime (Ollama/llama.cpp, portable Python, Node + OpenClaw), models, memory, skills, chat history and settings all stay in one folder. Double-click `AIO-Start.bat` on another PC — nothing to install. |
| **Launcher** | Dark desktop-style web UI at `http://127.0.0.1:8090/`: chat history sidebar, skills, engine picker, engine cards and startup checks (Python, Node.js, Ollama, models, OpenClaw, API key, RAM, GPU, disk). |
| **One-command install** | Windows PowerShell one-liner or Linux/macOS `curl | bash`; detects RAM + GPU and picks the model tier. |
| **Memory + skills** | `remember that …` saves facts (refuses secrets). Skills are small Markdown files in `data/skills/`. |
| **Safety** | Refuses spyware/stalkerware, credential theft, malware, fraud, weapons, CSAM — in every engine and in API mode. Binds to 127.0.0.1 only, per-install token, keys never logged or returned (redaction). |
| **OpenAI-compatible endpoint** | `POST /v1/chat/completions` with model `aio-auto`, `aio-research`, … so other apps can use the hub. |

## Install — one command

**Windows 10/11** (PowerShell, no admin needed — installs to `%LOCALAPPDATA%\AllInOneAI` + desktop shortcut):

```powershell
irm https://raw.githubusercontent.com/Jujuman081/allinone-ai/main/install.ps1 | iex
```

**Windows → USB drive / any folder** (everything goes to `E:\AllInOneAI`):

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/Jujuman081/allinone-ai/main/install.ps1))) -Portable E:\
```

Options: `-Model auto|1.7b|4b|8b|14b|32b` · `-Reasoning auto|same|<ollama tag>` · `-Mode hybrid|local|api` · `-NoOpenClaw` · `-NoModels`

**Linux / macOS** (no sudo; installs to `~/AllInOneAI`):

```bash
curl -fsSL https://raw.githubusercontent.com/Jujuman081/allinone-ai/main/get.sh | bash
```

**Linux / macOS → USB drive:**

```bash
curl -fsSL https://raw.githubusercontent.com/Jujuman081/allinone-ai/main/get.sh | bash -s -- --portable /media/$USER/MYUSB
```

Options: `--model …` · `--reasoning …` · `--mode hybrid|local|api` · `--no-openclaw` · `--no-models` · `--system-ollama` ·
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

| Your PC | Tier picked by `auto` | Notes |
|---|---|---|
| 16 GB RAM + GTX 1050 4 GB (e.g. HP Pavilion) | **8B** + DeepSeek-R1 8B | the daily driver; partial GPU offload, ~5–10 tok/s |
| 8–16 GB RAM, no GPU | 8B | CPU only: usable, first reply slower |
| 24–31 GB RAM | 14B | stronger answers |
| 32 GB+ RAM or 12 GB+ VRAM | 32B | |
| 4–7 GB RAM | 4B + DeepSeek-R1 1.5B | basic; add an API key for hard tasks (hybrid) |

Only one model is kept in memory at a time on small machines (`OLLAMA_MAX_LOADED_MODELS=1`), so the brain and the
reasoning model swap instead of both filling RAM. OpenClaw adds ~1.5 GB RAM; skip it with `-NoOpenClaw` on 8 GB PCs.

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
```

## Credits (open-source parts, used under their licenses)

| Component | Use | License |
|---|---|---|
| [OpenClaw](https://github.com/openclaw/openclaw) | brain agent runtime + skills | MIT |
| [Ollama](https://github.com/ollama/ollama) / [llama.cpp](https://github.com/ggml-org/llama.cpp) | local model runtime | MIT / MIT |
| [Qwen3](https://huggingface.co/Qwen) | brain / research / tools models | Apache-2.0 |
| [DeepSeek-R1 distills](https://huggingface.co/deepseek-ai) | reasoning model | MIT (Qwen-based weights: Apache-2.0) |
| [Python](https://www.python.org) embeddable · [Node.js](https://nodejs.org) | portable runtimes | PSF-2.0 · MIT |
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
                           skills/, openclaw-skills/ (hand-off skills), tests/ (offline tests with fake model servers)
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

MIT, © Juju Man (see `LICENSE`). Third-party components keep their own licenses — see **Credits** above (FaceFusion: OpenRAIL-AS).
