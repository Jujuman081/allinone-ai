#!/usr/bin/env bash
# AIO Hub one-command install for Linux/macOS:
#   curl -fsSL https://raw.githubusercontent.com/Jujuman081/allinone-ai/main/get.sh | bash
#   curl -fsSL https://raw.githubusercontent.com/Jujuman081/allinone-ai/main/get.sh | bash -s -- --portable /media/$USER/USB
# Default target: ~/AllInOneAI (no sudo needed). Any flag of scripts/portable-install.sh is passed through
# (--model, --reasoning, --profile, --no-openclaw, --no-models, --system-ollama).
# --full additionally runs the classic install.sh (all v1 modules: coding, RE, voice, video ...) with --auto.
set -euo pipefail
printf '\n\033[1;35m  +----------------------------------------------------+\033[0m\n  |  \033[1mAIO Hub v2.4\033[0m  local + API AI assistant, 15+ agents  |\n  |  Built by  \033[1;36mJ U J U M A N\033[0m   (MIT licence)            |\n\033[1;35m  +----------------------------------------------------+\033[0m\n\n'
printf '  options: --model auto|1.7b|4b|8b|14b|32b|70b  --addons auto|none|coding,documents,vision,voice,image,browser,forex  --vision auto|light|mid|full\n\n'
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
