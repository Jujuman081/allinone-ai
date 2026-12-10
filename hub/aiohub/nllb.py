"""Dedicated translation model for Hausa, Yoruba and Igbo (optional download): Meta's NLLB-200 distilled, converted for CTranslate2
(int8, CPU). ~0.7 GB (600M) or ~1.5 GB (1.3B); runs inside the hub process next to the chat models.

Licence: NLLB-200 is CC-BY-NC-4.0 (non-commercial). It is never bundled: you choose to download it, from the Hugging Face repos listed in CATALOG.
Why a separate model: a general 8B chat model writes plausible-looking but wrong Hausa/Yoruba/Igbo; a translation model trained on 200 languages is far better."""
import hashlib, os, re, threading

from . import config

# (repo, size in bytes, sha256 from the Hugging Face file listing; None = not pinned)
CATALOG = {
    "600m": {"repo": "JustFrederik/nllb-200-distilled-600M-ct2-int8", "gb": 0.7, "ram_gb": 1.2, "label": "NLLB-200 distilled 600M (int8)",
             "files": {"model.bin": (622595991, "ed1beaf75134de7505315a5223162f56acff397eff6b50638a500d3936fe707b"), "config.json": (159, None),
                       "shared_vocabulary.txt": (2568098, None),
                       "tokenizer.json": (17331176, "e316b82de11d0f951f370943b3c438311629547285129b0b81dadabd01bca665")}},
    "1.3b": {"repo": "OpenNMT/nllb-200-distilled-1.3B-ct2-int8", "gb": 1.5, "ram_gb": 2.2, "label": "NLLB-200 distilled 1.3B (int8, better quality)",
             "files": {"model.bin": (1377755738, "89dc4b9eb7f4dcd3ff36023c9b1c55fcecb47ddc0df97ab31b068ef9cf194940"), "config.json": (1071, None),
                       "shared_vocabulary.json": (5921176, None),
                       "tokenizer.json": (17331176, "e316b82de11d0f951f370943b3c438311629547285129b0b81dadabd01bca665")}},
}
CODES = {"en": "eng_Latn", "fr": "fra_Latn", "ar": "arb_Arab", "ha": "hau_Latn", "yo": "yor_Latn", "ig": "ibo_Latn",
         "es": "spa_Latn", "pt": "por_Latn", "de": "deu_Latn", "sw": "swh_Latn"}          # Nigerian Pidgin is not an NLLB language
LICENCE = "NLLB-200 is licensed CC-BY-NC-4.0 (non-commercial use only)."
_LOCK = threading.Lock()
_CACHE = {}


def model_dir(size):
    return os.path.join(config.root(), "models", "nllb", size)


def installed(size):
    d = model_dir(size)
    return size in CATALOG and all(os.path.exists(os.path.join(d, f)) for f in CATALOG[size]["files"])


def installed_sizes():
    return [s for s in CATALOG if installed(s)]


def best_installed(prefer=None):
    sizes = installed_sizes()
    if prefer in sizes:
        return prefer
    return "1.3b" if "1.3b" in sizes else ("600m" if "600m" in sizes else None)


def deps_ok():
    try:
        _libs()
        import ctranslate2, tokenizers  # noqa: F401
        return True
    except Exception:
        return False


def _libs():
    from . import voice
    voice._pylibs()


def supports(code):
    return code in CODES


def status(cfg=None):
    return {"sizes": {s: {"label": c["label"], "gb": c["gb"], "installed": installed(s)} for s, c in CATALOG.items()},
            "deps": deps_ok(), "licence": LICENCE, "langs": sorted(CODES)}


# ---------------------------------------------------------------- install (used by the download manager)
def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for ch in iter(lambda: f.read(1 << 20), b""):
            h.update(ch)
    return h.hexdigest()


def install(size, log=print):
    from . import addons
    if size not in CATALOG:
        raise ValueError("unknown NLLB size: " + size)
    c, d = CATALOG[size], model_dir(size)
    root = config.root()
    if not deps_ok():
        lib = os.path.join(root, "runtime", "pylibs")
        py = addons._py_with_pip()
        log("  installing ctranslate2 + tokenizers ...")
        import subprocess
        subprocess.run([py, "-m", "pip", "install", "--quiet", "--target", lib, "--only-binary", ":all:", "ctranslate2", "tokenizers"], check=True)
    for name, (_size, sha) in c["files"].items():
        dst = os.path.join(d, name)
        if os.path.exists(dst):
            continue
        addons._download(f"https://huggingface.co/{c['repo']}/resolve/main/{name}", dst)
        if sha and _sha256(dst) != sha:
            os.remove(dst)
            raise RuntimeError(f"{name}: checksum mismatch (corrupt download); it was deleted, try again")
    with _LOCK:
        _CACHE.pop(size, None)


# ---------------------------------------------------------------- translate
def _load(size):
    with _LOCK:
        if size in _CACHE:
            return _CACHE[size]
        _libs()
        import ctranslate2
        from tokenizers import Tokenizer
        d = model_dir(size)
        tr = ctranslate2.Translator(d, device="cpu", compute_type="int8", inter_threads=1, intra_threads=max(2, min(6, (os.cpu_count() or 4) - 1)))
        tok = Tokenizer.from_file(os.path.join(d, "tokenizer.json"))
        _CACHE[size] = (tr, tok)
        return _CACHE[size]


def unload():
    with _LOCK:
        _CACHE.clear()


SENT = re.compile(r"(?<=[.!?؟।…])\s+|\n+")


def split_sentences(text, max_chars=300):
    parts = [p.strip() for p in SENT.split(text) if p and p.strip()]
    out = []
    for p in parts:
        while len(p) > max_chars:                       # very long run-on sentence: cut at a comma/space
            cut = max(p.rfind(",", 0, max_chars), p.rfind(" ", 0, max_chars))
            cut = cut if cut > 40 else max_chars
            out.append(p[:cut].strip())
            p = p[cut:].lstrip(" ,")
        if p:
            out.append(p)
    return out or [text.strip()]


def translate(text, src, tgt, size=None, beam=4):
    """text in `src` -> `tgt` (language codes from CODES). Returns the translated string. Raises RuntimeError when unavailable."""
    size = size or best_installed()
    if not size:
        raise RuntimeError("the NLLB translation model is not installed")
    if src not in CODES or tgt not in CODES:
        raise RuntimeError("language not supported by NLLB")
    tr, tok = _load(size)
    s_code, t_code = CODES[src], CODES[tgt]
    sents = split_sentences(text)
    batch = []
    for s in sents:
        ids = tok.encode(s, add_special_tokens=False).tokens
        batch.append([s_code] + ids + ["</s>"])
    res = tr.translate_batch(batch, target_prefix=[[t_code]] * len(batch), beam_size=beam, max_decoding_length=256,
                             no_repeat_ngram_size=3, repetition_penalty=1.1, max_batch_size=8)
    out = []
    for r in res:
        toks = r.hypotheses[0]
        if toks and toks[0] == t_code:
            toks = toks[1:]
        ids = [tok.token_to_id(t) for t in toks]
        out.append(tok.decode([i for i in ids if i is not None], skip_special_tokens=True).strip())
    return " ".join(o for o in out if o)
