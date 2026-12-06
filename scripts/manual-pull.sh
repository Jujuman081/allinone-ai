#!/bin/bash
# Fallback model download for networks where `ollama pull` fails (e.g. "redirect target not allowed ... non-public"
# because DNS/egress proxies return private IPs). Downloads manifest + blobs straight from registry.ollama.ai with curl
# and drops them into Ollama's model store. Usage: manual-pull.sh qwen3 14b-q4_K_M
set -euo pipefail
NAME=${1:-qwen3}; TAG=${2:-14b-q4_K_M}
if [ -n "${OLLAMA_MODELS:-}" ]; then D=$OLLAMA_MODELS
elif [ -d /usr/share/ollama/.ollama/models ] && [ ! -d "$HOME/.ollama/models" ] && pgrep -u ollama -x ollama >/dev/null 2>&1; then D=/usr/share/ollama/.ollama/models
else D=$HOME/.ollama/models; fi
mkdir -p "$D/blobs" "$D/manifests/registry.ollama.ai/library/$NAME"
M=$(mktemp); curl -fsSL -H "Accept: application/vnd.docker.distribution.manifest.v2+json" "https://registry.ollama.ai/v2/library/$NAME/manifests/$TAG" -o "$M"
for dg in $(python3 -c "import json;m=json.load(open('$M'));print(' '.join([m['config']['digest']]+[l['digest'] for l in m['layers']]))"); do
  f="$D/blobs/${dg/:/-}"
  if [ -s "$f" ]; then echo "have $dg"; else echo "fetch $dg"; curl -fL --retry 20 --retry-delay 3 -C - -o "$f.part" "https://registry.ollama.ai/v2/library/$NAME/blobs/$dg" && mv "$f.part" "$f"; fi
done
cp "$M" "$D/manifests/registry.ollama.ai/library/$NAME/$TAG"; rm -f "$M"; echo "done: $NAME:$TAG"
