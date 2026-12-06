#!/usr/bin/env bash
set -e
export PATH="$HOME/.local/bin:$PATH"
jadx --version >/dev/null; apktool --version >/dev/null; objdump --version >/dev/null; file --version >/dev/null
command -v r2 >/dev/null && r2 -v >/dev/null; command -v binwalk >/dev/null
echo "reverse-engineering ok"
