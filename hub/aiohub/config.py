"""Paths, config and secrets. Everything lives under AIO_ROOT (a USB drive folder in portable mode,
~/.allinone-ai otherwise). API keys are read from git-ignored env files and are never logged or returned."""
import json, os, re

HERE = os.path.dirname(os.path.abspath(__file__))
HUB_DIR = os.path.dirname(HERE)


def root():
    r = os.environ.get("AIO_ROOT")
    if not r:
        r = os.path.join(os.path.expanduser("~"), ".allinone-ai")
    return os.path.abspath(r)


def data_dir(*parts):
    p = os.path.join(root(), "data", *parts)
    os.makedirs(p if not os.path.splitext(p)[1] else os.path.dirname(p), exist_ok=True)
    return p


DEFAULTS = {
    "profile": "hybrid",            # local | api | hybrid (hybrid = local first, API on failure/escalation when a key is set)
    "local": {"kind": "ollama", "base_url": "http://127.0.0.1:11434", "keep_alive": "20m", "num_ctx": 8192},
    "router": {"llm": "ambiguous", "max_handoffs": 2},   # llm: never | ambiguous | always
    "hybrid": {"escalate_chars": 6000, "escalate_engines": ["reasoning"], "local_timeout": 600},
    "engines": {
        "brain":     {"local_model": "qwen3:8b-q4_K_M", "api_model": "", "think": False, "openclaw": "auto"},
        "research":  {"local_model": "qwen3:8b-q4_K_M", "api_model": "", "think": False, "max_pages": 3},
        "tools":     {"local_model": "qwen3:8b-q4_K_M", "api_model": "", "think": False, "max_steps": 6, "allow_shell": True},
        "reasoning": {"local_model": "deepseek-r1:8b",  "api_model": "", "think": True},
    },
}


def _merge(a, b):
    out = dict(a)
    for k, v in (b or {}).items():
        out[k] = _merge(a[k], v) if isinstance(v, dict) and isinstance(a.get(k), dict) else v
    return out


def config_path():
    return os.path.join(root(), "data", "config", "engines.json")


def load_config():
    cfg = DEFAULTS
    p = config_path()
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            cfg = _merge(DEFAULTS, json.load(f))
    # environment overrides (set by installers / launchers)
    env = os.environ
    if env.get("AIO_PROFILE"):
        cfg["profile"] = env["AIO_PROFILE"]
    if env.get("OLLAMA_HOST"):
        h = env["OLLAMA_HOST"]
        cfg["local"]["base_url"] = h if h.startswith("http") else "http://" + h
    return cfg


def save_config(cfg):
    p = config_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


# ---------- secrets (API keys) ----------
API_ENV_FILES = ("api.env",)


def _parse_env(path):
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip().removeprefix("export ").strip()
                out[k] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def api_settings():
    """Returns dict(base_url, key, model, reasoning_model). Order: process env > data/config/api.env >
    ~/.allinone-ai/api-backend.env (v1 file). Placeholder keys count as unset."""
    merged = {}
    for p in (os.path.join(os.path.expanduser("~"), ".allinone-ai", "api-backend.env"),
              os.path.join(root(), "api-backend.env"),
              os.path.join(root(), "data", "config", "api.env")):
        merged.update(_parse_env(p))
    for k in ("AIO_API_BASE_URL", "AIO_API_KEY", "AIO_API_MODEL", "AIO_API_REASONING_MODEL"):
        if os.environ.get(k):
            merged[k] = os.environ[k]
    key = merged.get("AIO_API_KEY", "")
    if not key or "REPLACE_ME" in key:
        key = ""
    return {
        "base_url": merged.get("AIO_API_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/"),
        "key": key,
        "model": merged.get("AIO_API_MODEL", "openai/gpt-4o-mini"),
        "reasoning_model": merged.get("AIO_API_REASONING_MODEL", "") or merged.get("AIO_API_MODEL", "openai/gpt-4o-mini"),
    }


_SECRET_RE = re.compile(r"(sk-[A-Za-z0-9_\-]{12,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AIza[0-9A-Za-z_\-]{20,}"
                        r"|xox[abp]-[A-Za-z0-9\-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)")


def redact(text):
    """Remove anything that looks like a credential, plus the configured API key itself."""
    if not text:
        return text
    k = api_settings()["key"]
    if k and len(k) >= 6:
        text = text.replace(k, "[redacted]")
    return _SECRET_RE.sub("[redacted]", text)


def looks_secret(text):
    return bool(_SECRET_RE.search(text or ""))
