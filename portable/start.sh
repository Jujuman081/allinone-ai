#!/usr/bin/env bash
# Portable launcher (Linux/macOS): local model server + OpenClaw gateway (if installed) + AIO Hub UI.
set -u
. "$(dirname "${BASH_SOURCE[0]}")/env.sh"
RUN="$AIO_ROOT/data/run"; LOG="$AIO_ROOT/data/logs"
up() { curl -s -m 2 -o /dev/null "$1"; }
spawn() { # name cmd...
  local n=$1; shift
  if [ -f "$RUN/$n.pid" ] && kill -0 "$(cat "$RUN/$n.pid")" 2>/dev/null; then echo "  $n already running"; return; fi
  ( setsid nohup "$@" >"$LOG/$n.log" 2>&1 </dev/null & echo $! >"$RUN/$n.pid" )
  echo "  started $n"
}
echo "AIO Hub portable - root: $AIO_ROOT"
if command -v ollama >/dev/null; then
  up "http://$OLLAMA_HOST/api/version" || spawn ollama ollama serve
  for i in $(seq 1 30); do up "http://$OLLAMA_HOST/api/version" && break; sleep 1; done
else echo "  (no local runtime found - API mode only)"; fi
if command -v openclaw >/dev/null && [ -f "$OPENCLAW_STATE_DIR/openclaw.json" ]; then
  spawn openclaw openclaw gateway run --bind loopback --port "$AIO_GATEWAY_PORT"
fi
PY="$(command -v python3 || command -v python)"
[ -x "$AIO_ROOT/runtime/python/bin/python3" ] && PY="$AIO_ROOT/runtime/python/bin/python3"
spawn hub "$PY" "$AIO_APP/hub/aio_hub.py" serve --port "$AIO_HUB_PORT"
for i in $(seq 1 20); do up "http://127.0.0.1:$AIO_HUB_PORT/health" && break; sleep 0.5; done
URL="http://127.0.0.1:$AIO_HUB_PORT/"
echo "Open: $URL   (stop with: $AIO_ROOT/aio-stop.sh)"
[ "${AIO_NO_BROWSER:-0}" = 1 ] || { command -v xdg-open >/dev/null && xdg-open "$URL" >/dev/null 2>&1 & } || { command -v open >/dev/null && open "$URL"; } || true
