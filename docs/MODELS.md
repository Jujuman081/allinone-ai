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
