"""Hardware detection, model-tier recommendation and environment checks (shown in the launcher)."""
import ctypes, os, platform, shutil, subprocess, sys
from . import config, llm

TIERS = {  # tier -> (ollama tag, disk GB, min RAM GiB)
    "1.7b": ("qwen3:1.7b", 1.4, 3), "4b": ("qwen3:4b", 2.6, 4), "8b": ("qwen3:8b-q4_K_M", 5.2, 7.5),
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
    """Pick (tier, reasoning_model). A 16 GB laptop with a small (<=6 GB) GPU gets 8B: it is the size that stays
    responsive there (e.g. HP Pavilion, 16 GB RAM, GTX 1050 4 GB)."""
    ram = ram_gib() if ram is None else ram
    g = gpu() if g is None else g
    if ram >= 32:
        tier = "32b"
    elif ram >= 24:
        tier = "14b"
    elif ram >= 7.5:
        tier = "8b"
    elif ram >= 4:
        tier = "4b"
    else:
        tier = "1.7b"
    if g and g.get("vendor") == "nvidia" and g["vram_gib"] <= 6 and ram < 24 and tier in ("14b", "32b"):
        tier = "8b"
    reasoning = "deepseek-r1:8b" if ram >= 7.5 else "deepseek-r1:1.5b"
    return tier, reasoning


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
    add("Local model server", models is not None, cfg["local"]["base_url"] if models is not None else "not running")
    if models is not None:
        for e in ("brain", "reasoning"):
            want = cfg["engines"][e]["local_model"]
            have = any(m == want or m == want + ":latest" or m.split(":")[0] == want for m in models)
            add(f"Model for {e}", have, want + ("" if have else " (not downloaded)"))
    from .engines import openclaw_available
    from .engines import openclaw_cmd
    oc = openclaw_cmd()
    add("OpenClaw (brain runtime)", bool(oc), ("gateway up" if openclaw_available(cfg) else "installed, gateway not running")
        if oc else "not installed - brain uses its model directly")
    api = config.api_settings()
    add("API key (hybrid/API)", bool(api["key"]), ("set for " + api["base_url"].split("/")[2]) if api["key"] else "not set - local only")
    r = ram_gib()
    add("RAM", r >= 7.5, f"{r} GiB")
    g = gpu()
    add("GPU", bool(g), f"{g['name']} {g['vram_gib']} GiB" if g else "none detected (CPU mode)")
    try:
        free = shutil.disk_usage(config.root()).free / 2**30
        add("Free disk", free > 2, f"{free:.1f} GiB at {config.root()}")
    except OSError:
        pass
    add("Guardrails", True, "on")
    return out
