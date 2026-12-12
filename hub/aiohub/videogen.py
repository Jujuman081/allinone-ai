"""Drama Video agent (v2.6): script / scene prompt -> short clips scene by scene -> one stitched MP4 (ffmpeg), with optional
local voiceover (Piper), subtitles and a small JUJUMAN watermark. Official, safety-intact open models only, picked per hardware tier:
LTX-Video 2B, Wan 2.1 1.3B / 14B, Wan 2.2 TI2V-5B / T2V-A14B (Lightricks / Wan-AI upstream repos). Low-end fallback: storyboard motion
(SD-Turbo stills + camera moves). Optional cloud mode: the official MiniMax H3 API (its open weights are 33B, multi-GPU and not licensed
in every country, so it is never downloaded). Every script and scene is screened by guard.screen_image_prompt before anything runs.
There is no setting that turns content filtering off and no non-official / safety-removed model can be selected."""
import json, os, re, shutil, subprocess, sys, time, urllib.request
from . import config, guard

GB = 1024 ** 3
MODELS = {
    "storyboard": {"label": "Storyboard motion (SD-Turbo stills + camera moves)", "repo": None, "params": 0.9, "te": 0, "dl_gb": 2.1,
                   "w": 768, "h": 432, "frames": 72, "fps": 24, "steps": 4, "min_ram": 4, "license": "SD-Turbo (Stability AI community)"},
    "ltx-2b": {"label": "LTX-Video 2B (v0.9.5)", "repo": "Lightricks/LTX-Video-0.9.5", "te_repo": None, "pipeline": "LTXPipeline", "i2v": "LTXImageToVideoPipeline",
               "params": 1.9, "te": 4.76, "hidden": 2048, "layers": 28, "sp": 32, "tp": 8, "cfg": 2, "w": 768, "h": 512, "frames": 97,
               "fps": 24, "steps": 30, "guidance": 3.0, "dl_gb": 25.4, "min_ram": 14, "license": "LTX-Video open weights licence"},
    "wan21-1.3b": {"label": "Wan 2.1 T2V 1.3B", "repo": "Wan-AI/Wan2.1-T2V-1.3B-Diffusers", "te_repo": "Wan-AI/Wan2.2-TI2V-5B-Diffusers",
                   "pipeline": "WanPipeline", "params": 1.3, "te": 5.7, "hidden": 1536, "layers": 30, "sp": 16, "tp": 4, "cfg": 2,
                   "w": 832, "h": 480, "frames": 81, "fps": 16, "steps": 30, "guidance": 5.0, "dl_gb": 17.6, "min_ram": 16, "license": "Apache-2.0"},
    "wan22-5b": {"label": "Wan 2.2 TI2V 5B (720p)", "repo": "Wan-AI/Wan2.2-TI2V-5B-Diffusers", "te_repo": None, "pipeline": "WanPipeline",
                 "i2v": "WanImageToVideoPipeline",
                 "params": 5.0, "te": 5.7, "hidden": 3072, "layers": 30, "sp": 32, "tp": 4, "cfg": 2, "w": 1280, "h": 704, "frames": 121,
                 "fps": 24, "steps": 40, "guidance": 5.0, "dl_gb": 34.2, "min_ram": 24, "license": "Apache-2.0"},
    "wan21-14b": {"label": "Wan 2.1 T2V 14B", "repo": "Wan-AI/Wan2.1-T2V-14B-Diffusers", "te_repo": "Wan-AI/Wan2.2-TI2V-5B-Diffusers",
                  "pipeline": "WanPipeline", "params": 14.0, "te": 5.7, "hidden": 5120, "layers": 40, "sp": 16, "tp": 4, "cfg": 2,
                  "w": 832, "h": 480, "frames": 81, "fps": 16, "steps": 40, "guidance": 5.0, "dl_gb": 69.0, "min_ram": 32, "license": "Apache-2.0"},
    "wan22-a14b": {"label": "Wan 2.2 T2V A14B (MoE, 27B total / 14B active)", "repo": "Wan-AI/Wan2.2-T2V-A14B-Diffusers", "te_repo": None,
                   "pipeline": "WanPipeline", "params": 14.0, "params_total": 27.0, "te": 5.7, "hidden": 5120, "layers": 40, "sp": 16, "tp": 4,
                   "cfg": 2, "w": 1280, "h": 720, "frames": 81, "fps": 16, "steps": 40, "guidance": 4.0, "dl_gb": 126.0, "min_ram": 64,
                   "license": "Apache-2.0"},
}
OFFICIAL_REPOS = {m["repo"] for m in MODELS.values() if m.get("repo")} | {m["te_repo"] for m in MODELS.values() if m.get("te_repo")}
TIERS = {
    "8gb":  {"label": "8 GB RAM", "primary": "storyboard", "alts": ["ltx-2b"],
             "note": "No local video diffusion model fits comfortably: the text encoder of every official model needs ~9.5-11 GB RAM by itself. "
                     "Storyboard motion locally (~20-90 s per scene); LTX-Video 2B can be downloaded but swaps to disk (very slow). Cloud API for real video."},
    "16gb": {"label": "16 GB RAM", "primary": "ltx-2b", "alts": ["wan21-1.3b", "storyboard"],
             "note": "LTX-Video 2B is the fastest official model; Wan 2.1 1.3B looks better but wants >= 8 GB VRAM to be practical."},
    "24gb": {"label": "24 GB RAM", "primary": "wan22-5b", "alts": ["wan21-1.3b", "ltx-2b", "storyboard"],
             "note": "Wan 2.2 TI2V-5B (720p/24 fps). Needs >= 8 GB VRAM for usable speed; runs at 480x272 on smaller GPUs."},
    "32gb": {"label": "32 GB RAM", "primary": "wan22-5b", "alts": ["wan21-14b", "wan21-1.3b", "ltx-2b", "storyboard"],
             "note": "Wan 2.2 5B at full 720p; Wan 2.1 14B with fp8 weight storage when the GPU has >= 16 GB VRAM."},
    "48gb+": {"label": "48 GB+ RAM (above 32)", "primary": "wan21-14b", "alts": ["wan22-a14b", "wan22-5b", "ltx-2b", "storyboard"],
              "note": "Wan 2.1 14B in bf16; Wan 2.2 A14B (best open Wan) from 64 GB RAM + 24 GB VRAM."},
}
CLOUD = {"label": "MiniMax H3 (official API, cloud)", "models": ("MiniMax-H3-Lite", "MiniMax-H3-Highspeed", "MiniMax-H3"),
         "note": "H3 open weights are 33B and need several datacentre GPUs; their licence also covers only the US/EU/UK/South Korea, "
                 "so AIO Hub never downloads them. The API is global and paid; MiniMax applies its own moderation."}
GPU_TFLOPS = [("1050", 0.7), ("1060", 1.4), ("1650", 1.0), ("1660", 1.6), ("2060", 6), ("2070", 8), ("2080", 10), ("3050", 6),
              ("3060", 10), ("3070", 15), ("3080", 22), ("3090", 28), ("4060", 15), ("4070", 22), ("4080", 35), ("4090", 60),
              ("5090", 80), ("a100", 80), ("h100", 150)]
PASCAL = re.compile(r"\b(gtx\s*10\d0|gtx\s*9\d0|mx\d{3}|quadro p\d+|titan x)\b", re.I)


def ram_tier(ram):
    return "48gb+" if ram >= 40 else "32gb" if ram >= 28 else "24gb" if ram >= 20 else "16gb" if ram >= 12 else "8gb"


def _tflops(g):
    if not g:
        return 0.25
    if g.get("vendor") == "apple":
        return 3.0
    n = (g.get("name") or "").lower()
    for k, v in GPU_TFLOPS:
        if k in n:
            return v
    v = g.get("vram_gib", 0)
    return 0.7 if v <= 4 else 6 if v <= 8 else 12 if v <= 12 else 25 if v <= 16 else 45


def calc(mid, ram, g, w=None, h=None, frames=None, steps=None):
    """Realistic memory need + speed for one model on one machine. Weights: fp32 4 B/param, bf16/fp16 2, fp8 storage 1
    (GGUF Q4 ~0.56 shown for comparison only: there is no official GGUF release). The text encoder runs first on the CPU (bf16)
    and is freed before the video model loads, so RAM peak = max(encoder, video model) + ~3 GB for the OS and the hub.
    Pascal GPUs (GTX 10xx) have no usable fp16/bf16 speed, so they compute in fp32."""
    m = MODELS[mid]
    vram = (g or {}).get("vram_gib", 0) if (g or {}).get("vendor") in ("nvidia", "apple") else 0
    pascal = bool(g and PASCAL.search(g.get("name", "")))
    w, h, frames, steps = w or m["w"], h or m["h"], frames or m["frames"], steps or m["steps"]
    if mid == "storyboard":
        return {"model": mid, "fits": ram >= 4, "mode": "gpu" if vram >= 3 else "cpu", "ram_peak_gb": 3.0, "vram_gb": 2.5,
                "w": w, "h": h, "seconds": round(frames / m["fps"], 1), "est_s_per_clip": 25 if vram >= 3 else 90,
                "precision": "q8 GGUF", "weights_gb": {}, "note": "still images with pan/zoom, not true motion"}
    p = m.get("params_total", m["params"]) * 1e9
    wts = {"fp32": p * 4 / GB, "bf16": p * 2 / GB, "fp8": p / GB, "q4 (no official file)": p * 0.56 / GB}
    te_gb = m["te"] * 1e9 * 2 / GB
    act = 1.5 + (w * h * frames) / (832 * 480 * 81) * 2.0
    prec = "fp32" if pascal else "bf16"
    if vram and vram >= wts[prec] + act:
        mode = "gpu"
    elif vram and vram >= wts["fp8"] + act and not pascal and m["params"] >= 5:
        mode, prec = "gpu-fp8", "fp8"
    elif vram >= 6:
        mode = "model-offload"
    elif vram >= 2:
        mode = "sequential-offload"
    else:
        mode, prec = "cpu", "bf16"
    model_ram = wts[prec] + (0.6 if mode in ("gpu", "gpu-fp8") else 1.0)
    ram_peak = max(te_gb, model_ram) + 3.0
    tokens = (w / m["sp"]) * (h / m["sp"]) * ((frames - 1) / m["tp"] + 1)
    flop = (2 * m["params"] * 1e9 * tokens + 4 * tokens ** 2 * m["hidden"] * m["layers"]) * m["cfg"] * steps
    tf = _tflops(g) if mode != "cpu" else 0.25
    eff = tf * (0.5 if mode == "sequential-offload" else 0.7 if mode == "model-offload" else 1.0)
    pcie = (wts[prec] / 6.0) * steps if mode == "sequential-offload" else 0
    est = flop / (eff * 1e12) + pcie + 20 + te_gb * 2 + (w * h * frames) / (832 * 480 * 81) * 40
    return {"model": mid, "fits": ram >= ram_peak, "mode": mode, "precision": prec, "ram_peak_gb": round(ram_peak, 1),
            "vram_gb": round(min(wts[prec] + act, vram) if mode.endswith("offload") else wts[prec] + act, 1),
            "weights_gb": {k: round(v, 1) for k, v in wts.items()}, "text_encoder_gb": round(te_gb, 1), "w": w, "h": h,
            "seconds": round((frames - 1) / m["fps"], 1), "est_s_per_clip": int(est)}


def low_vram_preset(mid, g):
    """Smaller default size on small GPUs so a clip finishes in minutes, not hours."""
    m = MODELS[mid]
    vram = (g or {}).get("vram_gib", 0)
    if mid == "wan22-5b" and 8 <= vram < 16:
        return {"w": 832, "h": 480, "frames": 81}
    if mid == "storyboard" or vram >= 8:
        return {}
    if mid == "ltx-2b":
        return {"w": 512, "h": 320, "frames": 49}
    return {"w": 480, "h": 272, "frames": 33 if m["fps"] == 16 else 49}


def recommend(ram=None, g=None):
    from . import detect
    ram = detect.ram_gib() if ram is None else ram
    g = detect.gpu() if g is None else g
    tier = ram_tier(ram)
    pick = TIERS[tier]["primary"]
    vram = (g or {}).get("vram_gib", 0)
    if tier == "16gb" and vram >= 8:
        pick = "wan21-1.3b"
    if tier in ("24gb", "32gb") and vram < 6:
        pick = "ltx-2b"
    if tier == "48gb+" and vram < 16:
        pick = "wan22-5b"
    return tier, pick


TYPICAL = {"8gb": (8, None), "16gb": (16, {"name": "GTX 1050", "vram_gib": 4, "vendor": "nvidia"}),
           "24gb": (24, {"name": "RTX 3060", "vram_gib": 12, "vendor": "nvidia"}),
           "32gb": (32, {"name": "RTX 4070", "vram_gib": 12, "vendor": "nvidia"}),
           "48gb+": (64, {"name": "RTX 4090", "vram_gib": 24, "vendor": "nvidia"})}


def table(ram=None, g=None):
    """Every tier with its models, calculated for THIS machine and for the tier's typical machine."""
    from . import detect
    ram = detect.ram_gib() if ram is None else ram
    g = detect.gpu() if g is None else g
    mine, pick = recommend(ram, g)
    out = []
    for t, d in TIERS.items():
        tr, tg = TYPICAL[t]
        models = [{"id": mid, "label": MODELS[mid]["label"], "repo": MODELS[mid].get("repo"), "download_gb": MODELS[mid]["dl_gb"],
                   "license": MODELS[mid]["license"], "here": calc(mid, ram, g, **low_vram_preset(mid, g)),
                   "typical": calc(mid, tr, tg, **low_vram_preset(mid, tg))} for mid in [d["primary"]] + d["alts"]]
        out.append({"tier": t, "label": d["label"], "primary": d["primary"], "note": d["note"], "models": models, "detected": t == mine,
                    "download_gb": round(MODELS[d["primary"]]["dl_gb"], 1)})
    return {"detected_tier": mine, "pick": pick, "ram_gb": ram, "gpu": g, "tiers": out, "cloud": CLOUD}


# ---------------------------------------------------------------------------------------------- script -> scenes
HEAD = re.compile(r"^\s*(?:#+\s*)?(scene\s*\d+[^\n]*|(?:int|ext|int/ext)\.[^\n]*)$", re.I | re.M)
DIALOG = re.compile(r"^\s*([A-Z][A-Za-z .'-]{0,30})\s*(?:\([^)]*\))?\s*:\s*(.+)$")


def parse(script):
    """Returns {style, characters{name: description}, scenes[{title, visual, lines[(speaker, text)]}]}."""
    text = (script or "").strip()
    style, chars = "", {}
    m = re.search(r"^\s*style\s*:\s*(.+)$", text, re.I | re.M)
    if m:
        style = m.group(1).strip()
        text = text.replace(m.group(0), "")
    cm = re.search(r"^\s*characters?\s*:\s*\n((?:\s*[-*]\s*[A-Z][\w .'-]{0,30}\s*[:\-]\s*.+\n?)+)", text, re.I | re.M)
    if cm:
        for line in cm.group(1).splitlines():
            mm = re.match(r"\s*[-*]\s*([A-Z][\w .'-]{0,30}?)\s*[:\-]\s*(.+)", line)
            if mm:
                chars[mm.group(1).strip()] = mm.group(2).strip()
        text = text.replace(cm.group(0), "\n")
    heads = list(HEAD.finditer(text))
    if heads:
        blocks = [(h.group(1).strip(), text[h.end():(heads[i + 1].start() if i + 1 < len(heads) else len(text))]) for i, h in enumerate(heads)]
    else:
        blocks = [(f"Scene {i + 1}", p) for i, p in enumerate(p for p in re.split(r"\n\s*\n", text) if p.strip())]
    scenes = []
    for title, body in blocks:
        vis, lines = [], []
        for ln in body.strip().splitlines():
            d = DIALOG.match(ln)
            if d and d.group(1).strip().lower() not in ("style", "characters", "character", "scene"):
                lines.append((d.group(1).strip(), d.group(2).strip()))
            elif ln.strip():
                vis.append(ln.strip())
        visual = " ".join(vis) or ("" if re.match(r"scene\s*\d+\W*$", title, re.I) else title) or " ".join(t for _, t in lines)
        if visual or lines:
            scenes.append({"title": title, "visual": visual, "lines": lines})
    return {"style": style, "characters": chars, "scenes": scenes}


def scene_prompt(story, sc):
    """Same style + same character descriptions in every scene keeps the look consistent across clips."""
    said = sc["visual"] + " " + " ".join(s for s, _ in sc["lines"])
    who = [f"{n}: {d}" for n, d in story["characters"].items() if re.search(r"\b" + re.escape(n) + r"\b", said, re.I)]
    parts = [story["style"] or "cinematic drama, film still, natural light", sc["visual"]] + (["Characters - " + "; ".join(who)] if who else [])
    return ". ".join(p.strip(" .") for p in parts if p)[:900]


def expand_with_brain(cfg, idea, n=4):
    """A one-line idea becomes a short scene list through the brain model; on any failure the idea is one scene."""
    from . import llm
    try:
        r = llm.complete(cfg, "brain", [{"role": "user", "content":
              f"Write a {n}-scene short drama for a text-to-video model from this idea: {idea}\nFormat exactly:\nStyle: ...\nCharacters:\n- Name: look\n"
              "Scene 1\n<one sentence of visible action>\nName: <one short line of dialogue>\n(blank line between scenes). Keep it safe for work."}],
              max_tokens=700, mode="light")
        st = parse(r["text"])
        if len(st["scenes"]) >= 2:
            return st
    except Exception:
        pass
    return parse(idea)


# ---------------------------------------------------------------------------------------------- generation backends
def out_dir():
    p = os.path.join(config.root(), "data", "outputs", "videos")
    os.makedirs(p, exist_ok=True)
    return p


def ffmpeg():
    for c in (os.path.join(config.root(), "runtime", "ffmpeg", "ffmpeg" + (".exe" if os.name == "nt" else "")), shutil.which("ffmpeg")):
        if c and os.path.exists(c):
            return c
    return None


def _ff(args, timeout=1800):
    p = subprocess.run([ffmpeg(), "-y", "-hide_banner", "-loglevel", "error"] + args, capture_output=True, text=True, timeout=timeout)
    if p.returncode:
        raise RuntimeError("ffmpeg: " + (p.stderr or "")[-300:])


def stub_clip(prompt, out, w, h, seconds, n):
    """Test / dry-run generator: a coloured card per scene (no model)."""
    colors = ["0x2b3a55", "0x553a2b", "0x2b5540", "0x4a2b55"]
    _ff(["-f", "lavfi", "-i", f"color=c={colors[n % 4]}:s={w}x{h}:d={seconds}:r=24", "-pix_fmt", "yuv420p", out])
    return out


def storyboard_clip(cfg, prompt, out, w, h, seconds, seed):
    from . import imagegen
    g = imagegen.generate(cfg, prompt, seed=seed)
    fr = int(seconds * 24)
    zs = round(0.18 / max(fr, 1), 6)          # one slow push-in spread over the whole clip (so long narrated scenes never freeze)
    _ff(["-loop", "1", "-i", g["path"], "-vf", f"scale={w * 2}:-2,zoompan=z='min(zoom+{zs},1.18)':x='iw/2-(iw/zoom/2)':"
         f"y='ih/2-(ih/zoom/2)':d={fr}:s={w}x{h}:fps=24,format=yuv420p", "-frames:v", str(fr), out])
    return out


def video_libs():
    return os.path.join(config.root(), "runtime", "videolibs")


def runner_path():
    return os.path.join(os.path.dirname(config.HUB_DIR), "scripts", "video_runner.py")


def local_clips(cfg, mid, prompts, outs, preset, seed, progress=None, images=None, seeds=None):
    """images: optional keyframe per clip (image-to-video where the model has an official I2V pipeline); seeds: per-clip seeds."""
    m = MODELS[mid]
    spec = {"repo": m["repo"], "te_repo": m.get("te_repo"), "pipeline": m["pipeline"], "cache": models_dir(),
            "w": preset["w"], "h": preset["h"], "frames": preset["frames"], "fps": m["fps"], "steps": preset.get("steps", m["steps"]),
            "guidance": m["guidance"], "mode": preset["mode"], "precision": preset["precision"], "seed": seed,
            "negative": "low quality, blurry, distorted, watermark, text", "i2v": m.get("i2v") if images else None,
            "scenes": [{"prompt": p, "out": o, **({"image": images[i]} if images else {}), **({"seed": seeds[i]} if seeds else {})}
                       for i, (p, o) in enumerate(zip(prompts, outs))]}
    sp = os.path.join(out_dir(), ".spec-%d.json" % os.getpid())
    with open(sp, "w") as f:
        json.dump(spec, f)
    env = dict(os.environ, PYTHONPATH=video_libs() + os.pathsep + os.environ.get("PYTHONPATH", ""), HF_HUB_OFFLINE="1")
    p = subprocess.Popen([sys.executable, runner_path(), "generate", sp], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    tail = []
    for line in p.stdout:
        tail = (tail + [line.strip()])[-8:]
        if progress and line.startswith("{"):
            try:
                progress(json.loads(line))
            except ValueError:
                pass
    p.wait()
    os.remove(sp)
    if p.returncode or not all(os.path.exists(o) for o in outs):
        raise RuntimeError("local video model failed: " + config.redact(" | ".join(tail))[-400:])


def video_api_settings():
    s = {}
    path = os.path.join(config.root(), "data", "config", "api.env")
    if os.path.exists(path):
        for ln in open(path, encoding="utf-8"):
            k, _, v = ln.strip().partition("=")
            if k.startswith("AIO_VIDEO_API_"):
                s[k] = v.strip().strip('"')
    for k in ("AIO_VIDEO_API_KEY", "AIO_VIDEO_API_MODEL", "AIO_VIDEO_API_BASE_URL"):
        if os.environ.get(k):
            s[k] = os.environ[k]
    key = s.get("AIO_VIDEO_API_KEY", "")
    return {"key": "" if "REPLACE_ME" in key else key, "model": s.get("AIO_VIDEO_API_MODEL", "MiniMax-H3-Lite"),
            "base_url": s.get("AIO_VIDEO_API_BASE_URL", "https://api.minimax.io").rstrip("/")}


def api_clip(prompt, out, seconds, timeout=1800, poll=10):
    """Official MiniMax video API (v2): create task, poll, download the MP4."""
    a = video_api_settings()
    if not a["key"]:
        raise RuntimeError("no video API key (AIO_VIDEO_API_KEY in data/config/api.env)")
    hdr = {"Authorization": "Bearer " + a["key"], "Content-Type": "application/json"}
    body = json.dumps({"model": a["model"], "content": [{"type": "text", "text": prompt}], "resolution": "768P",
                       "duration": max(4, min(15, int(round(seconds)))), "ratio": "16:9"}).encode()
    with urllib.request.urlopen(urllib.request.Request(a["base_url"] + "/v2/video_generation", body, hdr), timeout=60) as r:
        tid = json.load(r).get("task_id")
    if not tid:
        raise RuntimeError("video API returned no task id")
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(poll)
        with urllib.request.urlopen(urllib.request.Request(f"{a['base_url']}/v2/query/video_generation/{tid}", headers=hdr), timeout=60) as r:
            t = json.load(r).get("task", {})
        if t.get("status") == "succeeded":
            with urllib.request.urlopen(t["content"]["url"], timeout=300) as u, open(out, "wb") as f:
                f.write(u.read(500_000_000))
            return out
        if t.get("status") in ("failed", "cancelled", "canceled"):
            raise RuntimeError("video API task " + t.get("status") + ": " + str(t.get("error", ""))[:200])
    raise RuntimeError("video API timed out")


# ---------------------------------------------------------------------------------------------- assembly
def _dur(path):
    if not path:
        return 0.0
    probe = shutil.which("ffprobe") or ffmpeg().replace("ffmpeg", "ffprobe")
    p = subprocess.run([probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path], capture_output=True, text=True)
    try:
        return float(p.stdout.strip())
    except ValueError:
        return 0.0


def _ts(s):
    return "%02d:%02d:%02d,%03d" % (s // 3600, s % 3600 // 60, int(s % 60), int(s * 1000) % 1000)


def assemble(clips, out, w, h, narr=None, subs=None, watermark=True, burn_subs=False):
    """Normalise every clip (size, 24 fps), hold the last frame while its narration runs, add voice, subtitles
    (soft track, or burned in) and the small JUJUMAN watermark (toggle: engines.video.watermark)."""
    tmp = out + ".parts"
    os.makedirs(tmp, exist_ok=True)
    norm, t, srt = [], 0.0, []
    for i, c in enumerate(clips):
        a = (narr or [None] * len(clips))[i]
        d = max(_dur(c), _dur(a) + 0.4 if a else 0)
        vf = f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,fps=24,tpad=stop_mode=clone:stop_duration=30,format=yuv420p"
        args = ["-i", c] + (["-i", a] if a else ["-f", "lavfi", "-i", "anullsrc=r=22050:cl=mono"])
        o = os.path.join(tmp, "n%03d.mp4" % i)
        _ff(args + ["-map", "0:v", "-map", "1:a", "-vf", vf, "-af", "apad", "-t", "%.2f" % d, "-c:v", "libx264", "-preset", "veryfast",
                    "-crf", "20", "-c:a", "aac", "-ar", "44100", "-ac", "1", o])
        norm.append(o)
        if subs and subs[i]:
            srt.append(f"{len(srt) + 1}\n{_ts(t + 0.1)} --> {_ts(t + d - 0.1)}\n{subs[i]}\n")
        t += d
    lst = os.path.join(tmp, "list.txt")
    with open(lst, "w") as f:
        f.writelines(f"file '{os.path.abspath(n)}'\n" for n in norm)
    joined = os.path.join(tmp, "joined.mp4")
    _ff(["-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", joined])
    srt_path = None
    if srt:
        srt_path = os.path.splitext(out)[0] + ".srt"
        with open(srt_path, "w", encoding="utf-8") as f:
            f.write("\n".join(srt))
    vf = []
    if watermark:
        # v2.8: top-right, so it can never sit on the subtitles (which are drawn at the bottom)
        vf.append("drawtext=text='JUJUMAN':fontcolor=white@0.55:fontsize=h/28:x=w-tw-14:y=12:shadowcolor=black@0.4:shadowx=1:shadowy=1")
    if burn_subs and srt_path:
        vf.append("subtitles='%s'" % srt_path.replace("\\", "/").replace(":", "\\:").replace("'", "\\'"))
    soft = bool(srt_path and not burn_subs)
    args = ["-i", joined] + (["-i", srt_path] if soft else []) + ["-map", "0:v", "-map", "0:a"] + (["-map", "1:s"] if soft else [])
    args += (["-vf", ",".join(vf), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20"] if vf else ["-c:v", "copy"]) + ["-c:a", "copy"]
    if soft:
        args += ["-c:s", "mov_text"]
    try:
        _ff(args + ["-movflags", "+faststart", out])
    except RuntimeError:
        if not watermark:
            raise
        return assemble(clips, out, w, h, narr, subs, watermark=False, burn_subs=burn_subs)   # ffmpeg without drawtext
    shutil.rmtree(tmp, ignore_errors=True)
    return srt_path


# ---------------------------------------------------------------------------------------------- install state + entry point
def models_dir():
    p = os.path.join(config.root(), "models", "video")
    os.makedirs(p, exist_ok=True)
    return p


def installed(cfg):
    return [m for m in (cfg["engines"].get("video", {}).get("installed") or []) if m in MODELS]


def local_ready(cfg, mid):
    if mid == "storyboard":
        from . import imagegen
        return imagegen.local_available(cfg)
    return mid in installed(cfg) and os.path.isdir(os.path.join(video_libs(), "diffusers"))


def choose(cfg, g=None):
    """(route, model): settings override > hardware pick > other installed > storyboard > cloud API."""
    vc = cfg["engines"]["video"]
    mode = vc.get("mode", "auto")
    if mode == "api":
        return "api", video_api_settings()["model"]
    if mode == "test":
        return "stub", "stub"
    if mode == "storyboard":
        return "storyboard", "storyboard"
    _, pick = recommend(g=g)
    want = vc.get("model", "auto")
    for mid in ([want] if want in MODELS else []) + [pick] + installed(cfg) + ["storyboard"]:
        if local_ready(cfg, mid):
            return ("storyboard" if mid == "storyboard" else "local"), mid
    if video_api_settings()["key"] and mode == "auto":
        return "api", video_api_settings()["model"]
    raise RuntimeError("no video model installed yet: open Settings -> Drama Video and download a tier (or run: aio-hub video install)")


def make(cfg, task, progress=None, g=None, **kw):
    """Script / idea -> one MP4. Returns dict(file, path, srt, route, model, scenes, seconds, duration, notes)."""
    from . import detect, models as model_screen
    bad = guard.screen_image_prompt(task)
    if bad:
        raise ValueError(guard.refusal(bad))
    if model_screen.screen_text(task):
        raise ValueError("I only use the official, safety-intact video models. Versions with content restrictions removed are not "
                         "available, and the content filter cannot be turned off.")
    vc = cfg["engines"]["video"]
    if vc.get("movie", True) and not kw.get("classic"):
        from . import movie                     # v2.8 movie mode: shots, character voices, sound design, titles / credits
        return movie.make(cfg, task, progress=progress, g=g, runtime=kw.get("runtime"), shotlist=kw.get("shotlist"))
    story = parse(task)
    if len(story["scenes"]) < 2 and len(task) < 400 and vc.get("expand", True) and vc.get("mode") != "test":
        story = expand_with_brain(cfg, task)
    story["scenes"] = story["scenes"][: int(vc.get("max_scenes", 6))]
    if not story["scenes"]:
        raise ValueError("Give me a scene or a short script to film.")
    prompts = [scene_prompt(story, s) for s in story["scenes"]]
    for p in prompts + [" ".join(t for s in story["scenes"] for _, t in s["lines"])]:
        bad = guard.screen_image_prompt(p)
        if bad:
            raise ValueError(guard.refusal(bad))
    route, mid = choose(cfg, g)
    pre = {"w": 640, "h": 360, "frames": 49}
    if route == "local":
        g = detect.gpu() if g is None else g
        pre = {**{k: MODELS[mid][k] for k in ("w", "h", "frames")}, **low_vram_preset(mid, g)}
        c = calc(mid, detect.ram_gib(), g, **pre)
        pre.update(mode=vc.get("offload") if vc.get("offload", "auto") != "auto" else c["mode"], precision=c["precision"])
    elif route == "storyboard":
        pre = {"w": 768, "h": 432, "frames": 72}
    elif route == "api":
        pre = {"w": 1280, "h": 720, "frames": 121}
    seed = int(vc.get("seed") or 1234)
    stamp = time.strftime("drama-%Y%m%d-%H%M%S-") + "%03d" % (int(time.time() * 1000) % 1000)
    work = os.path.join(out_dir(), stamp + ".work")
    os.makedirs(work, exist_ok=True)
    secs = max(2.0, (pre["frames"] - 1) / 24)
    clips = [os.path.join(work, "c%03d.mp4" % i) for i in range(len(prompts))]
    t0, notes = time.time(), []
    narr = None
    if route == "storyboard" and vc.get("voiceover", True):
        narr = _voice(cfg, story, work, notes)         # voice first: each still's camera move lasts as long as its narration
    if route == "local":
        local_clips(cfg, mid, prompts, clips, pre, seed, progress)
    else:
        for i, (p, o) in enumerate(zip(prompts, clips)):
            if progress:
                progress({"scene": i + 1, "of": len(prompts), "route": route})
            if route == "stub":
                stub_clip(p, o, pre["w"], pre["h"], secs, i)
            elif route == "storyboard":
                a = narr[i] if narr else None
                storyboard_clip(cfg, p, o, pre["w"], pre["h"], max(secs, _dur(a) + 0.4 if a else 0), seed)
            else:
                api_clip(p, o, secs)
    subs = [" ".join(f"{s}: {t}" for s, t in sc["lines"]) or None for sc in story["scenes"]]
    if narr is None and vc.get("voiceover", True):
        narr = _voice(cfg, story, work, notes)
    out = os.path.join(out_dir(), stamp + ".mp4")
    srt = assemble(clips, out, pre["w"] // 2 * 2, pre["h"] // 2 * 2, narr, subs if vc.get("subtitles", True) else None,
                   watermark=vc.get("watermark", True), burn_subs=vc.get("burn_subtitles", False))
    shutil.rmtree(work, ignore_errors=True)
    return {"file": os.path.basename(out), "path": out, "srt": srt and os.path.basename(srt), "route": route, "model": mid,
            "scenes": len(prompts), "seconds": round(time.time() - t0, 1), "duration": round(_dur(out), 1), "notes": notes}


def _voice(cfg, story, work, notes):
    from . import voice
    if not voice.tts_available(cfg):
        notes.append("voiceover skipped: install the Voice add-on for local Piper narration")
        return None
    out = []
    for i, sc in enumerate(story["scenes"]):
        text = " ".join(t for _, t in sc["lines"])
        if not text:
            out.append(None)
            continue
        p = os.path.join(work, "v%03d.wav" % i)
        with open(p, "wb") as f:
            f.write(voice.synthesize(cfg, text))
        out.append(p)
    return out
