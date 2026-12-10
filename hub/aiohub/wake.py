"""Offline wake word for the voice agent: say the assistant's name (any custom name, no training) and it wakes up.

How it works (100% local):
  * The launcher page keeps a short rolling buffer from the microphone and runs a tiny energy gate in the browser (near-zero CPU
    while it is quiet). Only when speech is detected is a 0.3-4 s clip posted to this machine's 127.0.0.1 hub.
  * Engines: "whisper" (default; faster-whisper tiny.en, nudged with the name, then a fuzzy sound-alike match), "vosk" (optional;
    small English model restricted by a grammar of the name + variants) and "openwakeword" (optional; only its bundled phrases).
  * Nothing is written to disk: clips are decoded in memory and dropped; transcripts are not stored or logged.
"""
import difflib, os, re, threading, time
from . import config, voice

_W = {"m": None, "name": None, "last": 0.0}
_V = {"m": None}
_LOCK = threading.Lock()
GREET = {"hey", "hi", "hello", "ok", "okay", "yo", "hay", "a", "hey,", "oi"}
JUNK = {"you", "thank you", "thanks", "thanks for watching", "bye", "the", "uh", "um", "hmm", "mm", "okay", "ok", "so", ""}
SAFE_NAME = re.compile(r"^[A-Za-z0-9' \-]{2,24}$")
OWW_BUNDLED = ("alexa", "hey jarvis", "hey mycroft", "hey rhasspy", "timer", "weather")


def clean_name(name):
    name = re.sub(r"\s+", " ", (name or "").strip())
    if not SAFE_NAME.match(name):
        raise ValueError("assistant name: 2-24 letters/digits (spaces, ' and - allowed)")
    return name


# ------------------------------------------------------------------ sound-alike matching
_RULES = [(r"ph", "f"), (r"ck", "k"), (r"kn", "n"), (r"wr", "r"), (r"wh", "w"), (r"gh", ""), (r"tch", "x"), (r"sch", "sk"), (r"dg", "x"),
          (r"x", "ks"), (r"q", "k"), (r"z", "s"), (r"v", "f"), (r"c(?=[eiy])", "s"), (r"c", "k"), (r"sh", "x"), (r"ch", "x"),
          (r"th", "t"), (r"j", "x"), (r"g(?=[eiy])", "x"), (r"mb$", "m"), (r"ee|ea", "i"), (r"oo|ou", "u"), (r"ai|ay|ei|ey", "a"),
          (r"oa|ow", "o"), (r"y", "i"), (r"w", "u")]


def phon(word):
    w = re.sub(r"[^a-z]", "", (word or "").lower())
    for rx, sub in _RULES:
        w = re.sub(rx, sub, w)
    w = re.sub(r"(.)\1+", r"\1", w)
    return w


def skeleton(word):
    """Consonant skeleton + a coarse vowel mark: names heard slightly wrong keep most consonants."""
    p = phon(word)
    return p[:1] + re.sub(r"[aeiou]+", "", p[1:]) if p else ""


def similarity(a, b):
    """0..1 sound-alike score between two words/phrases (no spaces)."""
    a, b = re.sub(r"[^a-z0-9]", "", a.lower()), re.sub(r"[^a-z0-9]", "", b.lower())
    if not a or not b:
        return 0.0
    raw = difflib.SequenceMatcher(None, a, b).ratio()
    pa, pb = phon(a), phon(b)
    ph = difflib.SequenceMatcher(None, pa, pb).ratio() if pa and pb else 0.0
    sk_a, sk_b = skeleton(a), skeleton(b)
    sk = difflib.SequenceMatcher(None, sk_a, sk_b).ratio() if sk_a and sk_b else 0.0
    if pa[:1] == pb[:1]:
        first = 1.0
    elif len(pa) > 2 and pa[1:] == pb[1:]:
        first = 0.85                                     # only the opening sound differs ("Yuri" for "Zuri"): a very common mis-hearing
    else:
        first = 0.55                                     # otherwise the opening sound has to agree: "nova" is not "mova"/"sofa"
    best = max(raw, ph, 0.85 * sk)
    if len(a) >= 4 and (b.endswith(a) or b.startswith(a)) or len(b) >= 4 and (a.endswith(b) or a.startswith(b)):
        best = max(best, 0.88)                           # "canova" / "novas": the name glued to a neighbouring sound
    return round(best * first, 3)


def threshold(sensitivity, name):
    s = max(0, min(100, float(sensitivity)))
    t = 0.92 - 0.38 * s / 100.0                          # 0 -> 0.92 (strict) ... 100 -> 0.54 (very sensitive)
    if len(re.sub(r"[^a-z]", "", name.lower())) <= 3:
        t = max(t, 0.75)                                 # very short names: keep a floor or everything matches
    return t


def match(heard, name, sensitivity=70):
    """Find the name (or a close sound-alike) in what was heard. Returns (score, rest_of_sentence, matched_words)."""
    toks = re.findall(r"[a-z0-9']+", (heard or "").lower())
    ntoks = re.findall(r"[a-z0-9']+", name.lower())
    if not toks or not ntoks:
        return 0.0, "", ""
    target = "".join(ntoks)
    best = (0.0, 0, 0)
    for n in range(max(1, len(ntoks) - 1), len(ntoks) + 2):
        for i in range(0, len(toks) - n + 1):
            span = "".join(toks[i:i + n])
            sc = similarity(span, target) * (0.85 if n > len(ntoks) else 1.0)   # joined words are less likely than one word
            if len(span) < max(2, len(target) - 3) or len(span) > len(target) + 3:
                sc *= 0.8                                # length mismatch: probably a different word
            elif len(span) < len(target) - 1:
                sc *= 0.85
            if sc > best[0]:
                best = (sc, i, n)
    sc, i, n = best
    rest = toks[:i] + toks[i + n:]
    while rest and rest[0] in GREET:
        rest.pop(0)
    return sc, " ".join(rest), " ".join(toks[i:i + n])


# ------------------------------------------------------------------ engines
def _wake_model_name(cfg):
    want = cfg.get("wake", {}).get("model", "tiny.en")
    for cand in (want, cfg["engines"]["voice"].get("stt_model", "base.en")):
        if os.path.exists(os.path.join(config.root(), "models", "whisper", cand, "model.bin")):
            return cand
    return None


def available(cfg):
    voice._pylibs()
    import importlib.util
    return bool(_wake_model_name(cfg)) and importlib.util.find_spec("faster_whisper") is not None


def engines_available():
    import importlib.util
    voice._pylibs()
    return {"whisper": importlib.util.find_spec("faster_whisper") is not None, "vosk": importlib.util.find_spec("vosk") is not None,
            "openwakeword": importlib.util.find_spec("openwakeword") is not None}


def _unload_later():
    def check():
        with _LOCK:
            if _W["m"] is not None and time.time() - _W["last"] >= 299:
                _W["m"] = None
    t = threading.Timer(300, check)
    t.daemon = True
    t.start()


def _whisper_text(cfg, audio):
    from faster_whisper import WhisperModel
    name = _wake_model_name(cfg)
    if not name:
        raise voice.VoiceUnavailable("wake word needs the voice add-on (faster-whisper model in models/whisper)")
    w = cfg.get("wake", {})
    with _LOCK:
        if _W["m"] is None or _W["name"] != name:
            _W["m"] = WhisperModel(os.path.join(config.root(), "models", "whisper", name), device="cpu", compute_type="int8",
                                   cpu_threads=min(4, os.cpu_count() or 2))        # leave cores free for the chat models
            _W["name"] = name
            _unload_later()
        _W["last"] = time.time()
        kw = dict(language="en" if name.endswith(".en") else None, beam_size=int(w.get("beam", 1)), condition_on_previous_text=False,
                  temperature=0.0, no_speech_threshold=None, log_prob_threshold=None, compression_ratio_threshold=None)
        nm = w.get("name", "")
        if w.get("prompt_bias", True):
            kw["initial_prompt"] = (f"{nm}." if int(w.get("prompt_style", 2)) == 1
                                    else f"Hey {nm}. {nm}, are you there? Yes, {nm}. Okay {nm}.")
        segs, _ = _W["m"].transcribe(audio, **kw)
        out = []
        for s in segs:
            if s.no_speech_prob > 0.85 and s.avg_logprob < -1.5:
                continue
            out.append(s.text.strip())
    return " ".join(out).strip()


def _vosk_text(cfg, audio, name):
    import json
    from vosk import KaldiRecognizer, Model, SetLogLevel
    SetLogLevel(-1)
    d = os.path.join(config.root(), "models", "vosk", cfg["wake"].get("vosk_model", "vosk-model-small-en-us-0.15"))
    if not os.path.isdir(d):
        raise voice.VoiceUnavailable("vosk model missing: put vosk-model-small-en-us-0.15 in models/vosk")
    with _LOCK:
        if _V["m"] is None:
            _V["m"] = Model(d)
    words = {w for w in re.findall(r"[a-z']+", name.lower())}
    grammar = sorted(words | {"hey " + name.lower(), name.lower()}) + sorted(GREET - {"a", "hey,"}) + ["[unk]"]
    rec = KaldiRecognizer(_V["m"], 16000, json.dumps(grammar))
    pcm = (audio * 32767).astype("int16").tobytes()
    rec.AcceptWaveform(pcm)
    return json.loads(rec.FinalResult()).get("text", "")


def _oww_check(cfg, audio, name):
    import numpy as np
    from openwakeword.model import Model
    key = name.lower().strip()
    cand = [m for m in OWW_BUNDLED if key == m or key.replace(" ", "_") == m.replace(" ", "_") or "hey " + key == m]
    if not cand:
        return None
    m = Model(wakeword_models=[cand[0].replace(" ", "_")], inference_framework="onnx")
    best = 0.0
    pcm = (audio * 32767).astype(np.int16)
    for i in range(0, len(pcm) - 1280, 1280):
        best = max(best, max(m.predict(pcm[i:i + 1280]).values()))
    return best


def check(cfg, wav_bytes):
    """Decide whether a short clip contains the wake word. Returns dict(wake, heard, rest, score, threshold, engine, ms)."""
    w = cfg.get("wake", {})
    name = w.get("name") or "Nova"
    sens = w.get("sensitivity", 70)
    t0 = time.time()
    audio = voice._read_wav(wav_bytes)
    if len(audio) < 4000 or len(audio) > 16000 * 8:
        return {"wake": False, "heard": "", "rest": "", "score": 0.0, "threshold": threshold(sens, name), "engine": "-", "ms": 0}
    eng = w.get("engine", "whisper")
    used, heard = eng, ""
    thr = threshold(sens, name)
    if eng == "openwakeword" and engines_available()["openwakeword"]:
        sc = _oww_check(cfg, audio, name)
        if sc is not None:
            return {"wake": sc >= 1.0 - thr, "heard": "", "rest": "", "score": round(sc, 3), "threshold": round(1.0 - thr, 3), "engine": "openwakeword",
                    "ms": int((time.time() - t0) * 1000)}
        used = "whisper"                                   # custom names are not in openWakeWord's bundled set
    if eng == "vosk" and engines_available()["vosk"]:
        try:
            heard = _vosk_text(cfg, audio, name)
        except voice.VoiceUnavailable:
            heard, used = _whisper_text(cfg, audio), "whisper"
    else:
        heard, used = _whisper_text(cfg, audio), "whisper"
    low = re.sub(r"[^a-z ]", "", heard.lower()).strip()
    if low in JUNK:
        return {"wake": False, "heard": heard, "rest": "", "score": 0.0, "threshold": round(thr, 3), "engine": used, "ms": int((time.time() - t0) * 1000)}
    sc, rest, span = match(heard, name, sens)
    return {"wake": sc >= thr, "heard": heard, "rest": rest if sc >= thr else "", "score": round(sc, 3), "threshold": round(thr, 3),
            "engine": used, "matched": span, "ms": int((time.time() - t0) * 1000)}
