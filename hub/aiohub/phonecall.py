"""Live voice call over a WebSocket (phone page -> PC): hands-free, full-duplex-ish.

  phone mic (16 kHz mono PCM16, binary frames) -> voice activity detection (energy + adaptive noise floor, 20 ms frames)
  -> Whisper (faster-whisper, local) -> engines.ask in LIGHT mode -> reply split into sentences -> Piper TTS one sentence at a time
  -> binary frames [4-byte sequence][WAV] back to the phone, which plays them in order.
While a long task runs it narrates what it is doing ("Opening the site…", "Found it.") from the live activity stream.
Barge-in: speech while the assistant is talking cancels the rest of its speech at once (server side), and the phone stops playing.
Text frames (JSON) carry state, transcripts, narration, replies and confirmation prompts."""
import array, io, json, math, os, queue, re, threading, time, wave

from . import activity, config

RATE = 16000
FRAME = 320                       # 20 ms of 16-bit mono samples at 16 kHz
FRAME_BYTES = FRAME * 2
SILENCE_END_FRAMES = 35           # 700 ms of silence ends an utterance
MIN_SPEECH_FRAMES = 12            # shorter than 240 ms is a click, not speech
BARGE_FRAMES = 10                 # 200 ms of speech while talking = barge-in
PREROLL_FRAMES = 15
MAX_UTT_FRAMES = 1500             # 30 s


def rms(frame_bytes):
    a = array.array("h")
    a.frombytes(frame_bytes[:len(frame_bytes) // 2 * 2])
    if not a:
        return 0.0
    return math.sqrt(sum(x * x for x in a) / len(a))


def pcm_to_wav(pcm):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
        w.writeframes(bytes(pcm))
    return b.getvalue()


class VAD:
    """Energy VAD with an adaptive noise floor. feed(frame) -> 'speech' | 'silence'."""

    def __init__(self, floor=150.0, min_thr=450.0, ratio=3.0):
        self.floor, self.min_thr, self.ratio = floor, min_thr, ratio

    def threshold(self, boost=1.0):
        return max(self.min_thr, self.floor * self.ratio) * boost

    def feed(self, frame, boost=1.0):
        e = rms(frame)
        sp = e > self.threshold(boost)
        if not sp:                                         # track the noise floor only on quiet frames
            self.floor = 0.98 * self.floor + 0.02 * e
        return "speech" if sp else "silence"


SENT = re.compile(r"(?<=[.!?])\s+|\n+")


def sentences(text, limit=700):
    from . import voice
    t = voice._clean_for_speech(text)
    out = [s.strip() for s in SENT.split(t) if s and s.strip()]
    if len(t) > limit:                                      # long answers: speak the start, point to the screen
        acc, keep = 0, []
        for s in out:
            if acc + len(s) > limit and keep:
                break
            keep.append(s)
            acc += len(s)
        out = keep + ["The rest is on your screen."]
    return out


NARRATE = [
    (re.compile(r"search|web_search|duckduckgo|wikipedia", re.I), "Searching the web…"),
    (re.compile(r"goto|navigate|open_url|browser_open|\bopen\b", re.I), "Opening the site…"),
    (re.compile(r"click|type|fill|scroll|press", re.I), "Working on the page…"),
    (re.compile(r"read|fetch|extract|page", re.I), "Reading it…"),
    (re.compile(r"shell|python|command|run_", re.I), "Running a command…"),
    (re.compile(r"file|write|save", re.I), "Working with files…"),
    (re.compile(r"forex|quote|chart|indicator|backtest|paper", re.I), "Checking the market…"),
    (re.compile(r"translate", re.I), "Translating…"),
    (re.compile(r"plan", re.I), "Planning the steps…"),
]


def narration_for(ev):
    """One short spoken line for an activity event, or None."""
    k = ev.get("kind")
    if k == "handoff":
        return f"Handing over to the {ev.get('to', 'next')} agent…"
    if k == "browser_page":
        return "Found it."
    if k == "plan":
        return "Planning the steps…"
    if k in ("tool_call", "browser_action", "step", "tool"):
        key = " ".join(str(ev.get(x, "")) for x in ("name", "action", "tool", "engine"))
        for rx, phrase in NARRATE:
            if rx.search(key):
                return phrase
    if k == "tool_result" and not str(ev.get("output", "")).lower().startswith("error"):
        return None
    return None


class Call:
    def __init__(self, conn, cfg, ask_fn, tts_fn, stt_fn, session=None):
        self.conn, self.cfg = conn, cfg
        self.ask_fn, self.tts_fn, self.stt_fn = ask_fn, tts_fn, stt_fn
        self.session = session
        self.vad = VAD()
        self.state = "listening"
        self.cancel = threading.Event()          # set by barge-in: stop speaking now
        self.q = queue.Queue()                   # utterances waiting for the worker
        self.alive = True
        self.seq = 0
        self.stats = {"utterances": 0, "barge_ins": 0, "sentences": 0}
        self._pre, self._utt, self._sil, self._sp, self._in = [], bytearray(), 0, 0, False
        self._barge_run = 0
        self._buf = bytearray()
        self.worker = threading.Thread(target=self._work, daemon=True, name="aio-call")
        self.worker.start()

    # ---- helpers
    def send(self, **msg):
        try:
            self.conn.send(json.dumps(msg, ensure_ascii=False))
        except Exception:
            self.alive = False

    def set_state(self, s):
        if s != self.state:
            self.state = s
            self.send(type="state", state=s)

    def speak(self, text):
        """TTS one sentence and ship it; False when cancelled or unavailable."""
        if self.cancel.is_set() or not self.alive:
            return False
        try:
            wav = self.tts_fn(text)
        except Exception as e:
            self.send(type="error", text="speech unavailable: " + str(e)[:120])
            return False
        if self.cancel.is_set():
            return False
        self.seq += 1
        self.stats["sentences"] += 1
        try:
            self.conn.send(self.seq.to_bytes(4, "big") + wav)
        except Exception:
            self.alive = False
            return False
        return True

    def speak_all(self, lines):
        self.set_state("speaking")
        self.cancel.clear()
        for s in lines:
            if not self.speak(s):
                break

    # ---- inbound audio
    def feed_audio(self, data):
        self._buf += data
        while len(self._buf) >= FRAME_BYTES:
            fr, self._buf = bytes(self._buf[:FRAME_BYTES]), self._buf[FRAME_BYTES:]
            self._frame(fr)

    def _frame(self, fr):
        speaking = self.state == "speaking"
        kind = self.vad.feed(fr, boost=1.8 if speaking else 1.0)         # the phone's own speaker leaks into its mic
        if speaking:
            self._barge_run = self._barge_run + 1 if kind == "speech" else 0
            if self._barge_run >= BARGE_FRAMES:
                self.barge()
        if not self._in:
            self._pre.append(fr)
            self._pre = self._pre[-PREROLL_FRAMES:]
            if kind == "speech":
                self._in, self._utt, self._sil, self._sp = True, bytearray(b"".join(self._pre)), 0, 1
            return
        self._utt += fr
        if kind == "speech":
            self._sp += 1
            self._sil = 0
        else:
            self._sil += 1
        if self._sil >= SILENCE_END_FRAMES or len(self._utt) // FRAME_BYTES >= MAX_UTT_FRAMES:
            if self._sp >= MIN_SPEECH_FRAMES:
                self.q.put(bytes(self._utt))
            self._in, self._utt, self._pre, self._sp, self._sil = False, bytearray(), [], 0, 0

    def barge(self):
        self._barge_run = 0
        if self.state == "speaking":
            self.cancel.set()
            self.stats["barge_ins"] += 1
            self.send(type="stop_audio")
            self.set_state("listening")

    def hangup(self):
        self.alive = False
        self.cancel.set()
        self.q.put(None)

    # ---- worker: one utterance at a time
    def _work(self):
        while self.alive:
            utt = self.q.get()
            if utt is None:
                return
            try:
                self._handle(utt)
            except Exception as e:
                self.send(type="error", text=config.redact(f"{type(e).__name__}: {e}")[:160])
                self.set_state("listening")

    STOP_WORDS = re.compile(r"^\W*(stop|cancel( that)?|never ?mind|abort|hang up|end call)\W*$", re.I)

    def _handle(self, utt):
        self.set_state("thinking")
        wavb = pcm_to_wav(utt)
        dbg = os.environ.get("AIO_CALL_DEBUG_DIR")                 # developer aid: keep what the PC heard from the phone
        if dbg:
            try:
                os.makedirs(dbg, exist_ok=True)
                with open(os.path.join(dbg, "utt-%d.wav" % int(time.time() * 1000)), "wb") as f:
                    f.write(wavb)
            except OSError:
                pass
        t = self.stt_fn(wavb)
        text = (t.get("text") or "").strip()
        self.stats["utterances"] += 1
        if not text or len(text) < 2:
            self.set_state("listening")
            return
        self.send(type="transcript", text=text)
        if self.STOP_WORDS.match(text):
            if re.search(r"hang up|end call", text, re.I):
                self.send(type="bye")
                self.hangup()
                return
            activity.control("stop")
            self.speak_all(["Okay, stopped."])
            self.set_state("listening")
            return
        box = {}
        done = threading.Event()

        def run():
            try:
                box["r"] = self.ask_fn(text, self.session)
            except Exception as e:
                box["e"] = e
            finally:
                done.set()
        th = threading.Thread(target=run, daemon=True)
        t0 = time.time()
        seq0 = activity.latest_seq()
        th.start()
        last_say, said = 0.0, set()
        while not done.is_set() and self.alive:
            evs = activity.since(seq0, timeout=0.5)
            for ev in evs:
                seq0 = max(seq0, ev["seq"])
                line = narration_for(ev)
                now = time.time()
                if line and line not in said and now - t0 > 2.5 and now - last_say > 4.0 and not self.cancel.is_set():
                    said.add(line)
                    last_say = now
                    self.send(type="narrate", text=line)
                    self.speak_all([line])
                    self.set_state("thinking")
            if self.cancel.is_set() and not done.is_set():
                self.cancel.clear()                    # barge-in during narration: keep working silently
        done.wait(timeout=5)
        if "e" in box:
            self.send(type="error", text=config.redact(str(box["e"]))[:160])
            self.speak_all(["Sorry, something went wrong."])
            self.set_state("listening")
            return
        r = box.get("r") or {}
        reply = r.get("text") or ""
        self.session = r.get("session") or self.session
        self.send(type="reply", text=reply, engine=r.get("engine"), session=self.session, mode=r.get("mode"))
        conf = r.get("confirm")
        if conf:
            self.send(type="confirm", **{k: conf.get(k) for k in ("id", "tool", "summary", "reason")})
            self.speak_all(["I need your approval on the screen before I do that."])
        elif reply and r.get("via") not in ("error",):
            self.speak_all(sentences(reply))
        self.set_state("listening")
        self.send(type="done")
