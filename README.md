# All-in-One AI ("JARVIS")

One free, self-hosted assistant that can **code**, **reverse-engineer files**, **talk**, **write drama/video scripts**,
**assemble videos**, **swap faces (optional, consented images only)** and **solve general problems**.

**Default = fully local** (stock open-weight model on your machine via Ollama). An optional **API-key backend** can
point at any OpenAI-compatible host (OpenAI, OpenRouter, Together, Groq, …) using *your* key. Guardrails stay on
in both modes.

Built from existing open-source parts, wired together by one installer:

| Part | What it does | Source |
|---|---|---|
| [Ollama](https://ollama.com) | runs the local model | official installer |
| Qwen3 + Llama 3.3 70B | the "brain": **8B / 14B / 32B / 70B** (user-selectable) | Ollama library (llama.cpp) |
| [OpenClaw](https://github.com/openclaw/openclaw) | agent runtime, web UI, skills | npm `openclaw` |
| jadx, apktool, radare2, binwalk, binutils | reverse engineering (CLI) | official releases / distro |
| Piper + faster-whisper | local text-to-speech (British male) and speech-to-text | pip |
| [FaceFusion](https://github.com/facefusion/facefusion) *(optional)* | face swap, CPU, safeguards on | official repo |
| Ghidra headless *(optional)* | deeper RE | official release |
| Flutter + Android SDK/NDK + JDK 17 *(optional)* | build release APKs | official downloads |
| smali/baksmali, APKEditor, bundletool, zipalign, apksigner, adb *(optional)* | open/modify/merge/sign/debug APKs | official releases |
| Qwen2.5-Coder *(optional)* | alternate code model (7B or 14B by tier) | Ollama library |

## One-click install (Linux / macOS)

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

`aio stop; npm rm -g openclaw; rm -rf ~/.allinone-ai ~/.openclaw ~/allinone-output; ollama rm allinone-brain` (and remove Ollama if you want).

## License

MIT (see `LICENSE`; fill in the copyright holder). Third-party components keep their own licenses (FaceFusion: OpenRAIL-AS).
