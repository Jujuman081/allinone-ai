"""Hardware detection, model-tier recommendation and environment checks (shown in the launcher)."""
import ctypes, os, platform, shutil, subprocess, sys
from . import config, llm

TIERS = {  # tier -> (ollama tag, disk GB, min RAM GiB)
    "1.7b": ("qwen3:1.7b", 1.4, 3), "4b": ("qwen3:4b-instruct", 2.6, 4), "8b": ("qwen3:8b-q4_K_M", 5.2, 7.5),
    "14b": ("qwen3:14b-q4_K_M", 9.3, 15), "32b": ("qwen3:32b-q4_K_M", 20, 24),
    "70b": ("llama3.3:70b-instruct-q4_K_M", 43, 48),
}
REASONING = {"deepseek-r1:8b": 5.2, "deepseek-r1:1.5b": 1.1, "qwen3:4b": 2.6}


def ram_gib():
    try:
        if os.name == "nt":
            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return round(m.ullTotalPhys / 2**30, 1)
        if sys.platform == "darwin":
            return round(int(subprocess.check_output(["sysctl", "-n", "hw.memsize"])) / 2**30, 1)
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal"):
                    return round(int(line.split()[1]) / 2**20, 1)
    except Exception:
        pass
    return 0.0


def gpu():
    """Returns {'name':..., 'vram_gib':...} for NVIDIA (nvidia-smi), Apple Silicon (unified) or None."""
    smi = shutil.which("nvidia-smi")
    if not smi and os.name == "nt":
        cand = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe")
        smi = cand if os.path.exists(cand) else None
    if smi:
        try:
            out = subprocess.check_output([smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                                          text=True, timeout=10).strip().splitlines()[0]
            name, mem = [x.strip() for x in out.split(",")]
            return {"name": name, "vram_gib": round(int(mem) / 1024, 1), "vendor": "nvidia"}
        except Exception:
            pass
    if sys.platform == "darwin" and platform.machine() == "arm64":
        return {"name": "Apple Silicon (unified memory)", "vram_gib": ram_gib(), "vendor": "apple"}
    return None


def recommend(ram=None, g=None):
    """Pick (tier, reasoning_model). Every feature is built to work well at 14B or smaller; bigger machines get bigger tiers
    automatically. A 16 GB laptop with a small (<=6 GB) GPU gets 8B: it is the size that stays responsive there
    (e.g. HP Pavilion, 16 GB RAM, GTX 1050 4 GB)."""
    ram = ram_gib() if ram is None else ram
    g = gpu() if g is None else g
    vram = g["vram_gib"] if g else 0
    if ram >= 64 or (g and g.get("vendor") == "nvidia" and vram >= 40):
        tier = "70b"
    elif ram >= 32 or (g and g.get("vendor") == "nvidia" and vram >= 20 and ram >= 24):
        tier = "32b"
    elif ram >= 24:
        tier = "14b"
    elif ram >= 7.5:
        tier = "8b"
    elif ram >= 4:
        tier = "4b"
    else:
        tier = "1.7b"
    if g and g.get("vendor") == "nvidia" and vram <= 6 and ram < 24 and tier in ("14b", "32b", "70b"):
        tier = "8b"
    reasoning = TIER_SETS.get(tier, {}).get("reasoning") or ("deepseek-r1:8b" if ram >= 7.5 else "deepseek-r1:1.5b")
    return tier, reasoning


# tier -> models for the engines that have their own specialised model (the rest use the tier's general model)
TIER_SETS = {
    "14b": {"reasoning": "deepseek-r1:14b", "coding": "qwen2.5-coder:14b"},
    "32b": {"reasoning": "deepseek-r1:32b", "coding": "qwen2.5-coder:32b", "vision": "qwen2.5vl:32b"},
    "70b": {"reasoning": "deepseek-r1:70b", "coding": "qwen2.5-coder:32b", "vision": "qwen2.5vl:72b"},
}
MAIN_ENGINES = ("brain", "research", "tools", "team", "documents", "forex", "browser", "translator")
_GPU = {}


def _gpu_cached():
    if "g" not in _GPU:
        _GPU["g"] = gpu()
    return _GPU["g"]


def tier_report(ram=None, g=None, models=None):
    """What this machine can run, per tier: status comfortable | tight | too big, plus speed notes and download state."""
    ram = ram_gib() if ram is None else ram
    g = _gpu_cached() if g is None else g
    vram = (g or {}).get("vram_gib", 0)
    out = []
    for t, (tag, gb, minram) in TIERS.items():
        st = "comfortable" if ram >= minram * 1.25 else "tight" if ram >= minram else "too big"
        if g and g.get("vendor") == "nvidia" and vram >= gb * 1.1:
            speed = "fast: fits in GPU memory"
        elif g and g.get("vendor") == "apple":
            speed = "fast: unified memory"
        elif g and g.get("vendor") == "nvidia" and vram >= 3:
            speed = "partly on GPU, rest on CPU"
        else:
            speed = "CPU speed"
        have = None if models is None else llm.has_model(models, tag)
        out.append({"tier": t, "model": tag, "disk_gb": gb, "min_ram_gb": minram, "status": st, "speed": speed, "downloaded": have,
                    "extra": TIER_SETS.get(t, {})})
    return out


def apply_tier(cfg, tier, engines=None):
    """Point engines at a tier's models. engines=None means every main engine plus the specialised ones. Returns {engine: model}."""
    if tier not in TIERS:
        raise ValueError("unknown tier " + str(tier))
    tag = TIERS[tier][0]
    changed = {}
    for e in (engines or list(MAIN_ENGINES) + ["reasoning", "coding", "vision"]):
        if e not in cfg["engines"]:
            continue
        if e in ("reasoning", "coding", "vision"):
            m = TIER_SETS.get(tier, {}).get(e)
            if not m:
                continue
        else:
            m = tag
        cfg["engines"][e]["local_model"] = m
        changed[e] = m
    return changed


def _which_rt(name, *rel):
    p = os.path.join(config.root(), "runtime", *rel)
    if os.path.exists(p):
        return p
    return shutil.which(name)


def _ver(cmd):
    try:
        return subprocess.check_output(cmd, text=True, stderr=subprocess.STDOUT, timeout=15).strip().splitlines()[0][:60]
    except Exception:
        return ""


def checks(cfg=None):
    """Environment checks for the launcher status panel: list of {name, ok, detail}."""
    cfg = cfg or config.load_config()
    out = []
    add = lambda n, ok, d: out.append({"name": n, "ok": ok, "detail": d})
    add("Python", sys.version_info >= (3, 9), platform.python_version() + (" (portable)" if config.root() in sys.executable else ""))
    exe = ".exe" if os.name == "nt" else ""
    node = _which_rt("node", "node", "node" + exe) or _which_rt("node", "node", "bin", "node")
    add("Node.js", bool(node), _ver([node, "--version"]) if node else "not found (only needed for OpenClaw)")
    oll = _which_rt("ollama", "ollama", "ollama" + exe) or _which_rt("ollama", "ollama", "bin", "ollama")
    add("Ollama runtime", bool(oll), (_ver([oll, "--version"]) or "found") if oll else "not found")
    models = llm.local_models(cfg)
    add("Local model server", models is not None, cfg["local"]["base_url"] if models is not None else "not running (starts with the launcher)")
    if models is not None:
        seen = set()
        th = cfg["thinking"]
        want = [("light mode", th["light_model"])] + [(e, cfg["engines"][e]["local_model"]) for e in
                ("brain", "reasoning", "coding", "vision") if config.addon_enabled(cfg, e)] + \
               ([("documents (embeddings)", cfg["engines"]["documents"]["embed_model"])] if config.addon_enabled(cfg, "documents") else [])
        for label, tag in want:
            if (label, tag) in seen:
                continue
            seen.add((label, tag))
            add(f"Model: {label}", llm.has_model(models, tag), tag + ("" if llm.has_model(models, tag) else " (not downloaded)"))
    if config.addon_enabled(cfg, "voice"):
        from . import voice
        add("Voice: speech-to-text", voice.stt_available(cfg), "faster-whisper " + cfg["engines"]["voice"]["stt_model"] if voice.stt_available(cfg) else "not installed")
        add("Voice: text-to-speech", voice.tts_available(cfg), "Piper " + cfg["engines"]["voice"]["voice"] if voice.tts_available(cfg) else "not installed")
    if config.addon_enabled(cfg, "image"):
        from . import imagegen
        bins = [k for k, _ in imagegen.sd_binaries()]
        add("Image maker", imagegen.local_available(cfg), ("stable-diffusion.cpp (" + "/".join(bins) + ") + " + cfg["engines"]["image"]["model"]) if imagegen.local_available(cfg) else "not installed")
    if config.addon_enabled(cfg, "browser"):
        from . import browser
        ok, det = browser.available()
        add("Browser agent", ok, det)
    from .engines import openclaw_cmd, openclaw_available
    oc = openclaw_cmd()
    add("OpenClaw (brain runtime)", bool(oc), ("gateway up" if openclaw_available(cfg) else "installed, gateway not running")
        if oc else "not installed - brain uses its model directly")
    api = config.api_settings()
    add("API key (hybrid/API)", bool(api["key"]), ("set for " + api["base_url"].split("/")[2]) if api["key"] else "not set - local only")
    r = ram_gib()
    add("RAM", r >= 7.5, f"{r} GiB")
    rep = tier_report(r, _gpu_cached())
    mark = {"comfortable": "\u2713", "tight": "~", "too big": "\u2717"}
    cur = cfg["engines"]["brain"]["local_model"]
    now = next((x["tier"] for x in rep if x["model"] == cur), "custom")
    add("Model tiers", True, "  ".join(f"{x['tier'].upper()} {mark[x['status']]}" for x in rep) + f"  (\u2713 comfortable, ~ tight, \u2717 too big) \u00b7 recommended {recommend(r, _gpu_cached())[0].upper()} \u00b7 in use {now.upper()}")
    g = gpu()
    add("GPU", bool(g), f"{g['name']} {g['vram_gib']} GiB" if g else "none detected (CPU mode)")
    try:
        free = shutil.disk_usage(config.root()).free / 2**30
        add("Free disk", free > 2, f"{free:.1f} GiB at {config.root()}")
    except OSError:
        pass
    add("Guardrails", True, "on")
    return out
