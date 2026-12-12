"""Optional add-on agents: sizes, auto-selection for the machine, and the installer (stdlib only, runs on the portable Python).
Everything is downloaded into AIO_ROOT (models/, runtime/) so a USB drive stays self-contained. Each add-on loads only on demand."""
import threading, importlib.util, io, json, os, platform, re, shutil, subprocess, sys, tarfile, urllib.request, zipfile
from . import config, detect

SCRIPTS = os.path.join(os.path.dirname(config.HUB_DIR), "scripts")
CATALOG = {   # name: (description, approx download GB)
    "light":     ("Light-mode model (Qwen3-4B-Instruct): fast replies + voice conversation", 2.6),
    "coding":    ("Coding agent: Qwen2.5-Coder 7B (q4)", 4.7),
    "documents": ("Documents agent: nomic-embed-text embeddings (+ built-in PDF/DOCX/TXT/MD readers)", 0.3),
    "vision":    ("Vision agent: moondream 1.8B (light) or Qwen2.5-VL 7B (full)", 1.7),
    "voice":     ("Voice agent: faster-whisper base.en + tiny.en (wake word) + Piper voice + runtimes", 0.63),
    "image":     ("Image maker: stable-diffusion.cpp + SD-Turbo (GGUF q8)", 2.1),
    "browser":   ("Browser agent: Playwright + Chromium (portable, visible window, persistent profile)", 0.7),
    "video":     ("Drama Video: official text-to-video model for this PC's tier (LTX-Video 2B / Wan 2.x) + torch/diffusers", 25.4),
    "editor":    ("Editor: edit videos/photos/documents - portable ffmpeg + pandoc, Pillow, rembg (u2netp), openpyxl; LibreOffice/ImageMagick detected", 0.21),
    "email":     ("Email assistant: read-only inbox summaries, scam flags, reply drafts; sending needs your approval (no download)", 0.0),
    "meeting":   ("Meeting notes: recording/transcript -> summary, decisions, action items (uses the Voice add-on's Whisper)", 0.0),
    "scan":      ("Scan & OCR: RapidOCR (ONNX, CPU) for photos, receipts and scanned PDFs", 0.05),
    "music":     ("Music & Sound: official MusicGen small (CC-BY-NC weights) + torch; built-in synth without it", 2.4),
    "forex":     ("Forex agent: analysis, backtests, paper trading, optional broker auto-trading (no download)", 0.0),
}
VISION_MODELS = {"light": ("moondream:1.8b", 1.74), "full": ("qwen2.5vl:7b", 5.97), "mid": ("llava-phi3:3.8b", 2.93)}
ENGINE_FOR = {"browser": "browser", "light": None, "coding": "coding", "documents": "documents", "vision": "vision", "voice": "voice", "image": "image", "forex": "forex", "browser": "browser", "video": "video", "editor": "editor",
             "email": "email", "meeting": "meeting", "scan": "scan", "music": "music"}
SD_MODEL_URL = "https://huggingface.co/Green-Sky/SD-Turbo-GGUF/resolve/main/sd_turbo-f16-q8_0.gguf"
WHISPER_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
PIPER_VOICE = "en_GB-alan-medium"
MOVIE_VOICES = ("en_US-ryan-medium", "en_US-amy-medium", "en_GB-northern_english_male-medium", "en_US-lessac-medium")
PIPER_BASE = "https://github.com/rhasspy/piper/releases/download/2023.11.14-2/"


def sizes(vision="auto", ram=None):
    v = vision if vision in VISION_MODELS else ("full" if (ram or 0) >= 24 else "light")
    out = {k: (VISION_MODELS[v][1] if k == "vision" else gb) for k, (d, gb) in CATALOG.items()}
    try:
        from . import videogen
        out["video"] = videogen.MODELS[videogen.recommend(ram=ram)[1] if ram else "ltx-2b"]["dl_gb"] + 2.5   # + torch/diffusers
    except Exception:
        pass
    return out


def recommend(ram=None, gpu=None, free_gb=None, vision="auto"):
    """Default add-ons for this machine: documents/voice/forex everywhere; light + vision from 8 GB RAM; coding + image from 12 GB RAM;
    trimmed to fit free disk. Returns (list, vision_variant)."""
    ram = detect.ram_gib() if ram is None else ram
    gpu = detect.gpu() if gpu is None else gpu
    if free_gb is None:
        free_gb = shutil.disk_usage(config.root()).free / 2**30 if os.path.isdir(config.root()) else 50
    pick = ["documents", "voice", "forex", "editor", "meeting", "email"]
    if ram >= 8:
        pick += ["light", "vision", "browser"]
    if ram >= 12:
        pick += ["coding", "image", "scan"]
    var = vision if vision in VISION_MODELS else ("full" if (ram >= 24 or (gpu and gpu.get("vram_gib", 0) >= 8)) else "light")
    sz = sizes(var)
    budget = free_gb - 12                         # leave room for the core 8B models (~10.4 GB) + margin
    for drop in ("scan", "image", "coding", "browser", "vision", "light"):
        if sum(sz[k] for k in pick) > budget and drop in pick:
            pick.remove(drop)
    return pick, var


_TL = threading.local()   # download manager hooks: _TL.progress(done, total), _TL.cancel() -> bool


class Cancelled(Exception):
    pass


def _store_tool():
    spec = importlib.util.spec_from_file_location("ollama_store", os.path.join(SCRIPTS, "ollama_store.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _download(url, dst, label=""):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    part = dst + ".part"
    have = os.path.getsize(part) if os.path.exists(part) else 0
    for attempt in range(8):
        req = urllib.request.Request(url, headers={"User-Agent": "AIOHub/2.1", **({"Range": f"bytes={have}-"} if have else {})})
        try:
            with urllib.request.urlopen(req, timeout=60) as r, open(part, "ab" if have and r.status == 206 else "wb") as f:
                if have and r.status != 206:
                    have = 0
                total = int(r.headers.get("Content-Length") or 0) + (have if r.status == 206 else 0)
                done = have if r.status == 206 else 0
                while True:
                    ch = r.read(1 << 20)
                    if not ch:
                        break
                    f.write(ch)
                    done += len(ch)
                    if getattr(_TL, "progress", None):
                        _TL.progress(done, total)
                    if getattr(_TL, "cancel", None) and _TL.cancel():
                        raise Cancelled()
            os.replace(part, dst)
            return
        except Cancelled:
            raise
        except Exception as e:
            print(f"    retry {attempt + 1} ({type(e).__name__})", flush=True)
            have = os.path.getsize(part) if os.path.exists(part) else 0
    raise RuntimeError("download failed: " + url)


def _extract(archive, dst):
    os.makedirs(dst, exist_ok=True)
    if archive.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            z.extractall(dst)
    else:
        with tarfile.open(archive) as t:
            t.extractall(dst)


def _gh_asset(repo, pattern, tag="latest"):
    url = f"https://api.github.com/repos/{repo}/releases/" + ("latest" if tag == "latest" else "tags/" + tag)
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "AIOHub"}), timeout=30) as r:
        rel = json.load(r)
    for a in rel["assets"]:
        if re.search(pattern, a["name"]):
            return a["browser_download_url"], a["name"]
    raise RuntimeError(f"no release asset matching {pattern} in {repo}")


def _models_store():
    return os.path.join(config.root(), "models")


def pull_ollama(tags):
    st = _store_tool()
    for t in tags:
        if st.has(_models_store(), t):
            print(f"  {t}: present")
            continue
        imported = False
        for c in (os.path.join(os.path.expanduser("~"), ".ollama", "models"), "/usr/share/ollama/.ollama/models"):
            if os.path.isdir(os.path.join(c, "manifests")) and st.import_model(c, _models_store(), t):
                imported = True
                break
        if not imported:
            try:
                st.pull(_models_store(), t, getattr(_TL, "progress", None), getattr(_TL, "cancel", None))
            except st.Cancelled:
                raise Cancelled()


def _py_with_pip():
    """A Python that can `pip install --target`. The Windows embeddable Python has no pip: bootstrap it with get-pip."""
    py = sys.executable
    if subprocess.run([py, "-m", "pip", "--version"], capture_output=True).returncode == 0:
        return py
    if os.name == "nt":
        pth = [f for f in os.listdir(os.path.dirname(py)) if f.endswith("._pth")]
        for f in pth:                                        # enable `import site` so pip can import
            p = os.path.join(os.path.dirname(py), f)
            txt = open(p).read().replace("#import site", "import site")
            open(p, "w").write(txt)
        gp = os.path.join(config.root(), "runtime", "get-pip.py")
        _download("https://bootstrap.pypa.io/get-pip.py", gp)
        subprocess.run([py, gp, "--no-warn-script-location", "--quiet"], check=True)
    else:
        subprocess.run([py, "-m", "ensurepip", "--user"], capture_output=True)
        if subprocess.run([py, "-m", "pip", "--version"], capture_output=True).returncode != 0:
            raise RuntimeError("pip is missing: install it (Debian/Ubuntu: sudo apt install python3-pip) and re-run")
    return py


def install_voice(cfg):
    root = config.root()
    d = os.path.join(root, "models", "whisper", cfg["engines"]["voice"]["stt_model"])
    if not all(os.path.exists(os.path.join(d, f)) for f in WHISPER_FILES):
        for f in WHISPER_FILES:
            _download(f"https://huggingface.co/Systran/faster-whisper-{cfg['engines']['voice']['stt_model']}/resolve/main/{f}", os.path.join(d, f))
    lib = os.path.join(root, "runtime", "pylibs")
    if importlib.util.find_spec("faster_whisper") is None and not os.path.isdir(os.path.join(lib, "faster_whisper")):
        py = _py_with_pip()
        print("  installing faster-whisper (CTranslate2) ...", flush=True)
        subprocess.run([py, "-m", "pip", "install", "--quiet", "--target", lib, "--only-binary", ":all:", "faster-whisper"], check=True)
    wm = cfg.get("wake", {}).get("model", "tiny.en")
    wd = os.path.join(root, "models", "whisper", wm)
    if not os.path.exists(os.path.join(wd, "model.bin")):
        for f in WHISPER_FILES:                               # small model for the always-listening wake word (~75 MB)
            _download(f"https://huggingface.co/Systran/faster-whisper-{wm}/resolve/main/{f}", os.path.join(wd, f))
    for mv_voice in MOVIE_VOICES:                          # v2.8 movie mode: male + female character voices (~63 MB each)
        ln, nm, ql = mv_voice.split("-")
        vd = os.path.join(root, "models", "piper")
        for ext in (".onnx", ".onnx.json"):
            if not os.path.exists(os.path.join(vd, mv_voice + ext)):
                try:
                    _download(f"https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/{ln.split('_')[0]}/{ln}/{nm}/{ql}/{mv_voice}{ext}", os.path.join(vd, mv_voice + ext))
                except Exception as e:
                    print("  optional movie voice skipped:", mv_voice, str(e)[:80], flush=True)
    v = cfg["engines"]["voice"]["voice"]
    sub = v.replace("-", "/").replace("_", "/", 1) if False else None
    lang, name, qual = v.split("-")[0], v.split("-")[1], v.split("-")[2]
    vdir = os.path.join(root, "models", "piper")
    for ext in (".onnx", ".onnx.json"):
        if not os.path.exists(os.path.join(vdir, v + ext)):
            _download(f"https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/{lang.split('_')[0]}/{lang}/{name}/{qual}/{v}{ext}", os.path.join(vdir, v + ext))
    exe = os.path.join(root, "runtime", "piper", "piper" + (".exe" if os.name == "nt" else ""))
    if not os.path.exists(exe):
        sysn, mach = platform.system(), platform.machine().lower()
        f = ("piper_windows_amd64.zip" if sysn == "Windows" else "piper_macos_aarch64.tar.gz" if sysn == "Darwin" and "arm" in mach else
             "piper_macos_x64.tar.gz" if sysn == "Darwin" else "piper_linux_aarch64.tar.gz" if "aarch64" in mach or "arm64" in mach else "piper_linux_x86_64.tar.gz")
        tmp = os.path.join(root, "runtime", f)
        _download(PIPER_BASE + f, tmp)
        _extract(tmp, os.path.join(root, "runtime"))
        os.remove(tmp)
        if os.name != "nt":
            os.chmod(exe, 0o755)


def install_browser(cfg):
    """Playwright package into runtime/pylibs + Chromium into runtime/browsers (everything stays inside the portable root)."""
    root = config.root()
    lib = os.path.join(root, "runtime", "pylibs")
    if importlib.util.find_spec("playwright") is None and not os.path.isdir(os.path.join(lib, "playwright")):
        py = _py_with_pip()
        print("  installing the playwright package ...", flush=True)
        subprocess.run([py, "-m", "pip", "install", "--quiet", "--target", lib, "playwright"], check=True)
    br = os.path.join(root, "runtime", "browsers")
    if not (os.path.isdir(br) and any(d.startswith("chromium") for d in os.listdir(br))):
        print("  downloading Chromium (~130-280 MB) ...", flush=True)
        env = dict(os.environ, PLAYWRIGHT_BROWSERS_PATH=br, PYTHONPATH=lib + os.pathsep + os.environ.get("PYTHONPATH", ""))
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True, env=env)


def install_image(cfg):
    root = config.root()
    sysn, mach = platform.system(), platform.machine().lower()
    gpu = detect.gpu()
    kinds = []
    if sysn == "Windows":
        kinds = [("cpu", r"bin-win-cpu-x64\.zip$")] + ([("vulkan", r"bin-win-vulkan-x64\.zip$")] if gpu else [])
    elif sysn == "Linux":
        kinds = [("cpu", r"bin-Linux-Ubuntu-[\d.]+-x86_64\.zip$")] + ([("vulkan", r"bin-Linux-Ubuntu-[\d.]+-x86_64-vulkan\.zip$")] if gpu else [])
    else:
        kinds = [("cpu", r"bin-Darwin-macOS-[\d.]+-arm64\.zip$")]
    for kind, pat in kinds:
        dst = os.path.join(root, "runtime", "sdcpp", kind)
        if any(os.path.exists(os.path.join(dst, n + (".exe" if os.name == "nt" else ""))) for n in ("sd", "sd-cli")):
            continue
        url, name = _gh_asset("leejet/stable-diffusion.cpp", pat)
        tmp = os.path.join(root, "runtime", name)
        _download(url, tmp)
        _extract(tmp, dst)
        os.remove(tmp)
        for r, _, fs in os.walk(dst):                                 # flatten one level if the zip had a folder
            if r != dst and any(f.startswith("sd") and f.replace(".exe", "") in ("sd", "sd-cli") for f in fs):
                for f in os.listdir(r):
                    shutil.move(os.path.join(r, f), os.path.join(dst, f))
                break
        if os.name != "nt":
            for n in ("sd", "sd-cli"):
                p = os.path.join(dst, n)
                if os.path.exists(p):
                    os.chmod(p, 0o755)
    m = os.path.join(root, "models", "sd", cfg["engines"]["image"]["model"])
    if not os.path.exists(m):
        _download(SD_MODEL_URL, m)


VIDEO_PIP = ["diffusers>=0.35", "transformers>=4.51", "accelerate", "sentencepiece", "ftfy", "imageio", "imageio-ffmpeg",
             "huggingface_hub", "safetensors", "protobuf"]


def install_video(cfg, log=print):
    """Drama Video: downloads the models queued in engines.video.download (any tier, chosen in Settings / CLI regardless of
    auto-detection) or, when empty, the pick for this machine. Only the official upstream repos in videogen.MODELS can be fetched."""
    from . import videogen, models as mscreen
    vc = cfg["engines"]["video"]
    env = os.environ.get("AIO_VIDEO_TIER", "auto")             # installer: -VideoTier / --video-tier (any tier, regardless of detection)
    env = videogen.TIERS[env]["primary"] if env in videogen.TIERS else env
    want = [m for m in (vc.get("download") or []) if m in videogen.MODELS] or ([env] if env in videogen.MODELS else [videogen.recommend()[1]])
    for mid in want:
        m = videogen.MODELS[mid]
        if mscreen.screen_text(mid) or (m.get("repo") and m["repo"] not in videogen.OFFICIAL_REPOS):
            raise RuntimeError("refused: " + mid)
        if mid == "storyboard":
            install_image(cfg)
            cfg["engines"]["image"]["enabled"] = True
        else:
            lib = videogen.video_libs()
            if not os.path.isdir(os.path.join(lib, "diffusers")):
                py = _py_with_pip()
                g = detect.gpu()
                idx = ("https://download.pytorch.org/whl/cu126" if g and g.get("vendor") == "nvidia" else
                       None if sys.platform == "darwin" else "https://download.pytorch.org/whl/cpu")
                log("  installing torch (" + ("CUDA 12.6, keeps GTX 10xx support" if idx and "cu126" in idx else "CPU/Metal") + ") ...")
                subprocess.run([py, "-m", "pip", "install", "--quiet", "--target", lib, "torch"] + (["--index-url", idx] if idx else []), check=True)
                log("  installing diffusers + transformers ...")
                subprocess.run([py, "-m", "pip", "install", "--quiet", "--target", lib] + VIDEO_PIP, check=True)
            log(f"  downloading {m['label']} from {m['repo']} (~{m['dl_gb']} GB) ...")
            env = dict(os.environ, PYTHONPATH=lib + os.pathsep + os.environ.get("PYTHONPATH", ""))
            subprocess.run([sys.executable, videogen.runner_path(), "download", m["repo"]] + ([m["te_repo"]] if m.get("te_repo") else []) +
                           [videogen.models_dir()], check=True, env=env)
        vc["installed"] = sorted(set(vc.get("installed") or []) | {mid})
    vc["download"] = []


EDITOR_PIP = ["pillow", "openpyxl", "rembg", "onnxruntime"]
EDITOR_SIZES = {"ffmpeg (portable)": 0.09, "pandoc (portable)": 0.03, "Pillow + openpyxl": 0.02, "rembg + onnxruntime": 0.06,
                "rembg u2netp model": 0.005, "LibreOffice (system install, optional)": 0.35, "ImageMagick (optional)": 0.04}
FFMPEG_URLS = {"win": "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
               "linux-x86_64": "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz"}
PANDOC_VER = "3.6.4"
U2NETP_URL = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx"


def install_editor(cfg, log=print):
    """Editor add-on: uses tools already on the PC when found, otherwise fetches portable ffmpeg + pandoc into runtime/, Python libs into
    runtime/pylibs and the small rembg model. LibreOffice / ImageMagick are system installs: detected, with install hints."""
    from . import editor
    root = config.root()
    rt = os.path.join(root, "runtime")
    sysn, mach = platform.system(), platform.machine().lower()
    if not editor.ffmpeg():
        url = FFMPEG_URLS["win"] if sysn == "Windows" else FFMPEG_URLS["linux-x86_64"] if sysn == "Linux" and mach in ("x86_64", "amd64") else None
        if url:
            log("  downloading ffmpeg (~90 MB) ...")
            arc = os.path.join(rt, "dl", os.path.basename(url))
            _download(url, arc)
            dst = os.path.join(rt, "ffmpeg")
            os.makedirs(dst, exist_ok=True)
            if arc.endswith(".zip"):
                with zipfile.ZipFile(arc) as z:
                    for n in z.namelist():
                        if n.endswith(("ffmpeg.exe", "ffprobe.exe")):
                            open(os.path.join(dst, os.path.basename(n)), "wb").write(z.read(n))
            else:
                import tarfile
                with tarfile.open(arc) as t:
                    for m in t.getmembers():
                        if os.path.basename(m.name) in ("ffmpeg", "ffprobe"):
                            f = t.extractfile(m)
                            p = os.path.join(dst, os.path.basename(m.name))
                            open(p, "wb").write(f.read())
                            os.chmod(p, 0o755)
        else:
            log("  ffmpeg: install it with your package manager (brew install ffmpeg / apt install ffmpeg)")
    if not editor.pandoc():
        plat = {"Windows": f"pandoc-{PANDOC_VER}-windows-x86_64.zip", "Linux": f"pandoc-{PANDOC_VER}-linux-amd64.tar.gz"}.get(sysn)
        if plat and (sysn == "Windows" or mach in ("x86_64", "amd64")):
            log("  downloading pandoc (~30 MB) ...")
            arc = os.path.join(rt, "dl", plat)
            _download(f"https://github.com/jgm/pandoc/releases/download/{PANDOC_VER}/{plat}", arc)
            dst = os.path.join(rt, "pandoc")
            os.makedirs(dst, exist_ok=True)
            if arc.endswith(".zip"):
                zipfile.ZipFile(arc).extractall(dst)
            else:
                import tarfile
                tarfile.open(arc).extractall(dst)
    lib = os.path.join(rt, "pylibs")
    need = [p for p, mod in zip(EDITOR_PIP, ("PIL", "openpyxl", "rembg", "onnxruntime")) if importlib.util.find_spec(mod) is None and not os.path.isdir(os.path.join(lib, mod))]
    if need:
        log("  installing " + ", ".join(need) + " ...")
        r = subprocess.run([_py_with_pip(), "-m", "pip", "install", "--quiet", "--target", lib] + need)
        if r.returncode:
            log("  (some Python packages failed; background removal may be unavailable)")
    m = os.path.join(root, "models", "rembg", "u2netp.onnx")
    if not os.path.exists(m):
        log("  downloading the rembg u2netp model (4.7 MB) ...")
        _download(U2NETP_URL, m)
    t = editor.tools(cfg)
    if not t["libreoffice"]:
        log("  LibreOffice not found: Office/PDF conversions use built-in fallbacks. Install it for full fidelity: " +
            ("winget install TheDocumentFoundation.LibreOffice" if sysn == "Windows" else "brew install --cask libreoffice" if sysn == "Darwin" else "sudo apt install libreoffice-writer libreoffice-calc"))
    if not t["imagemagick"]:
        log("  ImageMagick not found (optional, only for HEIC/odd formats): " + ("winget install ImageMagick.ImageMagick" if sysn == "Windows" else "brew/apt install imagemagick"))
def install_scan(cfg, log=print):
    from . import ocr
    lib = ocr.pylibs()
    if not os.path.isdir(os.path.join(lib, "rapidocr_onnxruntime")):
        log("  installing RapidOCR (onnxruntime, CPU) ...")
        subprocess.run([_py_with_pip(), "-m", "pip", "install", "--quiet", "--target", lib, "rapidocr_onnxruntime"], check=True)


def install_music(cfg, log=print):
    """MusicGen from Meta's official repos only (scripts/music_runner.py refuses anything else). Shares torch with Drama Video."""
    from . import music, videogen
    mc = cfg["engines"]["music"]
    want = [m for m in (mc.get("download") or []) if m in music.MODELS] or [music.recommend()[1]]
    for mid in want:
        if mid == "synth":
            continue
        lib = videogen.video_libs()
        if not os.path.isdir(os.path.join(lib, "transformers")) or not os.path.isdir(os.path.join(lib, "torch")):
            g = detect.gpu()
            idx = "https://download.pytorch.org/whl/cu126" if g and g.get("vendor") == "nvidia" else (None if sys.platform == "darwin" else "https://download.pytorch.org/whl/cpu")
            log("  installing torch + transformers ...")
            subprocess.run([_py_with_pip(), "-m", "pip", "install", "--quiet", "--target", lib, "torch"] + (["--index-url", idx] if idx else []), check=True)
            subprocess.run([_py_with_pip(), "-m", "pip", "install", "--quiet", "--target", lib, "transformers>=4.51", "huggingface_hub", "safetensors", "scipy", "sentencepiece"], check=True)
        elif not os.path.isdir(os.path.join(lib, "scipy")):
            subprocess.run([_py_with_pip(), "-m", "pip", "install", "--quiet", "--target", lib, "scipy"], check=True)
        m = music.MODELS[mid]
        log(f"  downloading {m['label']} from {m['repo']} (~{m['dl_gb']} GB) ...")
        env = dict(os.environ, PYTHONPATH=lib + os.pathsep + os.environ.get("PYTHONPATH", ""))
        subprocess.run([sys.executable, music.runner_path(), "download", m["repo"], music.models_dir()], check=True, env=env)
        mc["installed"] = sorted(set(mc.get("installed") or []) | {mid})
    mc["download"] = []


def install(names, vision="auto", log=print):
    """Install add-ons (names: list or 'auto'/'all'/'none'), then enable them in the config."""
    cfg = config.load_config()
    ram = detect.ram_gib()
    if names in ("auto", ["auto"]):
        names, var = recommend(ram, vision=vision)
    elif names in ("all", ["all"]):
        names, var = list(CATALOG), (vision if vision in VISION_MODELS else ("full" if ram >= 24 else "light"))
    elif names in ("none", ["none"], []):
        return []
    else:
        var = vision if vision in VISION_MODELS else ("full" if ram >= 24 else "light")
    names = [n for n in names if n in CATALOG]
    tot = sum(sizes(var)[n] for n in names)
    log(f"add-ons: {', '.join(names)}  (about {tot:.1f} GB to download)")
    for n in names:
        log(f"== add-on: {n} ==")
        e = ENGINE_FOR[n]
        if n == "light":
            pull_ollama([cfg["thinking"]["light_model"]])
        elif n == "coding":
            pull_ollama([cfg["engines"]["coding"]["local_model"]])
        elif n == "documents":
            pull_ollama([cfg["engines"]["documents"]["embed_model"] + ":latest"])
        elif n == "vision":
            cfg["engines"]["vision"]["local_model"] = VISION_MODELS[var][0]
            pull_ollama([VISION_MODELS[var][0]])
        elif n == "voice":
            install_voice(cfg)
        elif n == "image":
            install_image(cfg)
        elif n == "browser":
            install_browser(cfg)
        elif n == "video":
            install_video(cfg, log)
        elif n == "editor":
            install_editor(cfg, log)
        elif n == "meeting" and not config.addon_enabled(cfg, "voice"):
            install_voice(cfg)
            cfg["engines"]["voice"]["enabled"] = True
        elif n == "scan":
            install_scan(cfg, log)
        elif n == "music":
            install_music(cfg, log)
        if e:
            cfg["engines"][e]["enabled"] = True
        if n == "light":
            cfg["thinking"]["light_installed"] = True
    if "light" not in names and not cfg["thinking"].get("light_installed"):
        pass                                                           # light_model missing -> engines fall back to their own model
    config.save_config(cfg)
    return names


def enabled_summary(cfg):
    return {n: (config.addon_enabled(cfg, ENGINE_FOR[n]) if ENGINE_FOR[n] else bool(cfg["thinking"].get("light_installed"))) for n in CATALOG}
