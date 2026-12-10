#!/usr/bin/env bash
. "$(dirname "${BASH_SOURCE[0]}")/env.sh"
for n in hub openclaw ollama; do f="$AIO_ROOT/data/run/$n.pid"
  if [ -f "$f" ]; then p=$(cat "$f"); kill "$p" 2>/dev/null && echo "stopped $n"; pkill -P "$p" 2>/dev/null; rm -f "$f"; fi; done
