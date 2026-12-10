#!/usr/bin/env bash
# All-in-One AI - modular one-click installer (Linux & macOS).
# Core = llama.cpp via Ollama (default engine) + selectable 8B/14B/32B/70B + OpenClaw (central brain) + memory + modules.
# Optional --engine airllm streams huge HF models (e.g. 70B) on low RAM — very slow. Optional --backend api uses a hosted key.
# Optional --backend api talks to a hosted OpenAI-compatible endpoint with YOUR key (local remains the default).
# Capabilities are modules under modules/<name>/ (see modules/_template/README.md). Local mode binds to 127.0.0.1;
# no accounts required for local. Re-running is safe (idempotent). Guardrails stay ON.
#
# Usage: ./install.sh [flags]
#   -y, --yes               non-interactive
#   --modules a,b,c         install only these modules (+ their dependencies); core is always installed
#   --all                   install every built-in module (includes heavy ones: faceswap, android-apk)
#   --list-modules          show available modules and exit
#   --model 8b|14b|32b|70b|TAG  force a local tier or a raw Ollama tag (e.g. qwen3:4b-instruct)
#   --auto                  RAM-adaptive model pick (default when -y and no --model); never auto-picks 70B
#   --engine llamacpp|airllm  inference engine (default: llamacpp = Ollama/llama.cpp, best for low-spec)
#   --backend local|api     local engine (default) or hosted OpenAI-compatible API
#   --ctx N                 override context tokens (default by tier: 12288 / 16384)
#   --with-coder            also pull Qwen2.5-Coder as alternate code model
#   --ghidra                (reverse-engineering) also install Ghidra headless (~600 MB)
#   --whisper-model NAME    (voice-jarvis) STT model, default base.en (small.en = more accurate)
#   --keep-alive DUR        how long Ollama keeps the model in RAM (default 30m)
#   --swap-gb N             (Linux) create an N GB swapfile as a safety net (default 0; 8 is sensible on 16 GB)
#   --no-openclaw           only Ollama + model + helper CLIs (local backend only)
#   --test                  run every installed module's self-test at the end
#   (legacy aliases: --no-re --no-voice --with-facefusion --with-android --with-ghidra)
#   -h, --help
# Default modules (no flag): coding, reverse-engineering, api-analysis, voice-jarvis, video-media.
# Heavy opt-ins: faceswap (FaceFusion), android-apk (Flutter+SDK ~6 GB).
#
# Local tiers (Q4_K_M GGUF via Ollama / llama.cpp by default):
#   8B  -> qwen3:8b-q4_K_M              (~5.2 GB disk,  ~8 GiB RAM / fits 4 GB VRAM GPUs like GTX 1050 best)
#   14B -> qwen3:14b-q4_K_M             (~9.3 GB disk, ~15 GiB RAM)
#   32B -> qwen3:32b-q4_K_M             (~20 GB disk,  ~20+ GiB RAM; not for 16 GB machines)
#   70B -> llama3.3:70b-instruct-q4_K_M (~40–43 GB disk, ~40+ GiB RAM via llama.cpp; NOT for 16 GB laptops)
# Engines:
#   llamacpp (DEFAULT) = Ollama wrapping llama.cpp — best for low-spec / quantized GGUF / partial GPU offload
#   airllm   (OPTIONAL) = HuggingFace layer streaming — for 70B on low RAM; VERY slow (tens of sec/token)
# Auto also falls back to qwen3:4b-instruct / qwen3:1.7b on very small machines (never auto-selects 70B).
set -euo pipefail

export AIO_REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export AIO_HOME="${AIO_HOME:-$HOME/.allinone-ai}"
export AIO_TOOLS="${AIO_TOOLS:-$AIO_HOME/tools}"
export AIO_OUT="${AIO_OUT:-$HOME/allinone-output}"
GATEWAY_PORT="${AIO_GATEWAY_PORT:-18789}"
# shellcheck source=scripts/lib.sh
. "$AIO_REPO/scripts/lib.sh"
YES=0; MODEL=""; MODEL_FLAG=""; CTX=""; DO_OPENCLAW=1; DO_CODER=0; DO_TEST=0; MODULES_ARG=""; ALL=0
export AIO_WHISPER_MODEL="${AIO_WHISPER_MODEL:-base.en}"; KEEP_ALIVE="30m"; SWAP_GB=0; export AIO_GHIDRA="${AIO_GHIDRA:-0}"
EXCLUDE=""; EXTRA=""; BACKEND="local"; ENGINE="llamacpp"; AUTO=0; LIST=0; ENGINE_FLAG=0

while [ $# -gt 0 ]; do case "$1" in
  -y|--yes) YES=1;; --model) MODEL_FLAG="$2"; shift;; --ctx) CTX="$2"; shift;;
  --modules) MODULES_ARG="$2"; shift;; --all) ALL=1;; --list-modules) LIST=1;;
  --auto) AUTO=1;; --backend) BACKEND="$2"; shift;; --engine) ENGINE="$2"; ENGINE_FLAG=1; shift;;
  --no-openclaw) DO_OPENCLAW=0;; --with-coder) DO_CODER=1;; --test) DO_TEST=1;;
  --ghidra|--with-ghidra) AIO_GHIDRA=1;;
  --no-re) EXCLUDE="$EXCLUDE reverse-engineering api-analysis";; --no-voice) EXCLUDE="$EXCLUDE voice-jarvis";;
  --with-facefusion) EXTRA="$EXTRA,faceswap";; --with-android) EXTRA="$EXTRA,android-apk";;
  --whisper-model) AIO_WHISPER_MODEL="$2"; shift;; --keep-alive) KEEP_ALIVE="$2"; shift;; --swap-gb) SWAP_GB="$2"; shift;;
  -h|--help) awk 'NR>1 && /^#/{print; next} NR>1{exit}' "$0"; exit 0;;
  *) echo "unknown flag: $1"; exit 2;; esac; shift; done
export AIO_WHISPER_MODEL AIO_GHIDRA

case "$BACKEND" in local|api) ;; *) die "--backend must be local or api (got: $BACKEND)";; esac
case "$ENGINE" in llamacpp|llama.cpp|ollama) ENGINE=llamacpp;; airllm|AirLLM) ENGINE=airllm;; *) die "--engine must be llamacpp or airllm (got: $ENGINE)";; esac
[ "$BACKEND" = api ] && [ "$DO_OPENCLAW" = 0 ] && die "--backend api requires OpenClaw (omit --no-openclaw)"
[ "$BACKEND" = api ] && [ "$ENGINE" = airllm ] && die "--backend api cannot be combined with --engine airllm"
[ "$ENGINE" = airllm ] && [ "$DO_OPENCLAW" = 0 ] && die "--engine airllm requires OpenClaw"

have python3 || die "python3 is required"
SUDO=""; [ "$(id -u)" -ne 0 ] && have sudo && SUDO="sudo"; export SUDO
OS="$(uname -s)"; ARCH="$(uname -m)"; export OS ARCH
case "$OS" in Linux|Darwin) ;; *) die "Linux or macOS only (got $OS)";; esac

# ---- module selection (from manifests) ----
ALLMODS=(); while IFS= read -r _l; do ALLMODS+=("$_l"); done < <(python3 - "$AIO_REPO/modules" <<'PY'
import json,glob,os,sys
for d in sorted(glob.glob(os.path.join(sys.argv[1],"*","module.json"))):
    n=os.path.basename(os.path.dirname(d))
    if n.startswith("_") or n in("user","core"): continue
    m=json.load(open(d)); print(f"{m['name']}|{int(m.get('default',False))}|{int(m.get('heavy',False))}|{m.get('description','')}")
PY
)
if [ "$LIST" = 1 ]; then printf 'core (always)\n'; for l in "${ALLMODS[@]}"; do IFS='|' read -r n d h ds <<<"$l"; printf '%-20s %s%s  %s\n' "$n" "$([ "$d" = 1 ] && echo '[default] ')" "$([ "$h" = 1 ] && echo '[heavy]')" "$ds"; done; exit 0; fi
WANT=""
if [ "$ALL" = 1 ]; then for l in "${ALLMODS[@]}"; do WANT="$WANT ${l%%|*}"; done
elif [ -n "$MODULES_ARG" ]; then WANT="${MODULES_ARG//,/ }"
else for l in "${ALLMODS[@]}"; do IFS='|' read -r n d h ds <<<"$l"; [ "$d" = 1 ] && WANT="$WANT $n"; done; fi
WANT="$WANT ${EXTRA//,/ }"
for x in $EXCLUDE; do WANT=" $WANT "; WANT="${WANT// $x / }"; done
# dependency closure + order (topological), validated against manifests
ORDER=$(python3 - "$AIO_REPO/modules" $WANT <<'PY'
import json,glob,os,sys
base=sys.argv[1]; want=sys.argv[2:]; man={}
for d in glob.glob(os.path.join(base,"*","module.json")):
    m=json.load(open(d)); man[m["name"]]=m
out=[]; seen=set()
def visit(n,stack=()):
    if n=="core" or n in seen: return
    if n not in man: sys.exit(f"unknown module: {n}")
    if n in stack: sys.exit(f"dependency cycle at {n}")
    for d in man[n].get("depends",[]): visit(d,stack+(n,))
    seen.add(n); out.append(n)
for n in want: visit(n)
print(" ".join(out))
PY
) || die "module selection failed"

# ---- RAM ----
if [ "$OS" = Linux ]; then RAM_KB=$(awk '/MemTotal/{print $2}' /proc/meminfo); RAM_GIB=$(( RAM_KB / 1024 / 1024 )); RAM_X10=$(( RAM_KB * 10 / 1024 / 1024 ))
else RAM_B=$(sysctl -n hw.memsize); RAM_GIB=$(( RAM_B / 1024 / 1024 / 1024 )); RAM_X10=$(( RAM_B * 10 / 1024 / 1024 / 1024 )); fi
export RAM_X10
CPUS=$( (nproc 2>/dev/null || sysctl -n hw.ncpu) )
THREADS="$CPUS"; [ "$THREADS" -gt 16 ] && THREADS=16

recommend_tier() {
  if   [ "$RAM_X10" -ge 200 ]; then echo 32b
  elif [ "$RAM_X10" -ge 150 ]; then echo 14b
  elif [ "$RAM_X10" -ge 75  ]; then echo 8b
  elif [ "$RAM_X10" -ge 40  ]; then echo 4b
  else echo 1.7b; fi
}

apply_tier() { # arg: 8b|14b|32b|4b|1.7b|auto|raw-tag
  local t="$1"
  case "$t" in
    8b|8B)
      MODEL="qwen3:8b-q4_K_M"; DEF_CTX=12288; TIER=8b; TIER_RAM=8; TIER_DISK="~5.2 GB"; TIER_NOTE="best fit for 8–16 GB RAM / 4 GB VRAM (e.g. GTX 1050)";;
    14b|14B)
      MODEL="qwen3:14b-q4_K_M"; DEF_CTX=16384; TIER=14b; TIER_RAM=15; TIER_DISK="~9.3 GB"; TIER_NOTE="needs ~15 GiB RAM (16 GB machines: close heavy apps or --swap-gb 8)";;
    32b|32B)
      MODEL="qwen3:32b-q4_K_M"; DEF_CTX=16384; TIER=32b; TIER_RAM=20; TIER_DISK="~20 GB"; TIER_NOTE="needs ~20+ GiB RAM (32 GB machine recommended); partial GPU offload helps";;
    70b|70B)
      MODEL="llama3.3:70b-instruct-q4_K_M"; DEF_CTX=8192; TIER=70b; TIER_RAM=40; TIER_DISK="~40–43 GB"; TIER_NOTE="needs ~40+ GiB RAM for llama.cpp Q4; on low RAM use --engine airllm (very slow). NOT for 16 GB / GTX 1050";;
    4b|4B)
      MODEL="qwen3:4b-instruct"; DEF_CTX=8192; TIER=4b; TIER_RAM=4; TIER_DISK="~2.5 GB"; TIER_NOTE="small-machine fallback";;
    1.7b|1.7B)
      MODEL="qwen3:1.7b"; DEF_CTX=8192; TIER=1.7b; TIER_RAM=2; TIER_DISK="~1.2 GB"; TIER_NOTE="tiny fallback";;
    auto)
      apply_tier "$(recommend_tier)"; return;;
    *)
      MODEL="$t"; DEF_CTX=16384; TIER=custom; TIER_RAM=0; TIER_DISK="?"; TIER_NOTE="raw Ollama tag";;
  esac
}

print_tier_menu() {
  local rec; rec=$(recommend_tier)
  cat <<MENU
Local model tiers (Q4_K_M GGUF via llama.cpp/Ollama by default) — this machine: ${RAM_GIB} GiB RAM
  [1]  8B   disk ~5.2 GB   RAM ~8 GiB+     VRAM: fits 4 GB GPUs (GTX 1050)     $( [ "$rec" = 8b ] && echo '<-- recommended' )
  [2] 14B   disk ~9.3 GB   RAM ~15 GiB+    VRAM: ~9 GB or CPU+GPU split        $( [ "$rec" = 14b ] && echo '<-- recommended' )
  [3] 32B   disk ~20 GB    RAM ~20 GiB+    VRAM: 16+ GB ideal                  $( [ "$rec" = 32b ] && echo '<-- recommended' )
  [4] 70B   disk ~40–43 GB RAM ~40 GiB+    Llama 3.3 70B Instruct Q4_K_M       (never auto; low-RAM → --engine airllm)
  [A] auto  pick by RAM (8B/14B/32B/4B/1.7B only — never auto-selects 70B)
MENU
}

print_engine_menu() {
  cat <<MENU
Inference engine (local backend):
  [1] llama.cpp via Ollama  (DEFAULT — best for low-spec: quantized GGUF, CPU, partial GPU offload)
  [2] AirLLM                (OPTIONAL — streams HF layers from disk for 70B on low RAM; VERY slow: tens of sec/token)
MENU
}

hf_model_for_tier() {
  case "$1" in
    70b) echo "meta-llama/Llama-3.3-70B-Instruct";;
    32b) echo "Qwen/Qwen3-32B";;
    14b) echo "Qwen/Qwen3-14B";;
    8b)  echo "Qwen/Qwen3-8B";;
    *)   echo "${AIO_AIRLLM_MODEL:-meta-llama/Llama-3.3-70B-Instruct}";;
  esac
}

# ---- model / backend selection ----
TIER=""; TIER_RAM=0; TIER_DISK=""; TIER_NOTE=""; DEF_CTX=16384
if [ "$BACKEND" = api ]; then
  MODEL=""; TIER=api; TIER_NOTE="hosted OpenAI-compatible API (user key)"
elif [ -n "$MODEL_FLAG" ]; then
  case "$MODEL_FLAG" in
    auto|AUTO) apply_tier auto;;
    *) apply_tier "$MODEL_FLAG";;
  esac
elif [ "$AUTO" = 1 ] || [ "$YES" = 1 ]; then
  apply_tier auto
else
  # Interactive menu when no --model / --auto / -y
  print_tier_menu
  rec=$(recommend_tier)
  read -r -p "Choose tier [1=8B / 2=14B / 3=32B / 4=70B / A=auto] (default A=$rec): " choice
  case "${choice:-A}" in
    1|8|8b|8B) apply_tier 8b;;
    2|14|14b|14B) apply_tier 14b;;
    3|32|32b|32B) apply_tier 32b;;
    4|70|70b|70B) apply_tier 70b;;
    A|a|auto|AUTO|"") apply_tier auto;;
    *) apply_tier "$choice";;
  esac
fi

# Interactive engine choice (local only; skip if --engine already set or API backend or -y)
if [ "$BACKEND" = local ] && [ "$ENGINE_FLAG" = 0 ] && [ "$YES" -ne 1 ]; then
  print_engine_menu
  read -r -p "Choose engine [1=llamacpp / 2=airllm] (default 1): " ech
  case "${ech:-1}" in
    1|llamacpp|llama.cpp|ollama|"") ENGINE=llamacpp;;
    2|airllm|AirLLM) ENGINE=airllm;;
    *) ENGINE=llamacpp; warn "unknown engine '$ech' — using llamacpp";;
  esac
fi
# If user picked 70B on a small machine without choosing airllm, hint
if [ "$BACKEND" = local ] && [ "$TIER" = 70b ] && [ "$ENGINE" = llamacpp ] && [ "$RAM_GIB" -lt 40 ]; then
  warn "70B via llama.cpp wants ~40+ GiB RAM (this box: ${RAM_GIB} GiB). Prefer --engine airllm (slow) or a smaller tier."
fi
if [ "$ENGINE" = airllm ] && [ "$TIER" != 70b ] && [ "$TIER" != 32b ]; then
  warn "AirLLM is intended for large models (70B/32B). For $TIER, llama.cpp/Ollama is usually faster and smaller on disk."
fi

# Warn if tier needs more RAM than available for llama.cpp (AirLLM is the intentional low-RAM escape hatch)
if [ "$BACKEND" = local ] && [ "$ENGINE" = llamacpp ] && [ "$TIER_RAM" -gt 0 ] && [ "$RAM_GIB" -lt "$TIER_RAM" ]; then
  warn "This machine reports ${RAM_GIB} GiB RAM; tier $TIER via llama.cpp wants ~${TIER_RAM}+ GiB. Prefer a smaller tier, --swap-gb 8, or --engine airllm (very slow)."
fi
if [ "$BACKEND" = local ] && [ "$ENGINE" = airllm ]; then
  warn "AirLLM selected: expect tens of seconds per token and large HF disk use (~140 GB for 70B). llama.cpp remains the recommended default for low-spec."
fi

NUM_CTX="${CTX:-$DEF_CTX}"; MODEL_TAG="allinone-brain"
say "Plan"
echo "OS=$OS/$ARCH  RAM=${RAM_GIB} GiB  CPUs=$CPUS  backend=$BACKEND  engine=$ENGINE  tier=${TIER:-?}  model=${MODEL:-n/a}  ctx=$NUM_CTX  home=$AIO_HOME"
[ "$BACKEND" = local ] && echo "tier note: $TIER_NOTE  (disk $TIER_DISK)"
[ "$BACKEND" = local ] && [ "$ENGINE" = airllm ] && echo "airllm HF model: $(hf_model_for_tier "$TIER")  (override with AIO_AIRLLM_MODEL / airllm.env)"
echo "modules: core ${ORDER:-}   openclaw=$DO_OPENCLAW coder=$DO_CODER"
if [ "$YES" -ne 1 ]; then read -r -p "Continue? [y/N] " a; [ "$a" = y ] || [ "$a" = Y ] || exit 0; fi
mkdir -p "$AIO_HOME"/{bin,logs} "$AIO_TOOLS" "$AIO_OUT" "$HOME/.local/bin"
export PATH="$HOME/.local/bin:$HOME/.npm-global/bin:$PATH"

# ---- system packages (union of selected manifests) ----
say "System packages"
if [ "$OS" = Linux ] && have apt-get; then KEY=apt; elif [ "$OS" = Darwin ]; then KEY=brew; else KEY=none; fi
PKGS=$(python3 - "$AIO_REPO/modules" "$KEY" core $ORDER <<'PY'
import json,sys,os
base,key,names=sys.argv[1],sys.argv[2],sys.argv[3:]; s=[]
for n in names:
    m=json.load(open(os.path.join(base,n,"module.json"))); s+=m.get(key,[])
print(" ".join(dict.fromkeys(s)))
PY
)
if [ "$KEY" = apt ]; then $SUDO apt-get update -qq || true; $SUDO apt-get install -y -qq $PKGS || warn "some apt packages failed"
elif [ "$KEY" = brew ]; then have brew || die "Homebrew is required on macOS: https://brew.sh"; brew install $PKGS || true
elif have dnf; then $SUDO dnf install -y curl git zstd unzip ffmpeg-free python3 python3-pip binutils file vim-common java-21-openjdk-headless || warn "some dnf packages failed"
else warn "unknown package manager - install: curl git zstd unzip ffmpeg python3-venv java manually"; fi

# ---- optional swap safety net (Linux) ----
if [ "$OS" = Linux ] && [ "$SWAP_GB" -gt 0 ] && [ ! -f /swapfile ] && [ -z "$(swapon --show 2>/dev/null)" ]; then
  say "Swapfile ${SWAP_GB}G"; $SUDO fallocate -l "${SWAP_GB}G" /swapfile && $SUDO chmod 600 /swapfile && $SUDO mkswap /swapfile >/dev/null && $SUDO swapon /swapfile || warn "swap setup failed"
fi

# ---- core: env + helper CLIs ----
say "Core (helper CLIs, memory, registry)"
cat > "$AIO_HOME/env.sh.new" <<ENVEOF
export AIO_HOME="$AIO_HOME"
export AIO_TOOLS="$AIO_TOOLS"
export AIO_OUT="$AIO_OUT"
export AIO_GATEWAY_PORT="$GATEWAY_PORT"
export AIO_WHISPER_MODEL="$AIO_WHISPER_MODEL"
export AIO_BACKEND="$BACKEND"
export AIO_ENGINE="$ENGINE"
ENVEOF
# keep any module-specific exports from earlier runs (android sdk paths etc.)
[ -f "$AIO_HOME/env.sh" ] && grep -E '^export (AIO_ANDROID_SDK|AIO_FLUTTER|AIO_JARS|AIO_JAVA_HOME|AIO_PUB_CACHE|AIO_GRADLE_HOME|AIO_MODEL_TAG|AIO_TIER)=' "$AIO_HOME/env.sh" >> "$AIO_HOME/env.sh.new" || true
mv "$AIO_HOME/env.sh.new" "$AIO_HOME/env.sh"
env_set AIO_BACKEND "$BACKEND"
env_set AIO_ENGINE "$ENGINE"
env_set AIO_MODEL_TAG "$MODEL_TAG"
[ -n "$TIER" ] && env_set AIO_TIER "$TIER"
[ -n "$MODEL" ] && env_set AIO_BASE_MODEL "$MODEL"
bash "$AIO_REPO/modules/core/install.sh"

# ---- backend: local Ollama OR hosted API ----
CODER_READY=0
if [ "$BACKEND" = local ] && [ "$ENGINE" = airllm ]; then
  say "AirLLM engine (optional — very slow layer streaming)"
  AIRLLM_HF="$(hf_model_for_tier "$TIER")"
  # Allow override from env / airllm.env
  [ -f "$AIO_HOME/airllm.env" ] && set -a && . "$AIO_HOME/airllm.env" && set +a
  [ -f "$AIO_REPO/airllm.env" ] && set -a && . "$AIO_REPO/airllm.env" && set +a
  AIRLLM_HF="${AIO_AIRLLM_MODEL:-$AIRLLM_HF}"
  env_set AIO_AIRLLM_MODEL "$AIRLLM_HF"
  env_set AIO_AIRLLM_PORT "${AIO_AIRLLM_PORT:-8765}"
  bash "$AIO_REPO/scripts/install-airllm.sh" || die "AirLLM install failed — see scripts/install-airllm.sh"
  # Write a runnable env snippet for aio start
  umask 077
  cat > "$AIO_HOME/airllm.env" <<AEEOF
# Generated by install.sh — AirLLM optional engine (do not commit)
AIO_AIRLLM_MODEL=$AIRLLM_HF
AIO_AIRLLM_PORT=${AIO_AIRLLM_PORT:-8765}
AIO_AIRLLM_HOST=127.0.0.1
AIO_ENGINE=airllm
AEEOF
  chmod 600 "$AIO_HOME/airllm.env" 2>/dev/null || true
  echo "AirLLM model: $AIRLLM_HF"
  echo "NOTE: first run downloads/splits the HF checkpoint (70B needs ~140 GB disk). Tokens are VERY slow."
  echo "Ollama is not used as the brain when --engine airllm; OpenClaw will talk to http://127.0.0.1:${AIO_AIRLLM_PORT:-8765}/v1"
elif [ "$BACKEND" = local ]; then
  say "Ollama (llama.cpp engine — default, best for low-spec)"
  have ollama || curl -fsSL https://ollama.com/install.sh | sh || die "Ollama install failed"
  sed -e "s/@KEEP_ALIVE@/$KEEP_ALIVE/g" -e "s/@NUM_CTX@/$NUM_CTX/g" "$AIO_REPO/templates/ollama-env.sh.tmpl" > "$AIO_HOME/ollama-env.sh"
  if have systemctl && systemctl is-system-running >/dev/null 2>&1; then
    $SUDO mkdir -p /etc/systemd/system/ollama.service.d
    { echo "[Service]"; grep '^export' "$AIO_HOME/ollama-env.sh" | sed 's/^export /Environment="/; s/$/"/'; } | $SUDO tee /etc/systemd/system/ollama.service.d/allinone.conf >/dev/null
    $SUDO systemctl daemon-reload; $SUDO systemctl enable --now ollama; $SUDO systemctl restart ollama
  else
    pgrep -x ollama >/dev/null && true || { ( . "$AIO_HOME/ollama-env.sh"; setsid nohup ollama serve >"$AIO_HOME/logs/ollama.log" 2>&1 </dev/null & ); }
  fi
  for i in $(seq 1 30); do curl -s 127.0.0.1:11434/api/version >/dev/null && break; sleep 1; done
  curl -s 127.0.0.1:11434/api/version >/dev/null || die "Ollama did not start"
  pull_model() { # TAG
    ollama list 2>/dev/null | grep -q "^$1" && return 0
    ollama pull "$1" || { warn "ollama pull failed (some networks make Ollama reject its CDN redirect) - using curl fallback"; bash "$AIO_REPO/scripts/manual-pull.sh" "${1%%:*}" "${1#*:}"; }
  }
  say "Pull model $MODEL (tier $TIER)"
  pull_model "$MODEL"
  sed -e "s|@BASE_MODEL@|$MODEL|" -e "s/@NUM_CTX@/$NUM_CTX/" -e "s/@NUM_THREAD@/$THREADS/" "$AIO_REPO/templates/Modelfile.tmpl" > "$AIO_HOME/Modelfile"
  ollama create "$MODEL_TAG" -f "$AIO_HOME/Modelfile"
  if [ "$DO_CODER" = 1 ]; then
    say "Coder model"
    case "$TIER" in
      8b|4b|1.7b) CM="qwen2.5-coder:7b";;
      *) CM="qwen2.5-coder:14b";;
    esac
    # on small RAM prefer 7b even for 14b tier if <15 GiB
    [ "$RAM_X10" -lt 150 ] && CM="qwen2.5-coder:7b"
    pull_model "$CM"
    sed -e "s|@BASE_MODEL@|$CM|" -e "s/@NUM_CTX@/$NUM_CTX/" -e "s/@NUM_THREAD@/$THREADS/" "$AIO_REPO/templates/Modelfile.tmpl" | sed 's/temperature 0.6/temperature 0.2/' > "$AIO_HOME/Modelfile.coder"
    ollama create allinone-coder -f "$AIO_HOME/Modelfile.coder"; CODER_READY=1
  fi
else
  # ---- API backend: read key from env or git-ignored config ----
  say "API backend (OpenAI-compatible)"
  API_CFG="$AIO_HOME/api-backend.env"
  # Prefer env vars; else load config file (never committed)
  if [ -f "$API_CFG" ]; then
    # shellcheck disable=SC1090
    set -a; . "$API_CFG"; set +a
  fi
  # Also accept a repo-local override that must stay gitignored
  if [ -f "$AIO_REPO/api-backend.env" ]; then
    set -a; . "$AIO_REPO/api-backend.env"; set +a
  fi
  AIO_API_BASE_URL="${AIO_API_BASE_URL:-}"
  AIO_API_KEY="${AIO_API_KEY:-${OPENAI_API_KEY:-}}"
  AIO_API_MODEL="${AIO_API_MODEL:-}"
  AIO_API_PROVIDER_ID="${AIO_API_PROVIDER_ID:-hosted}"
  if [ -z "$AIO_API_BASE_URL" ] || [ -z "$AIO_API_MODEL" ]; then
    cat <<APIEOF
API backend needs a base URL and model name.
Create $API_CFG (git-ignored) like:

  AIO_API_BASE_URL=https://openrouter.ai/api/v1
  AIO_API_KEY=sk-or-...
  AIO_API_MODEL=openai/gpt-4o-mini
  AIO_API_PROVIDER_ID=hosted

Or export those env vars, then re-run: ./install.sh -y --backend api
Works with any OpenAI-compatible host (OpenAI, OpenRouter, Together, Groq, Fireworks, ...).
See api-backend.env.example in the repo.
APIEOF
    die "missing AIO_API_BASE_URL and/or AIO_API_MODEL"
  fi
  [ -z "$AIO_API_KEY" ] && warn "AIO_API_KEY is empty — some hosts reject unauthenticated calls"
  # Persist non-secret settings + point at the config file (key stays only in the 600 file / env)
  umask 077
  if [ ! -f "$API_CFG" ]; then
    cat > "$API_CFG" <<CFGEOF
# All-in-One AI — hosted API backend (NEVER commit this file)
AIO_API_BASE_URL=$AIO_API_BASE_URL
AIO_API_KEY=$AIO_API_KEY
AIO_API_MODEL=$AIO_API_MODEL
AIO_API_PROVIDER_ID=$AIO_API_PROVIDER_ID
CFGEOF
    echo "wrote $API_CFG (mode 600)"
  fi
  chmod 600 "$API_CFG" 2>/dev/null || true
  env_set AIO_API_BASE_URL "$AIO_API_BASE_URL"
  env_set AIO_API_MODEL "$AIO_API_MODEL"
  env_set AIO_API_PROVIDER_ID "$AIO_API_PROVIDER_ID"
  # Do NOT write the key into env.sh (world-readable risk); load from api-backend.env at runtime
  echo "API endpoint: $AIO_API_BASE_URL  model: $AIO_API_MODEL  provider-id: $AIO_API_PROVIDER_ID"
fi

# ---- OpenClaw (the central brain) ----
if [ "$DO_OPENCLAW" = 1 ]; then
  say "OpenClaw"
  if ! have openclaw; then
    NODE_OK=0; have node && node -e 'const [a,b]=process.versions.node.split(".").map(Number);process.exit((a==24&&b>=16)||a>=26?0:1)' && NODE_OK=1
    if [ "$NODE_OK" = 1 ]; then npm install -g openclaw@latest --allow-scripts=openclaw --prefix "$HOME/.npm-global" 2>/dev/null || npm install -g openclaw@latest --prefix "$HOME/.npm-global"
    else curl -fsSL https://openclaw.ai/install.sh | bash; fi
  fi
  have openclaw || die "OpenClaw install failed - see https://docs.openclaw.ai/install"

  if [ "$BACKEND" = local ] && [ "$ENGINE" = airllm ]; then
    AIRLLM_HF="${AIO_AIRLLM_MODEL:-$(hf_model_for_tier "$TIER")}"
    AIRLLM_PORT="${AIO_AIRLLM_PORT:-8765}"
    export CUSTOM_API_KEY="${CUSTOM_API_KEY:-airllm-local}"
    if [ ! -f "$HOME/.openclaw/openclaw.json" ]; then
      openclaw onboard --non-interactive --accept-risk --mode local --flow manual \
        --auth-choice custom-api-key \
        --custom-base-url "http://127.0.0.1:${AIRLLM_PORT}/v1" \
        --custom-model-id "$AIRLLM_HF" \
        --custom-api-key "airllm-local" \
        --custom-provider-id airllm \
        --custom-compatibility openai \
        --gateway-bind loopback --gateway-auth token \
        --gateway-port "$GATEWAY_PORT" --skip-channels --skip-daemon --skip-health --skip-search --skip-skills --skip-hooks --skip-ui \
        --suppress-gateway-token-output --tailscale off
    else
      python3 - <<PYEOF_AIR | openclaw config patch --stdin >/dev/null
import json
pid="airllm"; base="http://127.0.0.1:$AIRLLM_PORT/v1"; model="$AIRLLM_HF"
print(json.dumps({"models":{"mode":"merge","providers":{pid:{
  "baseUrl": base, "apiKey": "airllm-local", "api": "openai-completions", "timeoutSeconds": 3600,
  "models":[{"id": model, "name": model, "reasoning": False, "input": ["text"],
    "cost":{"input":0,"output":0,"cacheRead":0,"cacheWrite":0},"contextWindow":8192,"maxTokens":2048}]
}}}, "agents":{"defaults":{"model":{"primary": f"{pid}/{model}"},
  "experimental":{"localModelLean": True}, "thinkingDefault":"off", "maxConcurrent":1}}}))
PYEOF_AIR
    fi
    openclaw config set agents.defaults.model.primary "airllm/${AIRLLM_HF}" >/dev/null || true
    echo "Primary model: airllm/${AIRLLM_HF} via http://127.0.0.1:${AIRLLM_PORT}/v1 (start with: aio start)"
  elif [ "$BACKEND" = local ]; then
    export OLLAMA_API_KEY=ollama-local
    if [ ! -f "$HOME/.openclaw/openclaw.json" ]; then
      openclaw onboard --non-interactive --accept-risk --mode local --flow manual --auth-choice ollama \
        --custom-base-url http://127.0.0.1:11434 --custom-model-id "$MODEL_TAG" --gateway-bind loopback --gateway-auth token \
        --gateway-port "$GATEWAY_PORT" --skip-channels --skip-daemon --skip-health --skip-search --skip-skills --skip-hooks --skip-ui \
        --suppress-gateway-token-output --tailscale off
    fi
    sed -e "s/@MODEL_TAG@/$MODEL_TAG/g" -e "s/@NUM_CTX@/$NUM_CTX/g" -e "s/@KEEP_ALIVE@/$KEEP_ALIVE/g" "$AIO_REPO/templates/openclaw-tuning.json5.tmpl" > "$AIO_HOME/openclaw-tuning.json5"
    openclaw config patch --file "$AIO_HOME/openclaw-tuning.json5" --replace-path models.providers.ollama.models
    openclaw config set agents.defaults.model.primary "ollama/${MODEL_TAG}:latest" >/dev/null
    if [ "$CODER_READY" = 1 ]; then
      python3 - <<'PYEOF2' | openclaw config patch --stdin --replace-path models.providers.ollama.models >/dev/null
import json,subprocess
cur=json.loads(subprocess.check_output(["openclaw","config","get","models.providers.ollama.models"]))
m=dict(cur[0]); m["id"]=m["name"]="allinone-coder:latest"; m["reasoning"]=False; m["params"]=dict(m.get("params",{}),thinking=False)
print(json.dumps({"models":{"providers":{"ollama":{"models":cur+[m]}}}}))
PYEOF2
      echo "Coder model registered: switch in chat with  /model ollama/allinone-coder:latest"
    fi
  else
    # Hosted OpenAI-compatible provider. Key stays in env / api-backend.env (never in openclaw.json plaintext if we can help it).
    export CUSTOM_API_KEY="${AIO_API_KEY}"
    PROVIDER_ID="$AIO_API_PROVIDER_ID"
    if [ ! -f "$HOME/.openclaw/openclaw.json" ]; then
      openclaw onboard --non-interactive --accept-risk --mode local --flow manual \
        --auth-choice custom-api-key \
        --custom-base-url "$AIO_API_BASE_URL" \
        --custom-model-id "$AIO_API_MODEL" \
        --custom-api-key "$AIO_API_KEY" \
        --custom-provider-id "$PROVIDER_ID" \
        --custom-compatibility openai \
        --gateway-bind loopback --gateway-auth token \
        --gateway-port "$GATEWAY_PORT" --skip-channels --skip-daemon --skip-health --skip-search --skip-skills --skip-hooks --skip-ui \
        --suppress-gateway-token-output --tailscale off
    else
      # Patch existing install onto the hosted provider (primary model)
      python3 - <<PYEOF_API | openclaw config patch --stdin >/dev/null
import json, os
base=os.environ.get("AIO_API_BASE_URL") or "$AIO_API_BASE_URL"
key=os.environ.get("AIO_API_KEY") or "$AIO_API_KEY"
model=os.environ.get("AIO_API_MODEL") or "$AIO_API_MODEL"
pid=os.environ.get("AIO_API_PROVIDER_ID") or "$PROVIDER_ID"
patch={
  "models": {"mode": "merge", "providers": {
    pid: {
      "baseUrl": base,
      "apiKey": key,
      "api": "openai-completions",
      "timeoutSeconds": 300,
      "models": [{
        "id": model, "name": model,
        "reasoning": False, "input": ["text"],
        "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
        "contextWindow": 128000, "maxTokens": 8192
      }]
    }
  }},
  "agents": {"defaults": {"model": {"primary": f"{pid}/{model}"},
                         "experimental": {"localModelLean": True},
                         "thinkingDefault": "off", "maxConcurrent": 1}}
}
print(json.dumps(patch))
PYEOF_API
    fi
    openclaw config set "agents.defaults.model.primary" "${PROVIDER_ID}/${AIO_API_MODEL}" >/dev/null || true
    echo "Primary model set to ${PROVIDER_ID}/${AIO_API_MODEL} (hosted). Guardrails in SOUL/AGENTS stay ON."
  fi

  if [ ! -f "$AIO_HOME/ACCESS-TOKEN.txt" ]; then   # fresh strong gateway token, only in a 600 file
    ( umask 077; python3 -c "import secrets;print(secrets.token_urlsafe(48))" > "$AIO_HOME/ACCESS-TOKEN.txt" )
    python3 - <<PYEOF | openclaw config patch --stdin >/dev/null
import json
t=open("$AIO_HOME/ACCESS-TOKEN.txt").read().strip()
print(json.dumps({"gateway":{"auth":{"mode":"token","token":t,"rateLimit":{"maxAttempts":10,"windowMs":60000,"lockoutMs":300000}},
  "controlUi":{"allowedOrigins":["http://127.0.0.1:$GATEWAY_PORT","http://localhost:$GATEWAY_PORT"]}}}))
PYEOF
  fi
  W="$HOME/.openclaw/workspace"; mkdir -p "$W/skills"; rm -f "$W/BOOTSTRAP.md"
  for f in SOUL.md IDENTITY.md USER.md; do [ "$f" = USER.md ] && [ -f "$W/$f" ] && [ "$(wc -c < "$W/$f")" -gt 100 ] && continue; cp "$AIO_REPO/templates/workspace/$f" "$W/$f"; done
fi

# ---- modules ----
for m in core $ORDER; do
  [ "$m" = core ] && { "$AIO_HOME/bin/aio-registry" mark core >/dev/null; continue; }
  say "Module: $m"
  if bash "$AIO_REPO/modules/$m/install.sh"; then "$AIO_HOME/bin/aio-registry" mark "$m" >/dev/null
  else warn "module $m failed to install - skipping (re-run to retry)"; fi
done
[ "$DO_OPENCLAW" = 1 ] && "$AIO_HOME/bin/aio-registry" sync
for u in "$AIO_REPO"/modules/user/*/module.json; do [ -f "$u" ] || continue; n=$(basename "$(dirname "$u")"); "$AIO_HOME/bin/aio-registry" mark "$n" >/dev/null 2>&1 || true; done
[ "$DO_OPENCLAW" = 1 ] && "$AIO_HOME/bin/aio-registry" sync
[ "$DO_TEST" = 1 ] && { say "Module self-tests"; "$AIO_HOME/bin/aio-registry" test --all || warn "some module tests failed"; }

say "Done"
if [ "$BACKEND" = api ]; then
  cat <<EOF
Backend:  API (hosted) — config $AIO_HOME/api-backend.env
Start:    aio start          (OpenClaw UI http://127.0.0.1:$GATEWAY_PORT/)
Chat:     aio chat "hello"
Modules:  aio modules | aio test | aio new-module NAME --script FILE
Memory:   aio memory add "..." | aio memory search "..."
Token:    $AIO_HOME/ACCESS-TOKEN.txt  (paste into the web UI login; never share it)
Switch:   re-run ./install.sh -y --backend local --model 8b|14b|32b to go fully local again
Docs:     $AIO_REPO/README.md  +  $AIO_REPO/docs/MODELS.md
EOF
elif [ "$ENGINE" = airllm ]; then
  cat <<EOF
Backend:  local / engine=airllm (tier $TIER → HF ${AIO_AIRLLM_MODEL:-?})
Start:    aio start          (AirLLM :${AIO_AIRLLM_PORT:-8765} + OpenClaw UI http://127.0.0.1:$GATEWAY_PORT/)
Chat:     aio chat "hello"   (EXPECT tens of seconds per token — AirLLM streams layers from disk)
Modules:  aio modules | aio test | aio new-module NAME --script FILE
Token:    $AIO_HOME/ACCESS-TOKEN.txt
Switch:   ./install.sh -y --engine llamacpp --model 8b   # back to fast low-spec default
Docs:     $AIO_REPO/README.md  +  $AIO_REPO/docs/MODELS.md
EOF
else
  cat <<EOF
Backend:  local / engine=llamacpp (tier $TIER → $MODEL → tag $MODEL_TAG)
Start:    aio start          (Ollama 127.0.0.1:11434, OpenClaw UI http://127.0.0.1:$GATEWAY_PORT/)
Chat:     aio chat "hello"   (first reply is slow on CPU: the ~5k-token prompt is processed once, then cached)
Modules:  aio modules | aio test | aio new-module NAME --script FILE
Memory:   aio memory add "..." | aio memory search "..."
Token:    $AIO_HOME/ACCESS-TOKEN.txt  (paste into the web UI login; never share it)
Change:   ./install.sh -y --model 8b|14b|32b|70b   |  --engine airllm --model 70b  |  --backend api
Docs:     $AIO_REPO/README.md  +  $AIO_REPO/docs/MODELS.md
EOF
fi
