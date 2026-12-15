"""Paths, config and secrets. Everything lives under AIO_ROOT (a USB drive folder in portable mode,
~/.allinone-ai otherwise). API keys are read from git-ignored env files and are never logged or returned."""
import copy, json, os, re

HERE = os.path.dirname(os.path.abspath(__file__))
HUB_DIR = os.path.dirname(HERE)


def addon_enabled(cfg, engine):
    return bool(cfg["engines"].get(engine, {}).get("enabled", True))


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
    # light = quick replies / voice (small fast model, no thinking, short + streamed); deep = hard reasoning/coding/research
    # (thinking on, reasoning model, API model when hybrid + key). "auto" picks per task (see modes.py).
    "wake": {"enabled": False, "name": "Nova", "sensitivity": 70, "engine": "whisper", "model": "tiny.en", "prompt_bias": True,
             "follow_up_seconds": 8, "chime": True, "vosk_model": "vosk-model-small-en-us-0.15"},
    "thinking": {"default": "auto", "deep_model": "", "light_model": "qwen3:4b-instruct", "light_engines": ["brain", "research", "documents", "forex", "browser"],
                 "light_max_tokens": 320, "escalate": True, "deep_think_engines": ["brain", "research", "documents", "reasoning"],
                 "deep_prefers_api": True, "voice_default": "light", "notice": "Let me think about that."},
    "memory": {"enabled": True, "auto_extract": True, "embeddings": "auto", "max_context": 4, "max_items": 500},
    "skills": {"learn": True, "reuse": True},
    "team": {"auto": True, "max_parallel": "auto", "planner": "auto"},
    # automations run unattended, so only read-only agents are allowed (no shell/tools, browser, screen or image maker)
    # documents folder watcher: OFF by default; keeps the document index in step with these folders
    "docwatch": {"enabled": False, "folders": [], "interval_s": 30, "recursive": True, "remove_deleted": True, "notify": True},
    "scheduler": {"enabled": True, "os_notify": True, "play_on_server": True, "grace_s": 300, "max_jobs": 50,
                  "allowed_engines": ["brain", "research", "documents", "reasoning", "forex", "translator", "team", "voice", "coding",
                                      "data", "crypto", "budget", "social", "email", "meeting"]},
    # phone companion: OFF by default, LAN only, QR + token pairing; the phone gets read-only agents and never Full PC access
    "phone": {"enabled": False, "port": 8091, "bind": "0.0.0.0", "https": "auto",
              # "Full control" phones (second pairing level, opt-in): any agent, live watch, call mode, approvals. Needs a PIN.
              "control_enabled": False, "unlock_hours": 12, "confirm_live_trades": False, "approval_timeout_s": 120,
              # remote access through a tunnel you set up yourself (Tailscale / Cloudflare): OFF; control phones + PIN only
              "remote": {"enabled": False, "allowed_logins": [], "unlock_hours": 2},
              "allowed_engines": ["brain", "research", "documents", "reasoning", "forex", "translator", "scheduler", "voice", "team", "coding", "vision", "editor",
                                  "data", "crypto", "budget", "social", "scan", "meeting"]},
    "screen": {"local_only": True, "max_width": 1280, "keep": 5},
    "pcmanage": {"enabled": True},      # v2.10: deterministic PC management (apps, settings, files, health). Every change still needs the user's Approve click.
    "hybrid": {"escalate_chars": 6000, "escalate_engines": ["reasoning"], "local_timeout": 600},
    "engines": {
        "brain":     {"local_model": "qwen3:8b-q4_K_M", "api_model": "", "think": False, "openclaw": "auto"},
        "research":  {"local_model": "qwen3:8b-q4_K_M", "api_model": "", "think": False, "max_pages": 3},
        "tools":     {"local_model": "qwen3:8b-q4_K_M", "api_model": "", "think": False, "max_steps": 6, "allow_shell": True,
                  "full_access": False},   # "Full PC access" (opt-in, off by default): see engines.py / README

        "reasoning": {"local_model": "deepseek-r1:8b",  "api_model": "", "think": True},
        "team":      {"local_model": "qwen3:8b-q4_K_M", "api_model": "", "think": False},
        "translator": {"local_model": "qwen3:8b-q4_K_M", "api_model": "", "think": False, "verify": "limited", "african": "auto", "nllb_size": "auto"},   # verify: always | limited | never (back-translation check)
        "scheduler": {"enabled": True},
        "screen":    {"enabled": False, "local_model": "qwen2.5vl:7b", "api_model": "", "think": False},       # OFF by default (privacy); uses the vision model
        # ---- optional add-on agents (each is loaded only when a task needs it; "enabled" is set by the installer) ----
        "browser":   {"enabled": False, "local_model": "qwen3:8b-q4_K_M", "api_model": "", "think": False, "headless": False, "max_steps": 10,
                      "timeout_ms": 20000, "action_timeout_s": 90, "confirm_risky": True},
        "coding":    {"enabled": False, "local_model": "qwen2.5-coder:7b", "api_model": "", "think": False,
                      "auto_run": True, "max_fix_rounds": 2},
        "documents": {"enabled": False, "local_model": "qwen3:8b-q4_K_M", "api_model": "", "think": False,
                      "embed_model": "nomic-embed-text", "api_embed_model": "", "top_k": 5, "chunk_chars": 1100},
        "vision":    {"enabled": False, "local_model": "qwen2.5vl:7b", "api_model": "", "think": False},
        "voice":     {"enabled": False, "stt_model": "base.en", "voice": "en_GB-alan-medium", "speed": 1.0},
        "forex":     {"enabled": False, "local_model": "qwen3:8b-q4_K_M", "api_model": "", "think": False,
                      "account_ccy": "USD", "balance": 10000.0, "risk_pct": 1.0, "sl_atr": 1.5, "tp_atr": 3.0,
                      "pairs": ["EURUSD", "GBPUSD", "USDJPY"],
                      # live auto-trading (OFF by default; gated - see trader.py). Every limit is configurable.
                      "live": {"risk_pct": 1.0, "daily_loss_pct": 3.0, "max_drawdown_pct": 10.0, "max_positions": 3,
                               "max_leverage": 30.0, "max_lots": 1.0, "max_spread_pips": 2.0, "news_blackout_min": 30,
                               "session_utc": [7, 20], "breakeven_at_r": 1.0, "llm_veto": False,
                               "min_backtest_trades": 15, "min_demo_trades": 5, "tick_seconds": 60,
                               "mt5_symbol_suffix": ""}},
        # Drama Video (v2.6): official open video models only (LTX-Video / Wan), tier picked from RAM/VRAM; mode auto|local|storyboard|api
        "video":     {"enabled": False, "mode": "auto", "model": "auto", "installed": [], "download": [], "watermark": True,
                      "voiceover": True, "subtitles": True, "burn_subtitles": False, "max_scenes": 6, "seed": 1234, "offload": "auto", "expand": True,
                      # v2.8 movie mode: shot list, per-character voices, sound design, titles / credits, letterbox, grade
                      "movie": True, "narrator": False, "narrator_voice": "", "letterbox": True, "grade": "war", "music": True, "sfx": True,
                      "duck": True, "title_card": True, "credits": True, "runtime": 0, "max_shots": 80, "keyframes": True,
                      "movie_size": "1280x720", "review_shots": True, "keep_work": False},
        # Editor (v2.7): ffmpeg / Pillow / LibreOffice / pandoc / pypdf; planner rules|auto (rules, then the local model)
        "editor":    {"enabled": False, "planner": "auto", "watermark_text": "JUJUMAN"},
        # ---- v2.7 agents ----
        "data":      {"local_model": "qwen3:8b-q4_K_M", "api_model": "", "think": False},
        "crypto":    {"local_model": "qwen3:8b-q4_K_M", "api_model": "", "think": False},
        "budget":    {"local_model": "qwen3:8b-q4_K_M", "api_model": "", "think": False, "currency": "NGN"},
        "social":    {"local_model": "qwen3:8b-q4_K_M", "api_model": "", "think": False},
        "email":     {"enabled": False, "local_model": "qwen3:8b-q4_K_M", "api_model": "", "think": False, "address": "", "imap_host": "",
                      "imap_port": 993, "smtp_host": "", "smtp_port": 465, "folder": "INBOX", "max_messages": 15},   # sending ALWAYS needs an Approve card
        "meeting":   {"enabled": False, "local_model": "qwen3:8b-q4_K_M", "api_model": "", "think": False},
        "scan":      {"enabled": False, "local_model": "qwen3:8b-q4_K_M", "api_model": "", "think": False},
        "music":     {"enabled": False, "model": "auto", "mode": "auto", "installed": [], "download": []},
        "image":     {"enabled": False, "model": "sd_turbo-f16-q8_0.gguf", "steps": 4, "cfg": 1.0, "width": 512,
                      "height": 512, "backend": "auto", "api_model": ""},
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
    cfg = copy.deepcopy(DEFAULTS)
    p = config_path()
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            cfg = _merge(copy.deepcopy(DEFAULTS), json.load(f))
    # environment overrides (set by installers / launchers)
    env = os.environ
    if env.get("AIO_PROFILE"):
        cfg["profile"] = env["AIO_PROFILE"]
    if env.get("AIO_THINKING"):
        cfg["thinking"]["default"] = env["AIO_THINKING"]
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
    for k in ("AIO_API_BASE_URL", "AIO_API_KEY", "AIO_API_MODEL", "AIO_API_REASONING_MODEL", "AIO_API_CODING_MODEL",
              "AIO_API_VISION_MODEL", "AIO_API_IMAGE_MODEL", "AIO_API_EMBED_MODEL", "AIO_API_IMAGE_BASE_URL"):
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
        "coding_model": merged.get("AIO_API_CODING_MODEL", "") or merged.get("AIO_API_MODEL", "openai/gpt-4o-mini"),
        "vision_model": merged.get("AIO_API_VISION_MODEL", "") or merged.get("AIO_API_MODEL", "openai/gpt-4o-mini"),
        "image_model": merged.get("AIO_API_IMAGE_MODEL", ""),
        "image_base_url": (merged.get("AIO_API_IMAGE_BASE_URL", "") or merged.get("AIO_API_BASE_URL", "https://openrouter.ai/api/v1")).rstrip("/"),
        "embed_model": merged.get("AIO_API_EMBED_MODEL", ""),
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
