"""Wake-word evaluation on SYNTHETIC speech (Piper TTS, varied speed/pitch) mixed with noise. Run inside a portable root:
   AIO_ROOT=/path/to/root python3 tests/wake_eval.py [--quick]
Reports detection rate (hit rate) per noise level and false triggers on non-wake speech / noise-only clips at several sensitivities.
Whisper transcripts are cached so the sensitivity sweep re-scores without re-running the model."""
import io, json, os, random, sys, time, wave
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from aiohub import config, voice, wake
voice._pylibs()
import numpy as np

RNG = np.random.default_rng(7)
random.seed(7)
cfg = config.load_config()
cfg["wake"]["prompt_bias"] = os.environ.get("WAKE_BIAS", "1") == "1"
cfg["wake"]["model"] = os.environ.get("WAKE_MODEL", cfg["wake"]["model"])
cfg["wake"]["prompt_style"] = int(os.environ.get("WAKE_PROMPT", "2"))
cfg["wake"]["beam"] = int(os.environ.get("WAKE_BEAM", "1"))
NAMES = ["Nova", "Jarvis", "Zuri", "Kofi", "Luna", "Atlas"]
POS = ["{n}", "hey {n}", "{n}, what's the weather today", "okay {n} set a timer for ten minutes"]
NEG = ["what time does the market open tomorrow", "please turn on the kitchen light", "I think we should have rice for dinner",
       "the meeting moved to friday afternoon", "can you send me that report", "remind me to call my mother tonight",
       "it is going to rain later this week", "how far is the airport from here", "play some relaxing music please",
       "I love the new sofa", "coffee please", "sorry I am late", "we need to book a flight to Abuja", "at last the results are in",
       "the moon looks bright tonight", "no way that is amazing", "let us look at the budget again", "turn the volume down a little",
       "my brother is coming over on sunday", "what is the capital of Ghana", "that is a lovely idea", "did you see the football last night",
       "I need to charge my phone", "open the window it is hot", "the java service is down", "Louisa is making lunch",
       "can you read my messages", "set an alarm for six thirty", "good morning everyone", "thank you very much for your help"]


def wav_bytes(a):
    pcm = (np.clip(a, -1, 1) * 32767).astype(np.int16)
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(pcm.tobytes())
    return b.getvalue()


def tts(text, speed=1.0, pitch=1.0):
    c = json.loads(json.dumps(cfg)); c["engines"]["voice"]["speed"] = speed
    a = voice._read_wav(voice.synthesize(c, text))
    if pitch != 1.0:
        a = np.interp(np.arange(0, len(a), pitch), np.arange(len(a)), a).astype(np.float32)     # crude pitch/formant shift = different "speaker"
    return a / (np.abs(a).max() + 1e-6) * 0.7


def pink(n):
    w = RNG.standard_normal(n); f = np.fft.rfft(w); f /= np.sqrt(np.arange(1, len(f) + 1)); p = np.fft.irfft(f, n)
    return (p / (p.std() + 1e-9)).astype(np.float32)


def white(n): return RNG.standard_normal(n).astype(np.float32)


BAB = None
def babble(n):
    global BAB
    if BAB is None:
        BAB = np.concatenate([tts(t, 1.0, p) for t, p in zip(NEG[:6], (0.9, 1.1, 1.0, 0.85, 1.15, 1.0))])
    s = RNG.integers(0, max(1, len(BAB) - n)); seg = BAB[s:s + n]
    return np.pad(seg, (0, n - len(seg))) if len(seg) < n else seg


def mix(sig, kind, snr_db):
    pad = np.zeros(int(0.35 * 16000), dtype=np.float32)
    sig = np.concatenate([pad, sig, pad])
    if kind == "clean":
        return sig
    n = {"white": white, "pink": pink, "babble": babble}[kind](len(sig))
    ps, pn = np.mean(sig ** 2), np.mean(n ** 2) + 1e-12
    return (sig + n * np.sqrt(ps / (pn * 10 ** (snr_db / 10)))).astype(np.float32)


def transcribe(audio):
    t0 = time.time()
    txt = wake._whisper_text(cfg, audio)
    return txt, time.time() - t0


quick = "--quick" in sys.argv
conds = [("clean", None), ("pink", 20), ("babble", 10), ("pink", 5)] if not quick else [("clean", None), ("pink", 10)]
speeds = [(1.0, 1.0), (0.85, 0.92), (1.2, 1.1)] if not quick else [(1.0, 1.0)]
pos_rows, neg_rows, times = [], [], []
for name in NAMES:
    for ph in POS:
        for (sp, pi) in speeds:
            base = tts(ph.format(n=name), sp, pi)
            for kind, snr in conds:
                txt, dt = transcribe(mix(base, kind, snr or 0)); times.append(dt)
                pos_rows.append({"name": name, "phrase": ph, "speed": sp, "cond": f"{kind}{'' if snr is None else ' ' + str(snr) + 'dB'}", "heard": txt})
for i, s in enumerate(NEG):
    for kind, snr in ([("clean", None), ("babble", 10)] if not quick else [("clean", None)]):
        txt, dt = transcribe(mix(tts(s, 1.0, (0.9, 1.0, 1.1)[i % 3]), kind, snr or 0)); times.append(dt)
        neg_rows.append({"phrase": s, "cond": kind, "heard": txt})
noise_rows = []
for kind in ("white", "pink", "babble", "clean"):
    for lvl in (0.02, 0.1, 0.3):
        for _ in range(4 if not quick else 1):
            n = 16000 * 3
            a = {"white": white, "pink": pink, "babble": babble, "clean": lambda k: np.zeros(k, np.float32)}[kind](n) * lvl
            txt, dt = transcribe(a.astype(np.float32)); times.append(dt)
            noise_rows.append({"kind": kind, "level": lvl, "heard": txt})
json.dump({"pos": pos_rows, "neg": neg_rows, "noise": noise_rows}, open(os.environ.get("WAKE_OUT", "wake_eval_raw.json"), "w"), indent=1)

print(f"\nclips: {len(pos_rows)} wake, {len(neg_rows)} other-speech, {len(noise_rows)} noise-only | whisper-tiny per clip: mean {np.mean(times):.2f}s, max {max(times):.2f}s")
print(f"model={wake._wake_model_name(cfg)} prompt_bias={cfg['wake']['prompt_bias']}")
for sens in (50, 70, 85, 100):
    hit = {}
    for r in pos_rows:
        sc, rest, _ = wake.match(r["heard"], r["name"], sens)
        hit.setdefault(r["cond"], []).append(sc >= wake.threshold(sens, r["name"]) and wake.similarity("x", "x") > 0)
    allhits = [h for v in hit.values() for h in v]
    fa = sum(1 for r in neg_rows if max(wake.match(r["heard"], n, sens)[0] >= wake.threshold(sens, n) for n in NAMES))
    # per-name false-trigger count (each clip tested against each configured name separately = realistic: a user has ONE name)
    fa_pairs = sum(1 for r in neg_rows for n in NAMES if wake.match(r["heard"], n, sens)[0] >= wake.threshold(sens, n))
    fn = sum(1 for r in noise_rows for n in NAMES if r["heard"] and wake.match(r["heard"], n, sens)[0] >= wake.threshold(sens, n))
    print(f"\nsensitivity {sens} (threshold ~{wake.threshold(sens, 'Nova'):.2f}): detection {100 * sum(allhits) / len(allhits):.1f}% ({sum(allhits)}/{len(allhits)})")
    print("   by condition: " + ", ".join(f"{k}: {100 * sum(v) / len(v):.0f}%" for k, v in hit.items()))
    print(f"   false triggers on other speech: {fa_pairs}/{len(neg_rows) * len(NAMES)} clip-name pairs ({100 * fa_pairs / (len(neg_rows) * len(NAMES)):.1f}%)  | noise-only: {fn}/{len(noise_rows) * len(NAMES)}")
