# shared helpers for install.sh and modules/*/install.sh (sourced)
say()  { printf '\n\033[1m== %s ==\033[0m\n' "$*"; }
warn() { printf '\033[33mwarn:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[31merror:\033[0m %s\n' "$*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }
gh_latest() { curl -fsSL "https://api.github.com/repos/$1/releases/latest" | python3 -c "import json,sys;print(json.load(sys.stdin)['tag_name'])"; }
# install_bins MODULE_DIR : copy a module's bin/* into $AIO_HOME/bin and symlink into ~/.local/bin
install_bins() {
  [ -d "$1/bin" ] || return 0
  for f in "$1"/bin/*; do [ -f "$f" ] || continue; b=$(basename "$f"); cp "$f" "$AIO_HOME/bin/$b"; chmod +x "$AIO_HOME/bin/$b"
    case "$b" in aio-env|aio-android-env) ;; *) ln -sf "$AIO_HOME/bin/$b" "$HOME/.local/bin/$b";; esac; done
}
# env_set KEY VALUE : idempotently set an export in $AIO_HOME/env.sh
env_set() { touch "$AIO_HOME/env.sh"; grep -v "^export $1=" "$AIO_HOME/env.sh" > "$AIO_HOME/env.sh.tmp" || true; echo "export $1=\"$2\"" >> "$AIO_HOME/env.sh.tmp"; mv "$AIO_HOME/env.sh.tmp" "$AIO_HOME/env.sh"; }
