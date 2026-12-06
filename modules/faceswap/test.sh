#!/usr/bin/env bash
# faceswap test: CLI present + FaceFusion imports (does not run a swap; see README for the sample swap)
set -e
AIO_HOME="${AIO_HOME:-$HOME/.allinone-ai}"; . "$AIO_HOME/bin/aio-env"
"$AIO_TOOLS/facefusion-venv/bin/python" "$AIO_TOOLS/facefusion/facefusion.py" --version | grep -qi facefusion
test -x "$AIO_HOME/bin/aio-facefusion"
echo "faceswap ok"
