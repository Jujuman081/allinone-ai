#!/usr/bin/env bash
set -euo pipefail
. "$AIO_REPO/scripts/lib.sh"
mkdir -p "$AIO_TOOLS"
if ! have jadx && [ ! -x "$AIO_TOOLS/jadx/bin/jadx" ]; then
  V=$(gh_latest skylot/jadx); curl -fsSL -o /tmp/jadx.zip "https://github.com/skylot/jadx/releases/download/$V/jadx-${V#v}.zip"
  mkdir -p "$AIO_TOOLS/jadx" && unzip -qo /tmp/jadx.zip -d "$AIO_TOOLS/jadx" && rm /tmp/jadx.zip
fi
[ -x "$AIO_TOOLS/jadx/bin/jadx" ] && ln -sf "$AIO_TOOLS/jadx/bin/jadx" "$HOME/.local/bin/jadx"
if ! have apktool; then
  V=$(gh_latest iBotPeaches/Apktool); curl -fsSL -o "$AIO_TOOLS/apktool.jar" "https://github.com/iBotPeaches/Apktool/releases/download/$V/apktool_${V#v}.jar"
  printf '#!/bin/sh\nexec java -Xmx1g -jar "%s/apktool.jar" "$@"\n' "$AIO_TOOLS" > "$HOME/.local/bin/apktool"; chmod +x "$HOME/.local/bin/apktool"
fi
if ! have r2 && [ "$OS" = Linux ] && have dpkg && [ "$ARCH" = x86_64 ]; then
  V=$(gh_latest radareorg/radare2); curl -fsSL -o /tmp/r2.deb "https://github.com/radareorg/radare2/releases/download/$V/radare2_${V}_amd64.deb" && $SUDO dpkg -i /tmp/r2.deb; rm -f /tmp/r2.deb
elif ! have r2; then warn "radare2: install manually from https://github.com/radareorg/radare2/releases"; fi
if [ "${AIO_GHIDRA:-0}" = 1 ] && [ ! -d "$AIO_TOOLS/ghidra" ]; then
  say "Ghidra (headless)"
  URL=$(curl -fsSL https://api.github.com/repos/NationalSecurityAgency/ghidra/releases/latest | python3 -c "import json,sys;print([a['browser_download_url'] for a in json.load(sys.stdin)['assets'] if a['name'].endswith('.zip')][0])")
  curl -fsSL -o /tmp/ghidra.zip "$URL" && mkdir -p "$AIO_TOOLS/ghidra" && unzip -qo /tmp/ghidra.zip -d "$AIO_TOOLS/ghidra" && rm /tmp/ghidra.zip
  G=$(ls -d "$AIO_TOOLS"/ghidra/ghidra_* | head -1); ln -sf "$G/support/analyzeHeadless" "$HOME/.local/bin/ghidra-headless"
fi
