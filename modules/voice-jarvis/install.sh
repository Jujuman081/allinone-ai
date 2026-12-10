#!/usr/bin/env bash
set -euo pipefail
. "$AIO_REPO/scripts/lib.sh"
WM="${AIO_WHISPER_MODEL:-base.en}"
[ -d "$AIO_TOOLS/voice-venv" ] || python3 -m venv "$AIO_TOOLS/voice-venv"
"$AIO_TOOLS/voice-venv/bin/pip" install -q --upgrade pip
"$AIO_TOOLS/voice-venv/bin/pip" install -q piper-tts faster-whisper "av<16"
mkdir -p "$AIO_TOOLS/piper-voices"; B=https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_GB/alan/medium
for f in en_GB-alan-medium.onnx en_GB-alan-medium.onnx.json; do [ -s "$AIO_TOOLS/piper-voices/$f" ] || curl -fsSL -o "$AIO_TOOLS/piper-voices/$f" "$B/$f"; done
"$AIO_TOOLS/voice-venv/bin/python" -c "from faster_whisper import WhisperModel; WhisperModel('$WM',device='cpu',compute_type='int8')" || warn "STT model prefetch failed (retries on first use)"
env_set AIO_WHISPER_MODEL "$WM"
install_bins "$AIO_REPO/modules/voice-jarvis"
