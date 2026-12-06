#!/usr/bin/env bash
set -euo pipefail
. "$AIO_REPO/scripts/lib.sh"
[ -d "$AIO_TOOLS/facefusion" ] || git clone --depth 1 https://github.com/facefusion/facefusion "$AIO_TOOLS/facefusion"
[ -d "$AIO_TOOLS/facefusion-venv" ] || python3 -m venv "$AIO_TOOLS/facefusion-venv"
( cd "$AIO_TOOLS/facefusion" && VIRTUAL_ENV="$AIO_TOOLS/facefusion-venv" PATH="$AIO_TOOLS/facefusion-venv/bin:$PATH" python install.py default --skip-conda )
echo "FaceFusion downloads its swap models on first run. Review its license (OpenRAIL-AS). Safeguards are never patched out."
install_bins "$AIO_REPO/modules/faceswap"
