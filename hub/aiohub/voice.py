"""Voice agent backend: offline speech-to-text (faster-whisper, CPU int8) and offline text-to-speech (Piper).
Models/binaries live under AIO_ROOT (models/whisper, models/piper, runtime/piper, runtime/pylibs) so the drive is portable.
The whisper model is loaded on first use and freed after `idle` seconds."""
import io, json, os, re, subprocess, sys, threading, time, wave
from . import config

EXE = ".exe" if os.name == "nt" else ""
_MODEL = {"m": None, "name": None, "last": 0.0}
_LOCK = threading.Lock()
IDLE_SECONDS = 300


class VoiceUnavailable(Exception):
    pass


def _pylibs():
    p = os.path.join(config.root(), "runtime", "pylibs")
    if os.path.isdir(p) and p not in sys.path:
        sys.path.insert(0, p)


def stt_available(cfg):
    _pylibs()
    d = os.path.join(config.root(), "models", "whisper", cfg["engines"]["voice"].get("stt_model", "base.en"))
    try:
        import importlib.util
        return os.path.exists(os.path.join(d, "model.bin")) and importlib.util.find_spec("faster_whisper") is not None
    except Exception:
        return False


def piper_paths(cfg, voice=None):
    v = voice or cfg["engines"]["voice"].get("voice", "en_GB-alan-medium")
    exe = os.path.join(config.root(), "runtime", "piper", "piper" + EXE)
    model = os.path.join(config.root(), "models", "piper", v + ".onnx")
    return exe, model


def tts_available(cfg):
    exe, model = piper_paths(cfg)
    return os.path.exists(exe) and os.path.exists(model)


def _read_wav(data):
    """WAV bytes -> mono float32 numpy array at 16 kHz (linear resample if needed)."""
    import numpy as np
    with wave.open(io.BytesIO(data)) as w:
        ch, sw, sr, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        raw = w.readframes(n)
    if sw == 2:
        a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 1:
        a = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128) / 128.0
    elif sw == 4:
        a = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise ValueError("unsupported WAV sample width")
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    if sr != 16000 and len(a):
        a = np.interp(np.linspace(0, len(a) - 1, int(len(a) * 16000 / sr)), np.arange(len(a)), a).astype(np.float32)
    return a


def decode_audio(data):
    """Any audio the phone or browser can record (wav, webm/opus, ogg, m4a/aac, mp3, 3gp) -> mono float32 at 16 kHz.
    WAV is read directly; everything else is decoded with PyAV (installed with faster-whisper) or, failing that, the ffmpeg program."""
    import numpy as np
    if data[:4] == b"RIFF":
        return _read_wav(data)
    _pylibs()
    try:
        import av
        c = av.open(io.BytesIO(data))
        rs = av.AudioResampler(format="s16", layout="mono", rate=16000)
        parts = []
        for fr in c.decode(audio=0):
            for o in rs.resample(fr):
                parts.append(o.to_ndarray().reshape(-1))
        for o in rs.resample(None):
            parts.append(o.to_ndarray().reshape(-1))
        c.close()
        return (np.concatenate(parts).astype(np.float32) / 32768.0) if parts else np.zeros(0, dtype=np.float32)
    except ImportError:
        pass
    import shutil
    ff = shutil.which("ffmpeg")
    if not ff:
        raise VoiceUnavailable("this audio format needs PyAV (installed with the voice add-on) or ffmpeg")
    p = subprocess.run([ff, "-v", "error", "-i", "pipe:0", "-f", "s16le", "-ac", "1", "-ar", "16000", "pipe:1"], input=data, capture_output=True, timeout=60)
    return np.frombuffer(p.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def _unload_later():
    def check():
        with _LOCK:
            if _MODEL["m"] is not None and time.time() - _MODEL["last"] >= IDLE_SECONDS - 1:
                _MODEL["m"] = None
    t = threading.Timer(IDLE_SECONDS, check)
    t.daemon = True
    t.start()


def transcribe(cfg, wav_bytes, language=None):
    """Return {text, seconds, language}. Raises VoiceUnavailable when faster-whisper or its model is missing."""
    if not stt_available(cfg):
        raise VoiceUnavailable("speech-to-text not installed (add-on 'voice'): needs faster-whisper + model in models/whisper")
    from faster_whisper import WhisperModel
    name = cfg["engines"]["voice"].get("stt_model", "base.en")
    audio = decode_audio(wav_bytes)
    if len(audio) < 1600:
        return {"text": "", "seconds": 0.0, "language": language or "en"}
    t0 = time.time()
    with _LOCK:
        if _MODEL["m"] is None or _MODEL["name"] != name:
            _MODEL["m"] = WhisperModel(os.path.join(config.root(), "models", "whisper", name), device="cpu",
                                       compute_type="int8", cpu_threads=min(8, os.cpu_count() or 4))
            _MODEL["name"] = name
            _unload_later()
        _MODEL["last"] = time.time()
        segs, info = _MODEL["m"].transcribe(audio, language=language or ("en" if name.endswith(".en") else None),
                                            beam_size=1, vad_filter=False, condition_on_previous_text=False)
        text = " ".join(s.text.strip() for s in segs).strip()
    return {"text": text, "seconds": round(time.time() - t0, 2), "language": info.language}


def _clean_for_speech(text):
    text = re.sub(r"```.*?```", " code block omitted. ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[(\d+)\]", "", text)                       # citation markers
    text = re.sub(r"https?://\S+", "link", text)
    text = re.sub(r"[*_#>|~]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


class _PiperProc:
    """One long-lived Piper process per (voice, speed): the model is loaded once, then every sentence takes ~0.1 s instead of ~0.4 s.
    Reaped after 3 idle minutes (frees ~100 MB). Any failure falls back to the one-shot call."""
    LOCK = threading.Lock()
    PROCS = {}

    def __init__(self, exe, model, speed):
        self.out = os.path.join(config.data_dir("outputs"), "tts-stream-%d" % os.getpid())
        os.makedirs(self.out, exist_ok=True)
        self.proc = subprocess.Popen([exe, "--model", model, "--length_scale", str(round(1.0 / speed, 3)), "--output_dir", self.out, "--json-input"],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=os.path.dirname(exe))
        self.last = time.time()
        self.lock = threading.Lock()

    def say(self, text, timeout=60):
        with self.lock:
            self.last = time.time()
            if self.proc.poll() is not None:
                raise RuntimeError("piper exited")
            self.proc.stdin.write((json.dumps({"text": text}) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
            box = {}
            th = threading.Thread(target=lambda: box.update(line=self.proc.stdout.readline()), daemon=True)
            th.start()
            th.join(timeout)
            path = (box.get("line") or b"").decode("utf-8", "replace").strip()
            if not path or not os.path.isfile(path):
                self.proc.kill()
                raise RuntimeError("piper gave no audio")
            with open(path, "rb") as f:
                data = f.read()
            try:
                os.remove(path)
            except OSError:
                pass
            self.last = time.time()
            return data

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.kill()
        except Exception:
            pass


def _persistent(exe, model, speed):
    key = (exe, model, speed)
    with _PiperProc.LOCK:
        p = _PiperProc.PROCS.get(key)
        if p is None or p.proc.poll() is not None:
            for k, old in list(_PiperProc.PROCS.items()):
                old.close()
                _PiperProc.PROCS.pop(k, None)
            p = _PiperProc.PROCS[key] = _PiperProc(exe, model, speed)
            threading.Thread(target=_reap, args=(key,), daemon=True, name="aio-piper-reaper").start()
        return p


def _reap(key):
    while True:
        time.sleep(30)
        with _PiperProc.LOCK:
            p = _PiperProc.PROCS.get(key)
            if p is None or p.proc.poll() is not None:
                _PiperProc.PROCS.pop(key, None)
                return
            if time.time() - p.last > 180:
                p.close()
                _PiperProc.PROCS.pop(key, None)
                return


def stop_piper():
    with _PiperProc.LOCK:
        for p in _PiperProc.PROCS.values():
            p.close()
        _PiperProc.PROCS.clear()


def stream_sentences(cfg, text, voice=None, limit=900):
    """Yield (index, sentence, wav_bytes) one sentence at a time, so playback can start after the FIRST sentence is ready."""
    text = _clean_for_speech(text)[:limit * 2]
    for i, snt in enumerate(split_sentences(text)):
        snt = snt.strip()
        if len(snt) < 2:
            continue
        yield i, snt, synthesize(cfg, snt, voice)


def synthesize(cfg, text, voice=None):
    """Return WAV bytes. Raises VoiceUnavailable when Piper or the voice file is missing.
    Uses a persistent Piper process (fast per sentence) and falls back to a one-shot process."""
    if not tts_available(cfg):
        raise VoiceUnavailable("text-to-speech not installed (add-on 'voice'): needs runtime/piper + models/piper voice")
    text = _clean_for_speech(text)[:1500]
    if not text:
        raise ValueError("nothing to say")
    exe, model = piper_paths(cfg, voice)
    if not os.path.exists(model):
        raise VoiceUnavailable(f"voice {voice} is not installed (see Downloads)")
    speed = float(cfg["engines"]["voice"].get("speed", 1.0)) or 1.0
    if cfg["engines"]["voice"].get("persistent_tts", True):
        try:
            data = _persistent(exe, model, speed).say(text)
            if len(data) > 100:
                return data
        except Exception:
            pass
    p = subprocess.run([exe, "--model", model, "--length_scale", str(round(1.0 / speed, 3)), "--output_file", "-"],
                       input=text.encode("utf-8"), capture_output=True, cwd=os.path.dirname(exe), timeout=120)
    if p.returncode != 0 or len(p.stdout) < 100:
        # some Piper builds can't write to stdout: fall back to a temp file
        tmp = os.path.join(config.data_dir("outputs"), "tts-%d.wav" % int(time.time() * 1000))
        p = subprocess.run([exe, "--model", model, "--length_scale", str(round(1.0 / speed, 3)), "--output_file", tmp],
                           input=text.encode("utf-8"), capture_output=True, cwd=os.path.dirname(exe), timeout=120)
        if p.returncode != 0 or not os.path.exists(tmp):
            raise VoiceUnavailable("Piper failed: " + p.stderr.decode("utf-8", "replace")[-200:])
        with open(tmp, "rb") as f:
            data = f.read()
        os.remove(tmp)
        return data
    return p.stdout


def split_sentences(text):
    parts = re.split(r"(?<=[.!?])\s+|\n+", text.strip())
    return [p for p in parts if p.strip()]
