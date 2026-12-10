#!/usr/bin/env bash
# AIO Hub one-command install for Linux/macOS:
#   curl -fsSL https://raw.githubusercontent.com/Jujuman081/allinone-ai/main/get.sh | bash
#   curl -fsSL https://raw.githubusercontent.com/Jujuman081/allinone-ai/main/get.sh | bash -s -- --portable /media/$USER/USB
# Default target: ~/AllInOneAI (no sudo needed). Any flag of scripts/portable-install.sh is passed through
# (--model, --reasoning, --profile, --no-openclaw, --no-models, --system-ollama).
# --full additionally runs the classic install.sh (all v1 modules: coding, RE, voice, video ...) with --auto.
set -euo pipefail
REPO="https://github.com/Jujuman081/allinone-ai"; BRANCH="${AIO_BRANCH:-main}"
DIR="$HOME/AllInOneAI"; FULL=0; ARGS=()
while [ $# -gt 0 ]; do case "$1" in
  --portable|--dir) DIR="$2"; shift;; --full) FULL=1;; *) ARGS+=("$1");; esac; shift; done
[ "$(basename "$DIR")" = AllInOneAI ] || DIR="${DIR%/}/AllInOneAI"
SRC=$(mktemp -d); trap 'rm -rf "$SRC"' EXIT
curl -fsSL "$REPO/archive/refs/heads/$BRANCH.tar.gz" | tar xz -C "$SRC" --strip-components=1
bash "$SRC/scripts/portable-install.sh" --dir "$DIR" "${ARGS[@]}"
if [ "$FULL" = 1 ]; then git clone --depth 1 -b "$BRANCH" "$REPO" "$HOME/allinone-ai" 2>/dev/null || git -C "$HOME/allinone-ai" pull --ff-only
  bash "$HOME/allinone-ai/install.sh" -y --auto; fi
