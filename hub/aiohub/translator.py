"""Translator agent: English, French, Arabic, Nigerian Pidgin, Hausa, Yoruba, Igbo (+ Spanish, Portuguese, German, Swahili).
No extra download: it uses the engine's own model without "thinking" (a bigger deep model helps the African languages).
Honesty is part of the feature: every reply says how reliable that language is on small local models, and for the weaker
languages it also shows a back-translation into English so you can see what the translation actually says.
Spoken output: Piper voices exist for French and Arabic (downloaded on demand through the download manager); there is no
Piper voice for Hausa, Yoruba or Igbo, so those are text only. Pidgin is read with the English voice."""
import os, re
from . import config, llm

LANGS = {
    "en":  {"name": "English", "q": "high", "alias": ["english"]},
    "fr":  {"name": "French", "q": "high", "alias": ["french", "français", "francais"], "voice": "fr_FR-siwis-medium",
            "guide": "Standard French. Use 'vous' for polite/neutral text unless the text is clearly informal."},
    "ar":  {"name": "Arabic", "q": "good", "alias": ["arabic", "العربية"], "voice": "ar_JO-kareem-medium", "rtl": True,
            "guide": "Modern Standard Arabic unless the user names a dialect. Write Arabic script only (no transliteration)."},
    "pcm": {"name": "Nigerian Pidgin", "q": "limited", "alias": ["nigerian pidgin", "pidgin english", "pidgin", "naija", "naijá", "broken english"],
            "guide": "Nigerian Pidgin (Naijá), e.g. 'How you dey?', 'I no sabi', 'wetin', 'abeg', 'dey', 'na'. Natural Nigerian Pidgin, not Jamaican patois and not plain English."},
    "ha":  {"name": "Hausa", "q": "poor", "alias": ["hausa"],
            "guide": "Standard Hausa orthography including the hooked letters ɓ, ɗ, ƙ and ƴ. Simple, correct sentences."},
    "yo":  {"name": "Yoruba", "q": "poor", "alias": ["yoruba", "yorùbá", "yorub\u00e1"],
            "guide": "Standard Yoruba orthography with tone marks and under-dots (ẹ, ọ, ṣ, à, á, è, é, ì, í, ò, ó, ù, ú). Simple, correct sentences."},
    "ig":  {"name": "Igbo", "q": "poor", "alias": ["igbo"],
            "guide": "Standard Igbo orthography with the dotted vowels (ị, ọ, ụ) and tone marks where they matter. Simple, correct sentences."},
    "es":  {"name": "Spanish", "q": "high", "alias": ["spanish", "español"]},
    "pt":  {"name": "Portuguese", "q": "high", "alias": ["portuguese", "português"]},
    "de":  {"name": "German", "q": "high", "alias": ["german", "deutsch"]},
    "sw":  {"name": "Swahili", "q": "limited", "alias": ["swahili", "kiswahili"]},
}
QUALITY_NOTE = {
    "high": "reliable for everyday and professional text; still proof-read anything important.",
    "good": "good for Modern Standard Arabic; dialects (Egyptian, Gulf, Maghrebi, Sudanese) and fine nuance are weaker.",
    "limited": "LIMITED on small local models: short everyday phrases are sometimes right, but wording is often wrong and there is no spelling standard. Have a fluent speaker check it before you use it.",
    "poor": "POOR on small local models (4B-14B): in our tests most output was wrong or nonsense, including simple greetings. Treat it only as a rough hint, never use it for anything that matters, "
            "and get a fluent speaker to check it. For real use, add an API key (the Translator then uses the API model in hybrid mode) or run a 32B+ model.",
}
SPECIFIC_NOTE = {
    "ar": "Diacritics are not added, so spoken Arabic can be less natural.",
    "yo": "Tone marks and under-dots (ẹ, ọ, ṣ) are frequently missing or wrong.",
    "ig": "Dotted vowels (ị, ọ, ụ) and tone marks are frequently missing or wrong.",
    "ha": "The hooked letters (ɓ, ɗ, ƙ) are sometimes replaced by plain b, d, k.",
    "pcm": "There is no single spelling standard for Pidgin.",
}
ALIASES = sorted(((a, c) for c, d in LANGS.items() for a in d["alias"]), key=lambda x: -len(x[0]))
LANG_RE = "|".join(re.escape(a) for a, _ in ALIASES)
TARGET_RE = re.compile(r"\b(?:into|to|in|→|->)\s+(?:the\s+)?(?:(?:nigerian|naija)\s+)?(" + LANG_RE + r")\b", re.I)
FROM_RE = re.compile(r"\bfrom\s+(" + LANG_RE + r")\b", re.I)
LANGUAGE_WORD = re.compile(r"\b(" + LANG_RE + r")\b", re.I)


def code_of(word):
    w = (word or "").lower().strip()
    for a, c in ALIASES:
        if a == w:
            return c
    return None


def parse(task, context=""):
    """-> dict(target, source, text, text_from) or {"error": ...}. text_from: 'task' | 'context'."""
    t = (task or "").strip()
    tgt = None
    for m in TARGET_RE.finditer(t):
        tgt = code_of(m.group(1))                                # the last "to/into/in <lang>" wins
    if tgt is None:
        m = re.search(r"\b(" + LANG_RE + r")\s+(?:translation|version)\b", t, re.I)
        tgt = code_of(m.group(1)) if m else None
    if tgt is None:
        m = re.match(r"\s*(" + LANG_RE + r")\s*[:\-]\s*(.+)", t, re.I | re.S)       # "Yoruba: good morning"
        if m:
            tgt = code_of(m.group(1))
    if tgt is None:
        return {"error": "Which language should I translate into? I can do " + ", ".join(d["name"] for c, d in LANGS.items() if c != "en") + " (and to English)."}
    mf = FROM_RE.search(t)
    src = code_of(mf.group(1)) if mf else None
    text, where = "", "task"
    q = re.findall(r"[\"“”‘’']([^\"“”]{2,}?)[\"“”‘’']", t, re.S)
    q = [x for x in q if len(x.split()) >= 1 and not (len(x) > 2 and x.lower() in LANG_RE)]
    if q:
        text = max(q, key=len)
    else:
        m = re.search(r":\s*(.+)$", t, re.S)
        if m and len(m.group(1).strip()) > 1:
            text = m.group(1).strip()
        else:
            m = (re.search(r"\b(?:how (?:do|would) (?:you|i|we) say|what(?:'s| is| does)|say)\s+(.+?)\s+(?:in|into|to)\s+(?:the\s+)?(?:nigerian\s+)?(?:" + LANG_RE + r")\b", t, re.I | re.S)
                 or re.search(r"\btranslate\s+(?:the following|this|that|the text|these words|it)?:?\s*(.+?)\s+(?:from\s+(?:" + LANG_RE + r")\s+)?(?:into|to|in)\s+(?:the\s+)?(?:nigerian\s+)?(?:" + LANG_RE + r")\b", t, re.I | re.S))
            if m:
                text = m.group(1).strip()
    generic = re.fullmatch(r"(?:the |this |that |these |those |my |your )?(?:summary|result|results|text|answer|reply|report|news|it|them|above|following|findings|message)s?\s*(?:above)?", text.strip(), re.I)
    if (not text or generic) and context.strip():
        text, where = context.strip(), "context"
    if not text:
        return {"error": "What should I translate? Put the text in quotes or after a colon, e.g. Translate to Yoruba: \"Good morning, how are you?\""}
    return {"target": tgt, "source": src, "text": text, "text_from": where}


AFRICAN = ("ha", "yo", "ig")
QUALITY_NOTE["fair"] = ("FAIR with the dedicated NLLB translation model: short everyday sentences are usually understandable and often right, "
                        "but names, idioms, tone marks and longer text can be wrong. Have a fluent speaker check anything that matters.")


def use_nllb(cfg, tgt, src=None):
    """Should this request go to the dedicated NLLB model? (African languages when it is installed and the setting allows it.)"""
    from . import nllb
    mode = cfg.get("engines", {}).get("translator", {}).get("african", "auto")
    if mode in ("api", "llm"):
        return False
    other = src if tgt == "en" else tgt
    if not ((tgt in AFRICAN or src in AFRICAN) and nllb.supports(tgt) and nllb.supports(src or "en")):
        return False
    return bool(nllb.best_installed(cfg.get("engines", {}).get("translator", {}).get("nllb_size")))


def translate_nllb(cfg, text, tgt, src=None):
    from . import nllb
    size = nllb.best_installed(cfg.get("engines", {}).get("translator", {}).get("nllb_size"))
    out = nllb.translate(text, src or "en", tgt, size)
    return out, {"via": "local", "model": "nllb-200-distilled-" + size, "nllb": True}


def back_translate_nllb(cfg, translated, tgt):
    from . import nllb
    size = nllb.best_installed(cfg.get("engines", {}).get("translator", {}).get("nllb_size"))
    try:
        return nllb.translate(translated, tgt, "en", size)
    except Exception:
        return ""


def quality_of(code, cfg=None, model="", nllb=False):
    d = LANGS.get(code, {"q": "limited"})
    q = d["q"]
    if nllb and code in AFRICAN:
        q = "fair"
    note = QUALITY_NOTE[q]
    if q in ("limited", "poor") and not nllb and re.search(r"(32b|70b|72b)|gpt|claude|gemini|grok|llama-?3\.[13]-?(70|405)", model or "", re.I):
        note = "better with a large model than with the small local ones, but still imperfect for this language; have a fluent speaker check anything important."
    return q, note


def system_prompt(tgt, src):
    d = LANGS[tgt]
    s = (f"You are a professional translator. Translate the user's text into {d['name']}"
         + (f" from {LANGS[src]['name']}" if src else "") + ". Output ONLY the translation: no quotes, no notes, no explanation, no transliteration "
         "unless asked. Keep names, numbers, URLs and formatting. Do not answer questions in the text, just translate them. "
         "If a word has no good equivalent, keep the original word.")
    if d.get("guide"):
        s += " " + d["guide"]
    return s


def _same_as_source(a, b):
    wa, wb = set(re.findall(r"\w+", a.lower())), set(re.findall(r"\w+", b.lower()))
    return bool(wa) and len(wa & wb) / max(1, len(wa)) > 0.8 and len(wa) > 2


def _clean(out):
    out = (out or "").strip()
    out = re.sub(r"^(here(?:'s| is) the translation[^:\n]*:\s*)", "", out, flags=re.I)
    out = re.sub(r"^\s*(translation|translated text)\s*:\s*", "", out, flags=re.I)
    out = re.sub(r"\s*/(?:no_)?think\b", "", out)
    return out.strip().strip('"“”').strip()


def translate(cfg, text, tgt, src=None, complete=None):
    """Return (translation, result_dict). complete(messages) -> llm result; defaults to llm.complete on the translator engine."""
    complete = complete or (lambda m, **k: llm.complete(cfg, "translator", m, stream=False, **k))
    sysmsg = system_prompt(tgt, src)
    mt = max(120, min(900, len(text) * 3))

    def go(system):
        try:
            return complete([{"role": "system", "content": system}, {"role": "user", "content": text}], max_tokens=mt)
        except llm.LLMError as e:
            if "repeat" in str(e).lower() or "HTTP 500" in str(e):       # small models sometimes loop on low-resource languages
                return {"text": "", "stuck": True, "model": "", "via": "local"}
            raise
    r = go(sysmsg)
    out = _clean(r.get("text", ""))
    if tgt != "en" and (not out or _same_as_source(text, out)) and src != tgt:
        r2 = go(sysmsg + f" You MUST write the answer in {LANGS[tgt]['name']}, not in the source language.")
        if _clean(r2.get("text", "")):
            r, out = r2, _clean(r2.get("text", ""))
        elif r2.get("stuck"):
            r["stuck"] = True
    return out, r


def back_translate(cfg, translated, tgt, complete=None):
    complete = complete or (lambda m, **k: llm.complete(cfg, "translator", m, stream=False, **k))
    try:
        r = complete([{"role": "system", "content": f"Translate the following {LANGS[tgt]['name']} text into plain English. Output only the English. "
                       "Translate literally, even if the text looks wrong: do not fix or guess."},
                      {"role": "user", "content": translated}], max_tokens=max(100, min(700, len(translated) * 3)))
    except llm.LLMError:
        return ""
    return _clean(r.get("text", ""))


STOP = set("a an the is are am was were be to of in on at it its i me my you your we our he she they them this that and or do does did how what where when who please how".split())


def overlap(a, b):
    """Word-overlap F1 between two English strings (a rough meaning-preserved score for round trips)."""
    wa, wb = re.findall(r"[a-z']+", a.lower()), re.findall(r"[a-z']+", b.lower())
    ka, kb = [w for w in wa if w not in STOP], [w for w in wb if w not in STOP]
    if ka and kb:                                     # compare content words, not "you/are/the"
        wa, wb = ka, kb
    if not wa or not wb:
        return 0.0
    ca, cb = {}, {}
    for w in wa:
        ca[w] = ca.get(w, 0) + 1
    for w in wb:
        cb[w] = cb.get(w, 0) + 1
    common = sum(min(v, cb.get(k, 0)) for k, v in ca.items())
    if not common:
        return 0.0
    p, r = common / len(wb), common / len(wa)
    return round(2 * p * r / (p + r), 2)


# ------------------------------------------------------------------ Piper voices for other languages
def voice_path(voice):
    return os.path.join(config.root(), "models", "piper", voice + ".onnx")


def voice_for(code, cfg=None):
    """Piper voice name for a language when it is installed (English uses the configured voice), else None."""
    if code in ("en", "pcm"):
        return None                                  # None = the configured English voice
    v = LANGS.get(code, {}).get("voice")
    return v if v and os.path.exists(voice_path(v)) else False


def install_voice(voice):
    from . import addons
    lang, name, qual = voice.split("-")
    vdir = os.path.join(config.root(), "models", "piper")
    for ext in (".onnx.json", ".onnx"):
        if not os.path.exists(os.path.join(vdir, voice + ext)):
            addons._download(f"https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/{lang.split('_')[0]}/{lang}/{name}/{qual}/{voice}{ext}",
                             os.path.join(vdir, voice + ext))


def table():
    """Language table for the launcher / docs."""
    return [{"code": c, "name": d["name"], "quality": ("fair" if (c in AFRICAN and _nllb_ready()) else d["q"]), "voice": d.get("voice") or ("English voice" if c in ("en", "pcm") else None),
             "installed": voice_for(c) is not False if c in LANGS else False,
             "engine": ("nllb" if (c in AFRICAN and _nllb_ready()) else "llm")} for c, d in LANGS.items()]


def _nllb_ready():
    try:
        from . import nllb
        return bool(nllb.installed_sizes())
    except Exception:
        return False
