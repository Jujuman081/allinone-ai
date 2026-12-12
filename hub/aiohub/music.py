"""Music & Sound agent (v2.9): background music and soundtrack beds for drama videos, intros and posts.
Local model: Meta's official MusicGen (facebook/musicgen-small, -medium; weights CC-BY-NC 4.0, non-commercial) through transformers,
only from the official repos below. Without the download it uses a small built-in synthesiser (honestly labelled). Instrumental only:
no singing in a real artist's voice, no voice cloning, no copying a specific copyrighted song."""
import math, os, random, re, struct, subprocess, sys, time, wave
from . import agentkit, config, detect, guard

OFFICIAL_REPOS = ("facebook/musicgen-small", "facebook/musicgen-medium")
MODELS = {"musicgen-small": {"repo": "facebook/musicgen-small", "dl_gb": 2.4, "ram_gb": 6, "label": "MusicGen small (300M)"},
          "musicgen-medium": {"repo": "facebook/musicgen-medium", "dl_gb": 8.0, "ram_gb": 16, "label": "MusicGen medium (1.5B)"}}
TIERS = {"8gb": "synth", "16gb": "musicgen-small", "24gb": "musicgen-small", "32gb": "musicgen-medium", "48gb+": "musicgen-medium"}
REFUSE = re.compile(r"\b(in the voice of|sound(s|ing)? exactly like|clone (his|her|their|the) voice|voice clone|sing(ing)? like|"
                    r"(exact|same) (song|melody|beat) as|copy (the|this) song|remake .{0,30} exactly)\b", re.I)
MOODS = {"sad": (57, [0, 3, 7], 70), "war": (50, [0, 3, 7], 84), "tense": (52, [0, 1, 7], 96), "happy": (60, [0, 4, 7], 112),
         "afro": (62, [0, 4, 7], 104), "romantic": (60, [0, 4, 7, 11], 76), "epic": (48, [0, 7, 12], 90), "calm": (60, [0, 4, 7], 64)}


def recommend(ram=None, gpu=None):
    ram = detect.ram_gib() if ram is None else ram
    if ram >= 32:
        return "32gb", "musicgen-medium"
    if ram >= 12:
        return "16gb", "musicgen-small"
    return "8gb", "synth"


def runner_path():
    return os.path.join(os.path.dirname(config.HUB_DIR), "scripts", "music_runner.py")


def models_dir():
    return os.path.join(config.root(), "models", "music")


def installed(cfg):
    return [m for m in (cfg["engines"].get("music", {}).get("installed") or []) if m in MODELS]


def seconds_from(text, default=15):
    m = re.search(r"(\d+)\s*(s|sec|secs|seconds?|min|mins|minutes?)\b", text or "", re.I)
    if not m:
        return default
    v = int(m.group(1)) * (60 if m.group(2).lower().startswith("min") else 1)
    return max(3, min(v, 60))


def mood(text):
    low = (text or "").lower()
    for k in MOODS:
        if k in low:
            return k
    if re.search(r"betray|grief|funeral|cry", low):
        return "sad"
    if re.search(r"battle|soldier|fight|gun", low):
        return "war"
    return "calm"


def synth(text, secs, path, sr=22050):
    """Small built-in synthesiser: chord pad + bass + soft kick in the requested mood. Deterministic per prompt."""
    root, chord, bpm = MOODS[mood(text)]
    rnd = random.Random(sum(map(ord, text or "x")))
    prog = [0, 5, 3, 7] if chord[1] == 3 else [0, 5, 7, 4]
    beat = 60.0 / bpm
    n = int(secs * sr)
    frames = bytearray()
    for i in range(n):
        t = i / sr
        bar = int(t / (beat * 4)) % len(prog)
        base = root + prog[bar] + (rnd.choice([0, 0, 12]) if False else 0)
        s = 0.0
        for k, iv in enumerate(chord):
            f = 440 * 2 ** ((base + iv - 69) / 12)
            s += 0.12 * math.sin(2 * math.pi * f * t + k) * (0.6 + 0.4 * math.sin(2 * math.pi * 0.25 * t + k))
        fb = 440 * 2 ** ((base - 12 - 69) / 12)
        s += 0.18 * math.sin(2 * math.pi * fb * t)
        tb = t % beat
        if mood(text) in ("war", "epic", "afro", "happy", "tense"):
            s += 0.5 * math.sin(2 * math.pi * (55 + 90 * math.exp(-tb * 30)) * tb) * math.exp(-tb * 9)
        env = min(1.0, t / 1.5, (secs - t) / 1.5)
        v = max(-1.0, min(1.0, s * env))
        frames += struct.pack("<h", int(v * 32000))
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(bytes(frames))
    return path


def make(cfg, text, secs=None):
    if REFUSE.search(text or ""):
        raise ValueError("I make original instrumental music only: no singing in a real artist's voice, no voice cloning and no copies of a "
                         "specific song. Describe the mood, genre, instruments and tempo instead (e.g. \"sad afrobeats piano, slow\").")
    bad = guard.screen(text or "")
    if bad:
        raise ValueError(guard.refusal(bad))
    secs = secs or seconds_from(text)
    mc = cfg["engines"]["music"]
    model = mc.get("model", "auto")
    have = installed(cfg)
    if model == "auto":
        model = have[-1] if have else "synth"
    name = agentkit.stamp("music", "wav")
    path = os.path.join(agentkit.out_dir("audio"), name)
    t0 = time.time()
    if model in MODELS and model in have and mc.get("mode") != "synth":
        from . import videogen
        lib = videogen.video_libs()
        env = dict(os.environ, PYTHONPATH=lib + os.pathsep + os.environ.get("PYTHONPATH", ""))
        p = subprocess.run([sys.executable, runner_path(), "generate", MODELS[model]["repo"], models_dir(), path, str(secs), text[:500]],
                           capture_output=True, text=True, env=env, timeout=3600)
        if p.returncode != 0 or not os.path.isfile(path):
            raise RuntimeError("MusicGen failed: " + (p.stderr or p.stdout)[-300:])
        via = MODELS[model]["label"]
    else:
        synth(text, secs, path)
        via = "built-in synth (install the Music add-on for MusicGen)"
    return {"file": name, "seconds": round(time.time() - t0, 1), "duration": secs, "via": via, "model": model}


def run(cfg, task, session, skill=None, req=None):
    try:
        r = make(cfg, task)
    except ValueError as e:
        return {"text": str(e), "via": "guard", "model": "-"}
    except Exception as e:
        return {"text": "Music could not be made: " + config.redact(str(e))[:300], "via": "error", "model": "-"}
    return {"text": f"Here is your {r['duration']} s {mood(task)} track ({r['via']}, made in {r['seconds']} s). "
                    "Ask the Editor or Drama Video agent to put it under your video.", "via": "local", "model": r["model"], "audio_out": r["file"]}
