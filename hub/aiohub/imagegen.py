"""Image maker backend. Local: stable-diffusion.cpp (sd) running SD-Turbo / SD 1.5 GGUF - Vulkan build on GPUs (works on a
GTX 1050 4 GB with VAE tiling), CPU build as fallback. Optional: OpenAI-compatible /images/generations API in hybrid/api mode.
Prompts are screened by guard.screen_image_prompt before anything runs."""
import base64, glob, json, os, re, subprocess, time, urllib.request
from . import config, guard
from .llm import LLMError, _post, engine_mode

EXE = ".exe" if os.name == "nt" else ""


def out_dir():
    return _mk(os.path.join(config.root(), "data", "outputs", "images"))


def _mk(p):
    os.makedirs(p, exist_ok=True)
    return p


def sd_binaries():
    """Ordered list of usable sd executables: gpu (vulkan/cuda) first, then cpu."""
    base = os.path.join(config.root(), "runtime", "sdcpp")
    out = []
    for kind in ("vulkan", "cuda", "cpu"):
        for name in ("sd-cli", "sd"):
            p = os.path.join(base, kind, name + EXE)
            if os.path.exists(p):
                out.append((kind, p))
                break
    return out


def model_path(cfg):
    m = cfg["engines"]["image"].get("model", "sd_turbo-f16-q8_0.gguf")
    return m if os.path.isabs(m) else os.path.join(config.root(), "models", "sd", m)


def local_available(cfg):
    return bool(sd_binaries()) and os.path.exists(model_path(cfg))


def _local(cfg, prompt, negative, seed, out):
    ic = cfg["engines"]["image"]
    bins = sd_binaries()
    pref = ic.get("backend", "auto")
    if pref in ("cpu", "vulkan", "cuda"):
        bins = [b for b in bins if b[0] == pref] or bins
    errs = []
    for kind, exe in bins:
        cmd = [exe, "-m", model_path(cfg), "-p", prompt, "-o", out, "--steps", str(ic.get("steps", 4)),
               "--cfg-scale", str(ic.get("cfg", 1.0)), "-W", str(ic.get("width", 512)), "-H", str(ic.get("height", 512)),
               "-s", str(seed), "--sampling-method", "euler_a", "-t", str(min(8, os.cpu_count() or 4)), "--vae-tiling"]
        if negative and float(ic.get("cfg", 1.0)) > 1.0:
            cmd += ["-n", negative]
        if kind != "cpu":
            cmd += ["--clip-on-cpu"]                 # keep the text encoder off the 4 GB GPU
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, cwd=os.path.dirname(exe))
        except subprocess.TimeoutExpired:
            errs.append(f"{kind}: timed out")
            continue
        if p.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 1000:
            return kind
        errs.append(f"{kind}: " + config.redact((p.stderr or p.stdout)[-200:]))
    raise LLMError("local image generation failed: " + " | ".join(errs) if errs else "local image runtime not installed")


def _api(cfg, prompt, out):
    api = config.api_settings()
    if not api["key"] or not api["image_model"]:
        raise LLMError("no image API configured (AIO_API_IMAGE_MODEL + key in data/config/api.env)")
    size = "%dx%d" % (int(cfg["engines"]["image"].get("width", 512)), int(cfg["engines"]["image"].get("height", 512)))
    r = _post(api["image_base_url"] + "/images/generations", {"model": api["image_model"], "prompt": prompt, "n": 1,
              "size": size, "response_format": "b64_json"}, headers={"Authorization": "Bearer " + api["key"]}, timeout=300)
    d = (r.get("data") or [{}])[0]
    if d.get("b64_json"):
        data = base64.b64decode(d["b64_json"])
    elif d.get("url"):
        with urllib.request.urlopen(d["url"], timeout=120) as u:
            data = u.read(20_000_000)
    else:
        raise LLMError("image API returned no image")
    with open(out, "wb") as f:
        f.write(data)
    return "api"


def clean_prompt(task):
    t = re.sub(r"^\s*(please\s+)?(can you\s+)?(draw|paint|generate|create|make|render|produce|design)\s+(me\s+)?(an?\s+)?(image|picture|photo|illustration|drawing|logo|artwork|painting)?\s*(of|showing|with)?\s*",
               "", task.strip(), flags=re.I)
    return (t or task).strip()[:500]


def generate(cfg, task, seed=None):
    """Returns dict(file, path, via, backend, seconds, prompt). Raises LLMError / ValueError(guardrail)."""
    bad = guard.screen_image_prompt(task)
    if bad:
        raise ValueError(guard.refusal(bad))
    prompt = clean_prompt(task)
    seed = int(seed if seed is not None else time.time()) % 2**31
    name = time.strftime("img-%Y%m%d-%H%M%S-") + str(seed % 1000) + ".png"
    out = os.path.join(out_dir(), name)
    mode = engine_mode(cfg, "image")
    api = config.api_settings()
    t0 = time.time()
    notes = []
    order = []
    if mode == "api":
        order = ["api"]
    elif mode == "local":
        order = ["local"]
    else:
        order = ["local", "api"] if api["key"] and api["image_model"] else ["local"]
    last = None
    for route in order:
        try:
            if route == "local":
                if not local_available(cfg):
                    raise LLMError("local image model not installed (add-on 'image')")
                backend = _local(cfg, prompt, "blurry, low quality, deformed", seed, out)
                via = "local"
            else:
                backend, via = _api(cfg, prompt, out), "api"
            return {"file": name, "path": out, "via": via, "backend": backend, "seconds": round(time.time() - t0, 1),
                    "prompt": prompt, "notes": notes}
        except LLMError as e:
            last = e
            notes.append(f"{route} failed: {str(e)[:160]}")
    raise last or LLMError("no image route available")
