# Model tiers & backends

## Local tiers (default)

| Tier | Ollama tag | Disk (approx) | System RAM | GPU VRAM notes | Flag |
|---|---|---|---|---|---|
| **8B** | `qwen3:8b-q4_K_M` | ~5.2 GB | **~8 GiB+** | Fits a **4 GB** card (GTX 1050 etc.) well; snappy | `--model 8b` |
| **14B** | `qwen3:14b-q4_K_M` | ~9.3 GB | **~15 GiB+** | Needs ~9 GB VRAM or CPU+GPU split; OK on 16 GB RAM with swap | `--model 14b` |
| **32B** | `qwen3:32b-q4_K_M` | ~20 GB | **~20 GiB+** (32 GB recommended) | 16+ GB VRAM ideal; will thrash on 16 GB RAM | `--model 32b` |

Auto (`--auto`, or `-y` with no `--model`) also falls back to `qwen3:4b` / `qwen3:1.7b` on tiny machines.

Interactive install (no flags) shows a short menu of 8B / 14B / 32B with a recommendation for the current machine.

### Hardware examples

* **HP Pavilion 16 GB RAM + GTX 1050 4 GB**: prefer **8B** for smooth replies. 14B will run (partial offload to the 4 GB GPU + system RAM) but will not feel snappy. 32B is not realistic.
* **16 GB RAM, CPU only**: 14B works (~3–4 tok/s); 8B is much more responsive.
* **32 GB+ RAM or 16+ GB VRAM**: 32B is usable.

Coder alternate (`--with-coder`): Qwen2.5-Coder **7B** on small tiers / low RAM, **14B** otherwise. Only one large model fits in RAM at a time.

## API-key backend (optional)

Off by default. Enables a hosted OpenAI-compatible endpoint instead of local Ollama:

```bash
cp api-backend.env.example ~/.allinone-ai/api-backend.env
# edit: AIO_API_BASE_URL, AIO_API_KEY, AIO_API_MODEL
chmod 600 ~/.allinone-ai/api-backend.env
./install.sh -y --backend api
```

Env vars `AIO_API_*` / `OPENAI_API_KEY` also work. Switch back with `./install.sh -y --backend local --model 8b`.

**Safety:** the agent persona (SOUL / AGENTS) keeps the same guardrails in API mode — refuse harmful/illegal requests, no secrets in memory, no spyware. A hosted key does not remove those rules.
