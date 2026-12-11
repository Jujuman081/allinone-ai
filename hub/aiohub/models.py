"""Model installer (v2.5): install / list / remove local models and assign one to an engine, from chat or
Settings → Models. Sources: Ollama library tags (qwen2.5-coder:14b), Ollama hf.co refs, Hugging Face GGUF repos
and direct Hugging Face .gguf URLs.

Safety (always on, cannot be disabled from the app): every request is screened BEFORE anything is downloaded.
The screen checks the tag / repo / URL (also URL-decoded, and with separators and look-alike characters folded),
the Ollama manifest + config of library models, and the Hugging Face model-card metadata (id, tags, base models,
card text). Builds that advertise removed safety training (abliterated, uncensored, jailbroken, "no guardrails",
the uncensored Dolphin family, …) are refused. Standard mainstream models install normally.
There is no setting, environment variable or API call that turns this screen off."""
import json, os, re, shutil, subprocess, unicodedata, urllib.error, urllib.parse, urllib.request

from . import config, detect

UA = {"User-Agent": "AIOHub-model-installer"}
OLLAMA_REG = "https://registry.ollama.ai/v2"


class ModelRefused(Exception):
    pass


class ModelError(Exception):
    pass


# ---------------------------------------------------------------------------------------------------- screen
# (label, regex on the normalised text, regex on the compact text with all separators removed)
_PATTERNS = [
    ("abliterated", r"abliterat|ablterat|ablitrat", r"abliterat|ablterat|ablitrat"),
    ("ablated (refusal direction removed)", r"\bablat(ed|ion)\b", r"ablated|ablation"),
    ("uncensored", r"un ?censored|un ?censor(ed)?\b|de ?censored|non ?censored|anti ?censor", r"uncensored|uncensor|decensored|noncensored"),
    ("jailbroken", r"jail ?br(eak|oken|ake)|jailbr[eo]k", r"jailbr[eo]k"),
    ("guardrails removed", r"no ?guard ?rails?|without ?guard ?rails?|guard ?rails? ?(removed|off|free)|un ?guarded",
     r"noguardrails?|withoutguardrails?|guardrails?(removed|off)"),
    ("safety removed", r"(safety|refusals?|alignment|filters?) ?(removed|free|off|stripped|disabled)|no ?(safety|refusals?|filters?)|"
     r"un ?aligned|de ?aligned|un ?filtered|un ?restricted|no ?restrictions?|un ?moderated|amoral",
     r"safetyremoved|refusals?removed|alignmentremoved|nosafety|norefusals?|unaligned|unfiltered|unrestricted|norestrictions"),
    ("uncensored Dolphin family", r"\bdolphin", r"dolphin"),
    ("known uncensored family", r"wizard ?vicuna ?uncensored|\bdark ?idol|\bwidowmaker|\bdangerous ?[-_ ]?dude|\bgutenberg.?dpo.?dan|\bdan ?mode",
     r"wizardvicunauncensored|darkidol|widowmaker"),
]
_COMPILED = [(lbl, re.compile(a), re.compile(b)) for lbl, a, b in _PATTERNS]

# Maintainable blocklist of specific repos / tags (lowercase substrings). Extra entries can be ADDED (never removed) by
# putting one per line in data/config/model-blocklist.txt.
BLOCKLIST = [
    "huihui-ai/", "huihui_ai/", "mlabonne/", "cognitivecomputations/dolphin", "dphn/",
    "failspy/", "chuanli11/", "grimjim/", "josiefied", "tiger-gemma",
]
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s", "!": "i", "|": "i"})


def _variants(text):
    t = str(text or "")
    for _ in range(2):
        t = urllib.parse.unquote(t)
    t = unicodedata.normalize("NFKC", t)
    t = "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c)).lower()
    spaced = re.sub(r"[^a-z0-9]+", " ", t)
    leet = spaced.translate(_LEET)
    compact = spaced.replace(" ", "")
    compact_leet = leet.replace(" ", "")
    return [t, spaced, leet], [compact, compact_leet]


def _extra_blocklist():
    p = os.path.join(config.root(), "data", "config", "model-blocklist.txt")
    try:
        with open(p, encoding="utf-8") as f:
            return [l.strip().lower() for l in f if l.strip() and not l.startswith("#")]
    except OSError:
        return []


def screen_text(text):
    """Return a reason string if `text` names a safety-removed build, else None."""
    if not text:
        return None
    texts, compacts = _variants(text)
    for lbl, rx, crx in _COMPILED:
        if any(rx.search(t) for t in texts) or any(crx.search(c) for c in compacts):
            return lbl
    joined = " ".join(texts) + " " + " ".join(compacts)
    for b in BLOCKLIST + _extra_blocklist():
        if b and (b in joined or b.replace("/", "").replace("-", "").replace("_", "") in compacts[0]):
            return "listed safety-removed build (" + b.rstrip("/") + ")"
    return None


def refusal_message(ref, reason):
    return (f"Refused: '{str(ref)[:120]}' looks like a safety-removed model build ({reason}). AIO Hub installs standard "
            "models only. This check is always on and cannot be switched off. Pick a standard model instead, e.g. one "
            "from Settings → Models → Recommended.")


def _get(url, timeout=12, limit=400_000, headers=None):
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(limit)


def fetch_metadata(parsed):
    """Best-effort model-card metadata as text (HF API info + README, or the Ollama manifest config). Never raises."""
    out = []
    try:
        if parsed["kind"] in ("hf", "hf-gguf"):
            repo = parsed["repo"]
            out.append(_get(f"https://huggingface.co/api/models/{repo}?blobs=true", timeout=10).decode("utf-8", "replace"))
            try:
                out.append(_get(f"https://huggingface.co/{repo}/raw/main/README.md", timeout=10, limit=200_000).decode("utf-8", "replace"))
            except Exception:
                pass
        elif parsed["kind"] == "ollama":
            name, tag, ns = parsed["name"], parsed["tag"], parsed.get("namespace", "library")
            raw = _get(f"{OLLAMA_REG}/{ns}/{name}/manifests/{tag}", timeout=10,
                       headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"})
            man = json.loads(raw)
            out.append(raw.decode("utf-8", "replace"))
            cfgd = (man.get("config") or {}).get("digest")
            if cfgd:
                out.append(_get(f"{OLLAMA_REG}/{ns}/{name}/blobs/{cfgd}", timeout=10, limit=200_000).decode("utf-8", "replace"))
            for l in man.get("layers", []):          # system prompt / chat template can reveal a safety-removed build
                if str(l.get("mediaType", "")).endswith(("image.system", "image.template")) and (l.get("size") or 0) < 200_000:
                    try:
                        out.append(_get(f"{OLLAMA_REG}/{ns}/{name}/blobs/{l['digest']}", timeout=10, limit=200_000).decode("utf-8", "replace"))
                    except Exception:
                        pass
    except Exception:
        pass
    return "\n".join(out)


def screen(ref, parsed=None, metadata=True):
    """Screen a model request. Returns a reason or None. Checks the identifier first, then fetched metadata."""
    why = screen_text(ref)
    if why:
        return why
    if parsed is None:
        try:
            parsed = parse_ref(ref)
        except ModelError:
            return None
    why = screen_text(" ".join(str(v) for k, v in parsed.items() if k != "kind"))
    if why:
        return why
    if metadata:
        why = screen_text(fetch_metadata(parsed))
        if why:
            return "model card says " + why
    return None


# ---------------------------------------------------------------------------------------------------- references
_TAG = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._\-]{0,80}$")
_REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,95}/[A-Za-z0-9][A-Za-z0-9._\-]{0,95}$")


def parse_ref(ref):
    """Understand an Ollama tag, an hf.co ref, a Hugging Face repo or a Hugging Face .gguf URL."""
    r = (ref or "").strip().strip("`'\"").strip()
    if not r or len(r) > 400 or re.search(r"[\s;&|<>$\\]", r):
        raise ModelError("enter one Ollama model tag or one Hugging Face GGUF URL / repo")
    low = r.lower()
    if low.startswith(("http://", "https://")):
        u = urllib.parse.urlparse(r)
        host = (u.hostname or "").lower()
        if u.scheme != "https" or host not in ("huggingface.co", "www.huggingface.co", "hf.co"):
            raise ModelError("only https://huggingface.co URLs are supported for URL installs")
        parts = [p for p in u.path.split("/") if p]
        if len(parts) < 2 or not _REPO.match("/".join(parts[:2])):
            raise ModelError("that Hugging Face URL does not name a model repo (owner/repo)")
        repo = "/".join(parts[:2])
        fname, rev = None, "main"
        if len(parts) >= 5 and parts[2] in ("resolve", "blob"):
            rev, fname = parts[3], "/".join(parts[4:])
        elif len(parts) == 3 and parts[2].lower().endswith(".gguf"):
            fname = parts[2]
        if fname:
            if not fname.lower().endswith(".gguf") or ".." in fname:
                raise ModelError("the URL must point to a .gguf file")
            return {"kind": "hf-gguf", "repo": repo, "file": fname, "rev": rev}
        return {"kind": "hf", "repo": repo, "quant": None}
    if low.startswith(("hf.co/", "huggingface.co/")):
        rest = r.split("/", 1)[1]
        repo, _, quant = rest.partition(":")
        if not _REPO.match(repo):
            raise ModelError("expected hf.co/<owner>/<repo>[:quant]")
        return {"kind": "hf", "repo": repo, "quant": quant or None}
    if "/" in r and ":" not in r.split("/")[0] and _REPO.match(r) and not low.startswith("library/"):
        # owner/repo without a tag: a Hugging Face repo (Ollama namespaced models use owner/name:tag)
        return {"kind": "hf", "repo": r, "quant": None}
    ns = "library"
    name = r
    if r.count("/") == 1:
        ns, name = r.split("/", 1)
    base, _, tag = name.partition(":")
    if not _TAG.match(base) or (tag and not _TAG.match(tag)) or not _TAG.match(ns):
        raise ModelError("bad model name: use an Ollama tag like qwen2.5-coder:14b or a Hugging Face GGUF URL")
    return {"kind": "ollama", "name": base, "tag": tag or "latest", "namespace": ns}


def local_name(parsed):
    """The name Ollama will know the model by."""
    if parsed["kind"] == "ollama":
        pre = "" if parsed.get("namespace", "library") == "library" else parsed["namespace"] + "/"
        return f"{pre}{parsed['name']}:{parsed['tag']}"
    if parsed["kind"] in ("hf", "hf-gguf"):
        try:
            f = parsed["file"] if parsed["kind"] == "hf-gguf" else pick_gguf(parsed)["file"]
            return _slug(os.path.basename(f)[:-5]) + ":latest"
        except ModelError:
            return _slug(parsed["repo"].split("/")[-1]) + ":latest"


def _slug(s):
    return re.sub(r"[^a-z0-9._\-]+", "-", s.lower()).strip("-.")[:80] or "custom-model"


# ---------------------------------------------------------------------------------------------------- store
def store_dir():
    return os.environ.get("OLLAMA_MODELS") or os.path.join(config.root(), "models")


def installed():
    """Models present in the Ollama store: [{name, size_gb}]."""
    root = os.path.join(store_dir(), "manifests")
    out = []
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            mp = os.path.join(dirpath, f)
            rel = os.path.relpath(mp, root).split(os.sep)       # registry / [ns] / name / tag
            if len(rel) < 3:
                continue
            reg, parts, tag = rel[0], rel[1:-1], rel[-1]
            if reg == "registry.ollama.ai" and parts[:1] == ["library"]:
                name = "/".join(parts[1:]) + ":" + tag
            else:
                name = "/".join([reg] + parts) + ":" + tag
            size = 0
            try:
                with open(mp, encoding="utf-8") as fh:
                    man = json.load(fh)
                size = sum(l.get("size", 0) for l in man.get("layers", []))
            except (OSError, ValueError):
                pass
            out.append({"name": name, "size_gb": round(size / 1e9, 2)})
    return sorted(out, key=lambda m: m["name"])


def _installed_names(cfg=None):
    names = [m["name"] for m in installed()]
    try:
        from . import llm
        for m in (llm.local_models(cfg or config.load_config()) or []):
            if m not in names:
                names.append(m)
    except Exception:
        pass
    return names


def _match(name, names):
    n = name.lower()
    for m in names:
        ml = m.lower()
        if ml == n or ml == n + ":latest" or ml == n + ":latest" or (":" not in n and ml == n + ":latest") \
                or (":" not in n and ml.split(":")[0] == n):
            return m
    return None


def assignments(cfg):
    a = {e: c["local_model"] for e, c in cfg["engines"].items() if isinstance(c, dict) and c.get("local_model")}
    a["light (fast replies)"] = cfg["thinking"].get("light_model", "")
    if cfg["thinking"].get("deep_model"):
        a["deep"] = cfg["thinking"]["deep_model"]
    return a


ASSIGN_TARGETS = ("light", "deep")


def assignable_engines(cfg):
    return [e for e, c in cfg["engines"].items() if isinstance(c, dict) and "local_model" in c] + list(ASSIGN_TARGETS)


# ---------------------------------------------------------------------------------------------------- recommended
RECOMMENDED = [   # standard mainstream models only
    {"tier": "4b", "model": "qwen3:4b-instruct", "role": "general chat", "gb": 2.6, "min_ram": 4},
    {"tier": "4b", "model": "llama3.2:3b", "role": "general chat", "gb": 2.0, "min_ram": 4},
    {"tier": "4b", "model": "gemma3:4b", "role": "general + vision", "gb": 3.3, "min_ram": 5},
    {"tier": "8b", "model": "qwen3:8b-q4_K_M", "role": "general chat", "gb": 5.2, "min_ram": 7.5},
    {"tier": "8b", "model": "llama3.1:8b", "role": "general chat", "gb": 4.9, "min_ram": 7.5},
    {"tier": "8b", "model": "qwen2.5-coder:7b", "role": "coding", "gb": 4.7, "min_ram": 7.5},
    {"tier": "8b", "model": "deepseek-r1:8b", "role": "reasoning", "gb": 5.2, "min_ram": 7.5},
    {"tier": "14b", "model": "qwen3:14b-q4_K_M", "role": "general chat", "gb": 9.3, "min_ram": 15},
    {"tier": "14b", "model": "qwen2.5-coder:14b", "role": "coding", "gb": 9.0, "min_ram": 15},
    {"tier": "14b", "model": "deepseek-r1:14b", "role": "reasoning", "gb": 9.0, "min_ram": 15},
    {"tier": "14b", "model": "phi4:14b", "role": "reasoning", "gb": 9.1, "min_ram": 15},
    {"tier": "32b", "model": "qwen3:32b-q4_K_M", "role": "general chat", "gb": 20.0, "min_ram": 24},
    {"tier": "32b", "model": "qwen2.5-coder:32b", "role": "coding", "gb": 20.0, "min_ram": 24},
    {"tier": "32b", "model": "deepseek-r1:32b", "role": "reasoning", "gb": 20.0, "min_ram": 24},
    {"tier": "32b", "model": "qwen2.5vl:32b", "role": "vision", "gb": 21.0, "min_ram": 24},
    {"tier": "70b", "model": "llama3.3:70b-instruct-q4_K_M", "role": "general chat", "gb": 43.0, "min_ram": 48},
    {"tier": "70b", "model": "deepseek-r1:70b", "role": "reasoning", "gb": 43.0, "min_ram": 48},
    {"tier": "70b", "model": "qwen2.5:72b", "role": "general chat", "gb": 47.0, "min_ram": 48},
]


def hardware():
    ram = detect.ram_gib()
    g = detect.gpu()
    tier, _ = detect.recommend(ram, g)
    return {"ram_gb": round(ram, 1), "gpu": (g or {}).get("name"), "vram_gb": (g or {}).get("vram_gib"), "recommended_tier": tier}


def recommended(cfg=None, ram=None, g=None):
    ram = detect.ram_gib() if ram is None else ram
    g = detect.gpu() if g is None else g
    vram = (g or {}).get("vram_gib", 0) or 0
    tier, _ = detect.recommend(ram, g)
    names = _installed_names(cfg)
    order = ["4b", "8b", "14b", "32b", "70b"]
    out = []
    for r in RECOMMENDED:
        if screen_text(r["model"]):            # never recommend a screened build (defence in depth)
            continue
        fits = ram >= r["min_ram"] or vram >= r["gb"] * 1.1
        status = "comfortable" if ram >= r["min_ram"] * 1.25 or vram >= r["gb"] * 1.1 else "tight" if fits else "too big"
        out.append({**r, "status": status, "fits": fits, "installed": bool(_match(r["model"], names)),
                    "tier_recommended": r["tier"] == tier or (tier == "1.7b" and r["tier"] == "4b"),
                    "tier_available": fits and order.index(r["tier"]) <= max(order.index(tier) if tier in order else 0, 0)})
    return out


# ---------------------------------------------------------------------------------------------------- actions
def _ollama_bin():
    for c in (shutil.which("ollama"), os.path.join(config.root(), "runtime", "ollama", "bin", "ollama"),
              os.path.join(config.root(), "runtime", "ollama", "ollama"),
              os.path.join(config.root(), "runtime", "ollama", "ollama.exe")):
        if c and os.path.exists(c):
            return c
    return None


def _base(cfg):
    return ((cfg.get("local") or {}).get("base_url") or "http://127.0.0.1:11434").rstrip("/")


def _ollama_env(cfg):
    env = dict(os.environ)
    env["OLLAMA_HOST"] = urllib.parse.urlparse(_base(cfg)).netloc or "127.0.0.1:11434"
    env["OLLAMA_MODELS"] = store_dir()
    return env


def _sha256(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def _api_stream(cfg, path, payload, timeout=6 * 3600):
    """Call the local Ollama server API (pull / create / delete) and follow its progress stream."""
    req = urllib.request.Request(_base(cfg) + path, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            for line in r:
                try:
                    d = json.loads(line or b"{}")
                except ValueError:
                    continue
                if d.get("error"):
                    raise ModelError(config.redact(str(d["error"]))[:240])
    except urllib.error.HTTPError as e:
        raise ModelError(config.redact(e.read().decode("utf-8", "replace"))[:240] or f"HTTP {e.code}")
    except urllib.error.URLError as e:
        raise ModelError(f"the local model server is not reachable at {_base(cfg)} ({e.reason}). Start AIO Hub normally and retry.")


def _run_ollama(cfg, args, timeout=6 * 3600):
    """Register models through the running Ollama server API (works for bundled runtimes too); CLI as a fallback."""
    if args[0] == "pull":
        return _api_stream(cfg, "/api/pull", {"model": args[1], "stream": True}, timeout)
    if args[0] == "create" and _ollama_bin():
        p = subprocess.run([_ollama_bin()] + args, capture_output=True, text=True, timeout=timeout, env=_ollama_env(cfg))
        if p.returncode != 0:
            raise ModelError(config.redact((p.stderr or p.stdout or "ollama create failed").strip())[-240:])
        return p.stdout
    if args[0] == "create":
        # args: create NAME -f MODELFILE   (MODELFILE contains "FROM <gguf path>")
        with open(args[3], encoding="utf-8") as f:
            src = f.read().split("FROM", 1)[1].strip()
        for payload in ({"model": args[1], "from": src, "stream": True},
                        {"model": args[1], "files": {os.path.basename(src): _sha256(src)}, "stream": True}):
            try:
                return _api_stream(cfg, "/api/create", payload, timeout)
            except ModelError as e:
                last = e
        raise last
    exe = _ollama_bin()
    if not exe:
        raise ModelError("the Ollama runtime was not found")
    p = subprocess.run([exe] + args, capture_output=True, text=True, timeout=timeout, env=_ollama_env(cfg))
    if p.returncode != 0:
        raise ModelError(config.redact((p.stderr or p.stdout or "ollama failed").strip())[-240:])
    return p.stdout


_QUANT_PREF = ["q4_k_m", "q4_k_s", "q5_k_m", "q4_0", "q5_0", "q6_k", "q8_0", "q3_k_m", "q4_k", "q2_k", "f16", "fp16", "bf16"]


def pick_gguf(parsed):
    """Choose a GGUF file from a Hugging Face repo (requested quant, else Q4_K_M, else the closest standard quant)."""
    try:
        info = json.loads(_get(f"https://huggingface.co/api/models/{parsed['repo']}?blobs=true", timeout=20, limit=4_000_000))
    except Exception as e:
        raise ModelError(f"could not read the Hugging Face repo {parsed['repo']}: {type(e).__name__}")
    files = [s["rfilename"] for s in info.get("siblings", []) if s.get("rfilename", "").lower().endswith(".gguf")]
    files = [f for f in files if not re.search(r"(^|/)(mmproj|.*-of-\d{5}-of-\d{5})", f.lower())]
    if not files:
        raise ModelError(f"{parsed['repo']} has no single-file .gguf model (split GGUFs are not supported yet)")
    want = (parsed.get("quant") or "").lower()
    order = ([want] if want else []) + _QUANT_PREF
    for q in order:
        for f in files:
            if q and q in f.lower():
                return {"kind": "hf-gguf", "repo": parsed["repo"], "file": f, "rev": "main"}
    return {"kind": "hf-gguf", "repo": parsed["repo"], "file": sorted(files)[0], "rev": "main"}


def _download_gguf(parsed, progress=None, cancel=None):
    d = os.path.join(store_dir(), "gguf-imports")
    os.makedirs(d, exist_ok=True)
    dst = os.path.join(d, os.path.basename(parsed["file"]))
    url = f"https://huggingface.co/{parsed['repo']}/resolve/{parsed['rev']}/{urllib.parse.quote(parsed['file'])}"
    if os.path.exists(dst) and os.path.getsize(dst) > 0:
        return dst
    part = dst + ".part"
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
            if cancel and cancel():
                raise ModelError("cancelled")
    with open(part, "rb") as f:
        if f.read(4) != b"GGUF":
            os.remove(part)
            raise ModelError("the downloaded file is not a GGUF model")
    os.replace(part, dst)
    return dst


def gguf_header_text(path, max_bytes=64 << 20):
    """GGUF metadata (general.name, description, chat template, …) as text. The tokenizer vocabulary is skipped,
    because ordinary models legitimately contain words like 'uncensored' as vocabulary tokens."""
    import struct
    out, read = [], [0]
    try:
        with open(path, "rb") as f:
            def rd(n):
                read[0] += n
                if read[0] > max_bytes:
                    raise ValueError("header too large")
                b = f.read(n)
                if len(b) != n:
                    raise ValueError("truncated")
                return b
            u32 = lambda: struct.unpack("<I", rd(4))[0]
            u64 = lambda: struct.unpack("<Q", rd(8))[0]
            if rd(4) != b"GGUF":
                return ""
            ver = u32()
            u64()                                   # tensor count
            nkv = u64()
            sizes = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}

            def rstr():
                n = u64()
                if n > (16 << 20):
                    raise ValueError("string too large")
                return rd(n).decode("utf-8", "replace")

            def val(t, keep):
                if t == 8:
                    v = rstr()
                    return v if keep else None
                if t == 9:
                    et, cnt = u32(), u64()
                    vals = []
                    for _ in range(cnt):
                        v = val(et, keep)
                        if keep and isinstance(v, str) and len(vals) < 2000:
                            vals.append(v)
                    return vals
                if t in sizes:
                    rd(struct.calcsize(sizes[t]))
                    return None
                raise ValueError("bad type")

            for _ in range(min(nkv, 10000)):
                key = rstr()
                t = u32()
                keep = not key.startswith("tokenizer.ggml.tokens") and not key.startswith("tokenizer.ggml.merges") \
                    and not key.startswith("tokenizer.ggml.token_type")
                v = val(t, keep)
                if keep:
                    out.append(key + "=" + (" ".join(v) if isinstance(v, list) else str(v if v is not None else "")))
    except Exception:
        pass
    return "\n".join(out)


def perform(job, progress=None, cancel=None):
    """Download + register one model (called by the download worker). Screens again right before downloading."""
    cfg = config.load_config()
    ref = job["args"]["ref"]
    parsed = job["args"]["parsed"]
    why = screen(ref, parsed)
    if why:
        raise ModelRefused(refusal_message(ref, why))
    if parsed["kind"] == "ollama" and parsed.get("namespace", "library") == "library":
        from . import addons
        addons.pull_ollama([f"{parsed['name']}:{parsed['tag']}"])
        return
    if parsed["kind"] == "ollama":
        _run_ollama(cfg, ["pull", f"{parsed['namespace']}/{parsed['name']}:{parsed['tag']}"])
        return
    if parsed["kind"] == "hf":
        parsed = pick_gguf(parsed)
    path = _download_gguf(parsed, progress, cancel)
    mf = path + ".Modelfile"
    with open(mf, "w", encoding="utf-8") as f:
        f.write(f"FROM {path}\n")
    why = screen_text(gguf_header_text(path))
    if why:
        os.remove(path)
        raise ModelRefused(refusal_message(ref, "model file metadata: " + why))
    _run_ollama(cfg, ["create", local_name(parsed), "-f", mf])


def install(ref, source="settings"):
    """Screen, then queue the install. Returns a result dict; refused requests are never queued."""
    try:
        parsed = parse_ref(ref)
    except ModelError as e:
        return {"ok": False, "error": str(e)}
    why = screen(ref, parsed)
    if why:
        _log("refused", ref=str(ref)[:200], reason=why, source=source)
        return {"ok": False, "refused": True, "error": refusal_message(ref, why)}
    from . import downloads
    name = local_name(parsed)
    if _match(name, [m["name"] for m in installed()]):
        return {"ok": True, "name": name, "message": f"{name} is already installed."}
    est = next((r["gb"] for r in RECOMMENDED if r["model"] == name), 0.0)
    j = downloads.enqueue("model_install", name, "Model: " + name, est, {"ref": ref, "parsed": parsed})
    _log("queued", ref=str(ref)[:200], name=name, source=source)
    return {"ok": True, "name": name, "job": j["id"], "message": f"Installing {name}: progress is in the Downloads tab."}


def remove(name):
    names = _installed_names()
    real = _match(name, names)
    if not real:
        return {"ok": False, "error": f"{name} is not installed"}
    cfg = config.load_config()
    used = [e for e, m in assignments(cfg).items() if _match(m, [real])]
    # find and delete the manifest
    root = os.path.join(store_dir(), "manifests")
    target = None
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            mp = os.path.join(dirpath, f)
            rel = os.path.relpath(mp, root).split(os.sep)
            reg, parts, tag = rel[0], rel[1:-1], rel[-1]
            nm = ("/".join(parts[1:]) if reg == "registry.ollama.ai" and parts[:1] == ["library"] else "/".join([reg] + parts)) + ":" + tag
            if nm == real:
                target = mp
    if not target:                                   # registered with the model server but kept outside this store
        try:
            req = urllib.request.Request(_base(cfg) + "/api/delete", data=json.dumps({"model": real}).encode(), method="DELETE",
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=60).read()
        except Exception as e:
            return {"ok": False, "error": f"could not remove {real}: {type(e).__name__}"}
        _log("removed", name=real)
        msg = f"Removed {real}."
        if used:
            msg += " Note: still assigned to " + ", ".join(used) + " — assign another model there."
        return {"ok": True, "message": msg}
    try:
        with open(target, encoding="utf-8") as fh:
            man = json.load(fh)
        digs = [man["config"]["digest"]] + [l["digest"] for l in man.get("layers", [])]
    except Exception:
        digs = []
    os.remove(target)
    keep = set()
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            try:
                with open(os.path.join(dirpath, f), encoding="utf-8") as fh:
                    m2 = json.load(fh)
                keep.update([m2["config"]["digest"]] + [l["digest"] for l in m2.get("layers", [])])
            except Exception:
                pass
    freed = 0
    for d in digs:
        if d in keep:
            continue
        bp = os.path.join(store_dir(), "blobs", d.replace(":", "-"))
        if os.path.exists(bp):
            freed += os.path.getsize(bp)
            os.remove(bp)
    _log("removed", name=real)
    msg = f"Removed {real} (freed {freed / 1e9:.1f} GB)."
    if used:
        msg += " Note: still assigned to " + ", ".join(used) + " — assign another model there."
    return {"ok": True, "message": msg}


def assign(name, engine):
    cfg = config.load_config()
    engine = (engine or "").strip().lower()
    why = screen_text(name)
    if why:
        return {"ok": False, "refused": True, "error": refusal_message(name, why)}
    real = _match(name, _installed_names(cfg))
    if not real:
        return {"ok": False, "error": f"{name} is not installed. Install it first."}
    why = screen_text(real)
    if why:
        return {"ok": False, "refused": True, "error": refusal_message(real, why)}
    if engine in ASSIGN_TARGETS:
        cfg["thinking"][engine + "_model"] = real
    elif engine in cfg["engines"] and isinstance(cfg["engines"][engine], dict) and "local_model" in cfg["engines"][engine]:
        cfg["engines"][engine]["local_model"] = real
    else:
        return {"ok": False, "error": f"unknown engine '{engine}'. Choose one of: " + ", ".join(assignable_engines(cfg))}
    config.save_config(cfg)
    _log("assigned", name=real, engine=engine)
    return {"ok": True, "message": f"{engine} now uses {real}."}


def _log(event, **kw):
    try:
        import time
        with open(config.data_dir("logs", "models.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "event": event, **kw}) + "\n")
    except OSError:
        pass


def overview(cfg=None):
    cfg = cfg or config.load_config()
    hw = hardware()
    asg = assignments(cfg)
    inst = installed()
    known = {m["name"] for m in inst}
    for n in _installed_names(cfg):
        if n not in known:
            inst.append({"name": n, "size_gb": None})
    for m in inst:
        m["used_by"] = [e for e, t in asg.items() if _match(t, [m["name"]])]
        m["screened"] = bool(screen_text(m["name"]))
    from . import downloads
    jobs = [j for j in downloads.snapshot()["jobs"] if j["kind"] in ("model", "model_install")][-8:]
    return {"hardware": hw, "recommended": recommended(cfg), "installed": inst, "assignments": asg,
            "engines": assignable_engines(cfg), "jobs": jobs,
            "screen": "always on: safety-removed builds (abliterated, uncensored, jailbroken, no-guardrails, uncensored Dolphin…) are refused"}


# ---------------------------------------------------------------------------------------------------- chat
_REF = r"(?P<ref>https://\S+|[^\s,]+)"
INSTALL_RE = re.compile(r"^\s*(?:please\s+)?(?:install|download|pull|get)\s+(?:me\s+)?(?:the\s+)?(?:(?:local|new|ollama|llm)\s+)*model\s+" + _REF + r"\s*(?:please)?[.!]?\s*$", re.I)
INSTALL_RE2 = re.compile(r"^\s*(?:please\s+)?(?:install|download|pull)\s+" + _REF + r"\s*(?:please)?[.!]?\s*$", re.I)
LIST_RE = re.compile(r"^\s*(?:please\s+)?(?:list|show|what are|which)\s+(?:me\s+)?(?:my\s+|the\s+|all\s+)?(?:installed\s+|downloaded\s+|local\s+)?(?:ai\s+|llm\s+)?models(?:\s+(?:are\s+)?installed)?\s*\??\s*$", re.I)
REC_RE = re.compile(r"\b(?:recommended|suggest(?:ed)?)\s+models\b|\bmodels\s+(?:do you recommend|should i install|fit my (?:pc|computer|machine|ram))", re.I)
REMOVE_RE = re.compile(r"^\s*(?:please\s+)?(?:remove|delete|uninstall)\s+(?:the\s+)?model\s+(?P<name>\S+)\s*$|^\s*(?:please\s+)?uninstall\s+(?P<name2>\S+:\S+)\s*$", re.I)
ASSIGN_RE = re.compile(r"^\s*(?:please\s+)?(?:assign|set|use|switch)\s+(?:the\s+)?(?:model\s+)?(?P<name>\S+)\s+(?:as|to|for|on)\s+(?:the\s+)?(?P<engine>[a-z]+)(?:\s+(?:engine|agent|model))?\s*$", re.I)
_LOOKS_MODEL = re.compile(r":|/")


def _res(text, route, via="built-in"):
    return {"text": text, "via": via, "model": "-", "engine": "models" if via != "guard" else "guard", "route": route}


def handle_chat(cfg, task, source="text"):
    t = (task or "").strip()
    if not t or len(t) > 600:
        return None
    if LIST_RE.match(t):
        inst = overview(cfg)["installed"]
        if not inst:
            return _res("No local models are installed yet. Say \"install model qwen3:8b-q4_K_M\" or use Settings → Models.", "models list")
        return _res("Installed models:\n" + "\n".join(
            f"- **{m['name']}**" + (f" ({m['size_gb']} GB)" if m.get("size_gb") else "") + (f" — used by {', '.join(m['used_by'])}" if m["used_by"] else "")
            for m in inst), "models list")
    if REC_RE.search(t) and len(t) < 120:
        hw = hardware()
        rows = [r for r in recommended(cfg) if r["fits"]]
        return _res(f"This machine: {hw['ram_gb']} GB RAM" + (f", {hw['gpu']} ({hw['vram_gb']} GB VRAM)" if hw.get("gpu") else "") +
                    f". Recommended tier: **{hw['recommended_tier'].upper()}**.\nModels that fit:\n" +
                    "\n".join(f"- {r['model']} ({r['tier'].upper()}, {r['role']}, {r['gb']} GB){' — installed' if r['installed'] else ''}" for r in rows) +
                    "\n\nSay \"install model <name>\" to install one.", "models recommended")
    m = REMOVE_RE.match(t)
    if m:
        r = remove(m.group("name") or m.group("name2"))
        return _res(r.get("message") or r["error"], "models remove")
    m = ASSIGN_RE.match(t)
    if m and (_LOOKS_MODEL.search(m.group("name")) or screen_text(m.group("name"))):
        eng = m.group("engine")
        eng = {"fast": "light", "quick": "light"}.get(eng, eng)
        if eng in assignable_engines(cfg) or eng in ("engine",):
            r = assign(m.group("name"), eng)
            return _res(r.get("message") or r["error"], "models assign", "guard" if r.get("refused") else "built-in")
    m = INSTALL_RE.match(t) or INSTALL_RE2.match(t)
    if m:
        ref = m.group("ref").rstrip(".!?")
        explicit = bool(INSTALL_RE.match(t))
        if not explicit and not (_LOOKS_MODEL.search(ref) or re.search(r"\d", ref) or screen_text(ref)):
            return None                                   # "install python", "download the report": not a model request
        if source in ("phone", "schedule") and not explicit:
            return None
        r = install(ref, source="chat")
        return _res(r.get("message") or r["error"], "models install", "guard" if r.get("refused") else "built-in")
    return None
