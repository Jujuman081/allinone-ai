# Push this repo to YOUR GitHub (do not run until your account is connected)

The installer is ready; nothing has been pushed yet. After your GitHub account / `gh` auth is available:

```bash
cd /workspace/allinone-ai   # or wherever you cloned/copied it

# 1) Create a new public repo under your account (pick a name you like):
gh repo create allinone-ai --public --source=. --remote=origin --description "Fully local all-in-one AI assistant (OpenClaw + Ollama). MIT."

# 2) If origin already exists, just push:
git push -u origin main

# Optional: add topics on github.com — open-source, ollama, openclaw, local-ai, jarvis
```

Fill in the copyright holder in `LICENSE` before or right after the first push.

**Do not commit:** `api-backend.env`, `ACCESS-TOKEN*`, `*.key`, keystores, model blobs, logs (already in `.gitignore`).

Installers after clone support `--model 8b|14b|32b|70b` and `--engine llamacpp|airllm` (llamacpp default).
Do not commit `airllm.env`, `api-backend.env`, or `airllm-venv/`.
