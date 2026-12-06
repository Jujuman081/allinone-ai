#!/usr/bin/env bash
# core module: helper CLIs (allinone/aio, aio-memory, aio-registry, aio-tunnel) + memory store dir
set -euo pipefail
. "$AIO_REPO/scripts/lib.sh"
install_bins "$AIO_REPO/modules/core"
ln -sf "$AIO_HOME/bin/allinone" "$HOME/.local/bin/aio"
mkdir -p "$AIO_HOME/memory" "$AIO_HOME/logs"
env_set AIO_REPO "$AIO_REPO"
env_set AIO_USER_MODULES "$AIO_REPO/modules/user"
