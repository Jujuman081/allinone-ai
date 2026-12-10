# Sourced by start.sh / stop.sh / aio-shell: sets everything to live inside the portable root.
AIO_APP="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export AIO_ROOT="$(cd "$AIO_APP/.." && pwd)"   # always the folder this copy lives in (USB letter may change)
export AIO_PORTABLE=1
export OLLAMA_MODELS="$AIO_ROOT/models"
export OLLAMA_HOST="127.0.0.1:${AIO_OLLAMA_PORT:-11435}"
export OLLAMA_MAX_LOADED_MODELS=1 OLLAMA_NUM_PARALLEL=1 OLLAMA_KEEP_ALIVE="${OLLAMA_KEEP_ALIVE:-20m}"
export OPENCLAW_STATE_DIR="$AIO_ROOT/data/openclaw"
export AIO_GATEWAY_PORT="${AIO_GATEWAY_PORT:-18790}" AIO_HUB_PORT="${AIO_HUB_PORT:-8090}"
export OLLAMA_API_KEY=ollama-local
for d in "$AIO_ROOT/runtime/ollama/bin" "$AIO_ROOT/runtime/ollama" "$AIO_ROOT/runtime/node/bin" "$AIO_ROOT/runtime/openclaw/bin" "$AIO_APP/bin"; do
  [ -d "$d" ] && PATH="$d:$PATH"; done
export PATH
mkdir -p "$AIO_ROOT/data/logs" "$AIO_ROOT/data/run"
