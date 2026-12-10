#!/usr/bin/env bash
# Classic (non-portable) install: AIO Hub uses the system Ollama on :11434 and ~/.allinone-ai as its root.
set -euo pipefail
. "$AIO_REPO/scripts/lib.sh"
ln -sf "$AIO_REPO/bin/aio-hub" "$HOME/.local/bin/aio-hub"
[ -f "$AIO_HOME/env.sh" ] && . "$AIO_HOME/env.sh"
BACKEND="${AIO_BACKEND:-local}"; MODEL="${AIO_BASE_MODEL:-}"
export AIO_ROOT="$AIO_HOME"
H() { python3 "$AIO_REPO/hub/aio_hub.py" "$@" >/dev/null; }
H config local.base_url "http://127.0.0.1:11434"
if [ "$BACKEND" = api ]; then H config profile api; else H config profile hybrid; fi
if [ -n "${MODEL:-}" ]; then for e in brain research tools; do H config engines.$e.local_model "$MODEL"; done; fi
# reasoning model: DeepSeek-R1 distill sized to RAM unless AIO_REASONING_MODEL is set ("same" = reuse the brain model with thinking on)
R="${AIO_REASONING_MODEL:-$(python3 "$AIO_REPO/hub/aio_hub.py" detect --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["reasoning_model"])')}"
[ "$R" = same ] && R="${MODEL:-qwen3:8b-q4_K_M}"
H config engines.reasoning.local_model "$R"
if [ "$BACKEND" = local ] && command -v ollama >/dev/null && ! ollama list 2>/dev/null | grep -q "^${R}"; then
  ollama pull "$R" || bash "$AIO_REPO/scripts/manual-pull.sh" "${R%%:*}" "${R#*:}" || warn "could not pull $R (reasoning engine will fall back to API/hybrid)"
fi
if command -v openclaw >/dev/null; then
  for s in "$AIO_REPO"/hub/openclaw-skills/*/; do n=$(basename "$s"); mkdir -p "$HOME/.openclaw/workspace/skills/$n"; cp "$s/SKILL.md" "$HOME/.openclaw/workspace/skills/$n/"; done
fi
echo "aio-hub ready: aio-hub serve --open   (or: aio hub)"
