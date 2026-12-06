#!/usr/bin/env bash
# voice test: synthesize a phrase then transcribe it back
set -e
export PATH="$HOME/.local/bin:$PATH"; T=$(mktemp -d)
W=$(jarvis-say "Systems are online" "$T/t.wav"); [ -s "$W" ]
jarvis-listen "$W" | grep -qi "online"
echo "voice-jarvis ok"
