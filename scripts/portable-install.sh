#!/usr/bin/env bash
# Self-contained install of AIO Hub (4 engines) into ONE folder - a USB drive or any directory.
# Runtime (Ollama, optional Node+OpenClaw), models, memory, skills and chat history all stay inside it.
# Usage: portable-install.sh --dir /media/USB [--model auto|1.7b|4b|8b|14b|32b|70b] [--addons auto|none|coding,documents,vision,voice,image,browser,forex,light,video,editor] [--video-tier auto|8gb|16gb|24gb|32gb|48gb+] [--vision auto|light|mid|full] [--reasoning auto|same|none|TAG]
#          [--profile hybrid|local|api] [--no-openclaw] [--no-models] [--import-models OLLAMA_STORE] [--system-ollama]
set -euo pipefail
REPO_URL="${AIO_REPO_URL:-https://github.com/Jujuman081/allinone-ai}"; BRANCH="${AIO_BRANCH:-main}"
NODE_VERSION="${AIO_NODE_VERSION:-v24.22.3}"
ADDONS=auto; VISION=auto; ROOT=""; MODEL=auto; REASONING=auto; PROFILE=hybrid; OPENCLAW=1; MODELS=1; IMPORT=""; SYSOLL=0
while [ $# -gt 0 ]; do case "$1" in
  --dir|--portable) ROOT="$2"; shift;; --model) MODEL="$2"; shift;; --reasoning) REASONING="$2"; shift;;
  --profile|--mode) PROFILE="$2"; shift;; --no-openclaw) OPENCLAW=0;; --no-models) MODELS=0;;
  --addons) ADDONS="$2"; shift;; --vision) VISION="$2"; shift;; --video-tier) export AIO_VIDEO_TIER="$2"; shift;; --import-models) IMPORT="$2"; shift;; --system-ollama) SYSOLL=1;;
  -h|--help) sed -n '2,6p' "$0"; exit 0;; *) echo "unknown flag $1"; exit 2;; esac; shift; done
[ -n "$ROOT" ] || { echo "need --dir"; exit 2; }
brand() {
  printf '\n\033[1;35m  +----------------------------------------------------+\033[0m\n'
  printf '\033[1;35m  |\033[0m  \033[1mAIO Hub v2.3\033[0m  local + API AI assistant, 15 agents  \033[1;35m|\033[0m\n'
  printf '\033[1;35m  |\033[0m  Built by  \033[1;36mJ U J U M A N\033[0m   (MIT licence)            \033[1;35m|\033[0m\n'
  printf '\033[1;35m  +----------------------------------------------------+\033[0m\n\n'
}
brand
say() { printf '\n\033[1m== %s ==\033[0m\n' "$*"; }
die() { printf '\033[31merror:\033[0m %s\n' "$*" >&2; exit 1; }
command -v curl >/dev/null || die "curl is required"
PY=$(command -v python3 || true); [ -n "$PY" ] || die "python3 (3.9+) is required"
"$PY" -c 'import sys;sys.exit(0 if sys.version_info>=(3,9) else 1)' || die "python3 must be 3.9 or newer"
case "$PROFILE" in hybrid|local|api) ;; *) die "--profile must be hybrid, local or api";; esac
mkdir -p "$ROOT"; ROOT=$(cd "$ROOT" && pwd)
# a FAT32 stick cannot hold files >4 GB (every 8B model is ~5 GB)
FS=$(df -PT "$ROOT" 2>/dev/null | awk 'NR==2{print $2}' || true)
case "$FS" in vfat|msdos|fat32) [ "$MODELS" = 1 ] && die "$ROOT is FAT32 - files over 4 GB won't fit. Reformat the drive as exFAT (or NTFS) first.";; esac
OS=$(uname -s); ARCH=$(uname -m)
say "AIO Hub portable install -> $ROOT ($OS/$ARCH)"
mkdir -p "$ROOT"/{runtime,models,data/{config,history,memory,skills,workspace,logs,run}}

# ---- app ----
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." 2>/dev/null && pwd || true)"
if [ -n "$SRC" ] && [ -f "$SRC/hub/aio_hub.py" ]; then echo "app: from $SRC"
else SRC=$(mktemp -d); curl -fsSL "$REPO_URL/archive/refs/heads/$BRANCH.tar.gz" | tar xz -C "$SRC" --strip-components=1; echo "app: downloaded $BRANCH"; fi
if [ "$SRC" != "$ROOT/app" ]; then rm -rf "$ROOT/app.new"; mkdir -p "$ROOT/app.new"
  cp -r "$SRC"/{hub,portable,scripts,bin,LICENSE,README.md,api-backend.env.example} "$ROOT/app.new/"
  find "$ROOT/app.new" -name __pycache__ -prune -exec rm -rf {} +
  rm -rf "$ROOT/app"; mv "$ROOT/app.new" "$ROOT/app"; fi
chmod +x "$ROOT/app/bin/aio-hub" "$ROOT/app/portable/"*.sh "$ROOT/app/scripts/"*.sh 2>/dev/null || true
HUB() { AIO_ROOT="$ROOT" "$PY" "$ROOT/app/hub/aio_hub.py" "$@"; }

# ---- hardware -> tier ----
DET=$(HUB detect --json); echo "detected: $DET"
jget() { "$PY" -c "import json,sys;print(json.loads(sys.argv[1])[sys.argv[2]])" "$DET" "$1"; }
[ "$MODEL" = auto ] && MODEL=$(jget tier)
TAG=$("$PY" -c "import sys;sys.path.insert(0,'$ROOT/app/hub');from aiohub.detect import TIERS;t=sys.argv[1];print(TIERS[t][0] if t in TIERS else t)" "$MODEL")
case "$REASONING" in auto) RTAG=$(jget reasoning_model);; same|none) RTAG="$TAG";; *) RTAG="$REASONING";; esac
echo "brain/research/tools model: $TAG   reasoning model: $RTAG   profile: $PROFILE"

# ---- Ollama runtime (llama.cpp inside) ----
if [ "$SYSOLL" = 1 ]; then command -v ollama >/dev/null || die "--system-ollama but no ollama on PATH"; OLLBIN=$(command -v ollama)
elif [ -x "$ROOT/runtime/ollama/bin/ollama" ] || [ -x "$ROOT/runtime/ollama/ollama" ]; then
  OLLBIN="$ROOT/runtime/ollama/bin/ollama"; [ -x "$OLLBIN" ] || OLLBIN="$ROOT/runtime/ollama/ollama"; echo "ollama: already bundled"
else
  say "Downloading Ollama runtime"
  B="https://github.com/ollama/ollama/releases/latest/download"; mkdir -p "$ROOT/runtime/ollama"
  if [ "$OS" = Darwin ]; then curl -fL --retry 5 "$B/ollama-darwin.tgz" | tar xz -C "$ROOT/runtime/ollama"
  else
    A=amd64; [ "$ARCH" = aarch64 ] || [ "$ARCH" = arm64 ] && A=arm64
    command -v zstd >/dev/null || die "zstd is needed to unpack Ollama (sudo apt install zstd), or pass --system-ollama"
    curl -fL --retry 5 "$B/ollama-linux-$A.tar.zst" | zstd -d | tar x -C "$ROOT/runtime/ollama"
  fi
  OLLBIN="$ROOT/runtime/ollama/bin/ollama"; [ -x "$OLLBIN" ] || OLLBIN="$ROOT/runtime/ollama/ollama"
fi
[ -x "$OLLBIN" ] || die "Ollama runtime not found after download"

# ---- Node + OpenClaw (the brain's agent runtime) ----
if [ "$OPENCLAW" = 1 ]; then
  say "Node.js $NODE_VERSION + OpenClaw"
  if [ ! -x "$ROOT/runtime/node/bin/node" ]; then
    case "$OS/$ARCH" in Linux/x86_64) N=linux-x64;; Linux/aarch64) N=linux-arm64;; Darwin/arm64) N=darwin-arm64;; *) N=darwin-x64;; esac
    mkdir -p "$ROOT/runtime/node"
    curl -fL --retry 5 "https://nodejs.org/dist/$NODE_VERSION/node-$NODE_VERSION-$N.tar.gz" | tar xz -C "$ROOT/runtime/node" --strip-components=1
  fi
  if [ ! -x "$ROOT/runtime/openclaw/bin/openclaw" ]; then
    PATH="$ROOT/runtime/node/bin:$PATH" npm install -g openclaw@latest --prefix "$ROOT/runtime/openclaw" --no-fund --no-audit --loglevel=error \
      || { echo "warn: OpenClaw install failed - the brain will use its model directly"; OPENCLAW=0; }
  fi
fi

# ---- config ----
say "Config"
for e in brain research tools; do HUB config engines.$e.local_model "$TAG" >/dev/null; done
HUB config engines.reasoning.local_model "$RTAG" >/dev/null
HUB config profile "$PROFILE" >/dev/null
HUB config local.base_url "http://127.0.0.1:${AIO_OLLAMA_PORT:-11435}" >/dev/null
[ -f "$ROOT/data/config/api.env" ] || { cp "$ROOT/app/api-backend.env.example" "$ROOT/data/config/api.env"; chmod 600 "$ROOT/data/config/api.env"; }
echo "config: $ROOT/data/config/engines.json   API keys (optional): $ROOT/data/config/api.env"

# ---- temporary model server (for pulls + OpenClaw onboarding) ----
( . "$ROOT/app/portable/env.sh"; curl -s -m 2 "http://$OLLAMA_HOST/api/version" >/dev/null ) || {
  ( . "$ROOT/app/portable/env.sh"; exec "$OLLBIN" serve >"$ROOT/data/logs/install-ollama.log" 2>&1 ) & TMPOLL=$!
  for i in $(seq 1 30); do curl -s -m 2 "http://127.0.0.1:${AIO_OLLAMA_PORT:-11435}/api/version" >/dev/null && break; sleep 1; done; }
trap '[ -n "${TMPOLL:-}" ] && kill $TMPOLL 2>/dev/null' EXIT

# ---- models ----
if [ "$MODELS" = 1 ] && [ "$PROFILE" != api ]; then
  say "Models"
  STORE="$ROOT/models"; WANT="$TAG"; [ "$RTAG" != "$TAG" ] && WANT="$TAG $RTAG"
  [ -z "$IMPORT" ] && for c in "$HOME/.ollama/models" /usr/share/ollama/.ollama/models; do [ -d "$c/manifests" ] && IMPORT="$c" && break; done
  for m in $WANT; do
    "$PY" "$ROOT/app/scripts/ollama_store.py" has "$STORE" "$m" && { echo "  $m: present"; continue; }
    [ -n "$IMPORT" ] && "$PY" "$ROOT/app/scripts/ollama_store.py" import "$IMPORT" "$STORE" "$m" && continue
    ( . "$ROOT/app/portable/env.sh"; "$OLLBIN" pull "$m" ) || "$PY" "$ROOT/app/scripts/ollama_store.py" pull "$STORE" "$m"
  done
fi

# ---- optional add-on agents (sizes shown; defaults are picked for this machine) ----
if [ "$ADDONS" != none ] && [ "$MODELS" = 1 ]; then
  say "Add-on agents (optional)"
  HUB addons list --vision "$VISION" || true
  NAMES="$ADDONS"; [ "$ADDONS" = auto ] || NAMES=$(echo "$ADDONS" | tr ',' ' ')
  ( . "$ROOT/app/portable/env.sh"; HUB addons install $NAMES --vision "$VISION" ) || echo "warn: some add-ons failed - retry with: aio-hub addons install <name>"
fi

# ---- launchers ----
cat > "$ROOT/aio-start.sh" <<'L'
#!/usr/bin/env bash
exec bash "$(cd "$(dirname "$0")" && pwd)/app/portable/start.sh" "$@"
L
cat > "$ROOT/aio-stop.sh" <<'L'
#!/usr/bin/env bash
exec bash "$(cd "$(dirname "$0")" && pwd)/app/portable/stop.sh" "$@"
L
cp "$ROOT/aio-start.sh" "$ROOT/AIO-Start.command"
chmod +x "$ROOT/aio-start.sh" "$ROOT/aio-stop.sh" "$ROOT/AIO-Start.command"
cp "$ROOT/app/portable/README-PORTABLE.txt" "$ROOT/" 2>/dev/null || true

# ---- OpenClaw wiring (needs the model server up for onboarding checks) ----
if [ "$OPENCLAW" = 1 ] && [ -x "$ROOT/runtime/openclaw/bin/openclaw" ]; then
  say "Wiring OpenClaw to the hub"
  ( . "$ROOT/app/portable/env.sh"; HUB setup-openclaw ) || echo "warn: OpenClaw setup incomplete - run: aio-hub setup-openclaw"
fi
say "Done"
echo "Start:  $ROOT/aio-start.sh   (macOS: double-click AIO-Start.command; Windows: AIO-Start.bat after a Windows install)"
echo "Stop:   $ROOT/aio-stop.sh"
