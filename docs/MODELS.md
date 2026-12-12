# Model tiers & inference engines

## Engines

| Engine | Flag | When to use | Speed on low-spec |
|---|---|---|---|
| **llama.cpp via Ollama** | `--engine llamacpp` (**DEFAULT**) | Everyday use, quantized GGUF, CPU, partial GPU offload | Best choice for low-spec |
| **AirLLM** | `--engine airllm` | Optional: run **very large** HF models (e.g. 70B) on machines that cannot hold them in RAM | **Very slow** (often tens of seconds per token) — only if you accept that |

llama.cpp (through Ollama) stays the default because it is what makes 8B/14B usable on laptops. AirLLM is opt-in layer streaming from disk; it does **not** replace llama.cpp for normal work.

```bash
./install.sh -y --engine llamacpp --model 8b     # default path
./install.sh -y --engine airllm --model 70b      # optional huge-model path
```

AirLLM config: copy `airllm.env.example` → `~/.allinone-ai/airllm.env`. Gated HF repos need `HF_TOKEN`. First AirLLM run downloads/splits the full HF checkpoint (70B bf16/fp16 is on the order of **~140 GB** disk) — far more disk than the Q4 GGUF.

## Local tiers

| Tier | llama.cpp / Ollama tag | Disk (GGUF Q4) | System RAM (llama.cpp) | Flag |
|---|---|---|---|---|
| **8B** | `qwen3:8b-q4_K_M` | ~5.2 GB | **~8 GiB+** | `--model 8b` |
| **14B** | `qwen3:14b-q4_K_M` | ~9.3 GB | **~15 GiB+** | `--model 14b` |
| **32B** | `qwen3:32b-q4_K_M` | ~20 GB | **~20 GiB+** | `--model 32b` |
| **70B** | `llama3.3:70b-instruct-q4_K_M` | ~40–43 GB | **~40 GiB+** | `--model 70b` |

Auto (`--auto`, or `-y` with no `--model`) picks among 8B/14B/32B/4B/1.7B by RAM — **never auto-selects 70B** (you must opt in).

Interactive install shows `[1] 8B / [2] 14B / [3] 32B / [4] 70B / [A] auto`, then an engine menu (llamacpp vs AirLLM).

### Hardware examples

* **HP Pavilion 16 GB + GTX 1050 4 GB**: use **8B + llamacpp**. 14B may limp along; **32B/70B are not realistic** on this laptop. AirLLM+70B would “run” but at tens of seconds per token and needs ~140 GB disk for the HF weights.
* **16 GB RAM, CPU only**: 8B snappy; 14B usable but slow.
* **32 GB+ / 16+ GB VRAM**: 32B via llamacpp is fine.
* **64 GB+ RAM (or big GPU)**: 70B Q4 via llamacpp is the sane path. Prefer that over AirLLM when you have the RAM.

## API-key backend (optional)

Still available and independent of the local engine:

```bash
cp api-backend.env.example ~/.allinone-ai/api-backend.env
./install.sh -y --backend api
```

Cannot combine `--backend api` with `--engine airllm`. Guardrails stay ON in every mode.


## Drama Video models (v2.6)

Official upstream repos only: `Lightricks/LTX-Video-0.9.5`, `Wan-AI/Wan2.1-T2V-1.3B-Diffusers`, `Wan-AI/Wan2.2-TI2V-5B-Diffusers`, `Wan-AI/Wan2.1-T2V-14B-Diffusers`, `Wan-AI/Wan2.2-T2V-A14B-Diffusers` (the Wan 2.1 models reuse the bf16 umT5 text encoder from the Wan 2.2 repo, saving ~11 GB). No third-party quantisations, no modified or safety-removed variants.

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


## Movie mode (v2.8): per-shot render estimates
Movie mode renders one clip per shot (a 3-minute film is ~47 shots). LTX-Video 2B and Wan 2.2 TI2V-5B use their official image-to-video pipelines (LTXImageToVideoPipeline / WanImageToVideoPipeline, same repos as above, no extra download besides the SD-Turbo image add-on for keyframes). Wan 2.1 is text-to-video only.

| Machine | Model | Per shot | 3-minute film |
|---|---|---|---|
| 16 GB + GTX 1050 4 GB (sequential offload, fp32, 512×320, 2 s clip) | LTX-Video 2B | ~14-15 min | ~11-12 h |
| 16 GB + GTX 1050 4 GB | Wan 2.1 1.3B | ~46 min | ~36 h (not practical) |
| any | Storyboard preview (no motion) | ~25-90 s | ~20-70 min |

Planner estimates from the FLOP model in hub/aiohub/videogen.py, not measured runs. Character voices: Piper (en_GB-alan, en_US-ryan, en_GB-northern_english_male, en_US-amy, en_US-lessac), ~63 MB each. Sound: synthesized, no downloads.
