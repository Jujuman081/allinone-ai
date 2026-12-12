"""Movie mode (v2.8): a story idea or script becomes a real short film instead of a narrated slideshow.
  plan    -> screenplay shot list (wide / establishing / medium / close-up / over-the-shoulder / tracking / insert), each shot a separate
             2-5 s clip with a motion prompt (camera move + character action). The local brain model writes it; a deterministic
             converter is the fallback, and the user can review / edit the list (Settings -> Drama Video, or aio-hub video plan).
  cast    -> every character gets their own Piper voice (male / female, different voice, pitch and speed). No narrator by default.
  render  -> the official video model for this PC's tier (LTX-Video 2B on 16 GB, Wan above), image-to-video from a keyframe where the
             model supports it, fixed seed per character + a character reference sheet. Storyboard stills are a labelled PREVIEW only.
  sound   -> dialogue timed to shots, ambience beds and SFX (rain, wind, crowd, gunfire, explosions, footsteps) and a simple score, all
             synthesized locally by ffmpeg filters (no samples, so nothing copyrighted), music + ambience ducked under dialogue.
  edit    -> cuts, fade-through-black between scenes, title card and end credits (JUJUMAN), optional 2.39:1 letterbox, colour grade
             (preset or a .cube LUT), watermark in the top bar so it never overlaps subtitles, requested runtime honoured.
All content guardrails of the Drama Video agent apply; there is no voice or face cloning (only installed Piper voices, no reference audio)."""
import hashlib, json, math, os, random, re, shutil, subprocess, time, wave
from . import config, guard, videogen as vg

SHOT_TYPES = {"establishing": "establishing wide shot", "wide": "wide shot", "medium": "medium shot", "close-up": "close-up",
              "ots": "over-the-shoulder shot", "tracking": "tracking shot", "insert": "insert detail close-up"}
ALIASES = {"ws": "wide", "est": "establishing", "establish": "establishing", "ms": "medium", "mid": "medium", "mcu": "close-up",
           "cu": "close-up", "closeup": "close-up", "close": "close-up", "over-the-shoulder": "ots", "over the shoulder": "ots",
           "o.t.s.": "ots", "track": "tracking", "dolly": "tracking", "detail": "insert", "ecu": "insert", "extreme close-up": "insert"}
CAMERA = {"establishing": "slow aerial drift forward", "wide": "slow push-in", "medium": "handheld, subtle sway", "close-up": "static, shallow focus",
          "ots": "static over the shoulder, slight drift", "tracking": "camera tracks alongside the subject", "insert": "slow push-in on the detail"}
SFX = {"gunfire": r"\b(gun\w*|rifle\w*|shots?|shoot\w*|firefight|bullets?|machine.?guns?|fires? at)\b",
       "explosion": r"\b(explo\w+|shell(s|ing)?|blasts?|artillery|bombs?|grenades?|mortars?)\b",
       "rain": r"\b(rain\w*|storm\w*|downpour|drizzle)\b", "wind": r"\b(wind\w*|gusts?|blizzard|snow)\b",
       "footsteps": r"\b(footsteps?|walks?|walking|runs?|running|march\w*|steps?|sprint\w*|charges?)\b",
       "crowd": r"\b(crowds?|market|cheer\w*|riot|people|soldiers shout\w*|camp)\b"}
BEDS = ("rain", "wind", "crowd")
MOODS = {"tense": (110.0, 130.81, 164.81), "sad": (146.83, 174.61, 220.0), "hopeful": (130.81, 164.81, 196.0), "epic": (98.0, 146.83, 196.0)}
GRADES = {"none": "", "war": "eq=saturation=0.72:contrast=1.08:gamma=0.97,colorbalance=rs=-0.04:bs=0.05:rh=0.05:bh=-0.04",
          "warm": "eq=saturation=1.08:contrast=1.04,colorbalance=rs=0.05:gs=0.01:bs=-0.05", "cool": "eq=contrast=1.05,colorbalance=bs=0.07:rs=-0.04",
          "noir": "hue=s=0,eq=contrast=1.25:gamma=0.95"}
KNOWN_GENDER = {"alan": "m", "ryan": "m", "joe": "m", "northern_english_male": "m", "danny": "m", "john": "m", "kusal": "m", "bryce": "m",
                "norman": "m", "lessac": "f", "amy": "f", "kathleen": "f", "jenny_dioco": "f", "southern_english_female": "f", "alba": "f",
                "kristin": "f", "ljspeech": "f", "hfc_female": "f", "hfc_male": "m", "cori": "f"}
VARIANTS = [(0.0, 1.0), (-2.5, 0.94), (2.5, 1.05), (-4.0, 0.9), (4.0, 1.0), (-1.5, 1.08)]
FEMALE = re.compile(r"\b(woman|women|girl|mother|mum|mom|daughter|sister|wife|queen|lady|female|she|her|nurse|grandmother|aunt|princess|madam)\b", re.I)
MALE = re.compile(r"\b(man|men|boy|father|dad|son|brother|husband|king|male|he|his|soldier|colonel|general|sergeant|captain|uncle|prince|sir)\b", re.I)
CLONE = re.compile(r"\b(clon\w*|deep\s*fake|face\s*swap|swap (his|her|their|my) face|sound(s|ing)? (exactly )?like (the real|a real|president|celebrity)|"
                   r"(voice|face) of (the )?(real|actual|president|celebrity)|imitat\w+ (the )?(voice|face))\b", re.I)
SHOT_RE = re.compile(r"^\s*(?:[-*]\s*)?shot\s*\d*\s*\[([^\]]+)\]\s*(.*)$", re.I)
LINE_RE = re.compile(r"^\s*([A-Z][A-Za-z .'-]{0,30}?)\s*(\((?:v\.?o\.?|o\.?s\.?|[^)]*)\))?\s*:\s*(.+)$")
MAX_CLIP, MIN_CLIP = 5.0, 2.0
TITLE_S, CREDITS_S = 4.0, 8.0
SAME_TB = ["-video_track_timescale", "12288"]       # every part shares one time base, so the stream-copy concat keeps exact timing


# ---------------------------------------------------------------------------------------------- shot list: parse / write
def _runtime(s):
    s = (s or "").strip().lower()
    m = re.match(r"^(\d+):(\d{1,2})$", s)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    m = re.match(r"^([\d.]+)\s*(m|min|mins|minutes?)$", s)
    if m:
        return float(m.group(1)) * 60
    m = re.match(r"^([\d.]+)\s*(s|sec|secs|seconds?)?$", s)
    return float(m.group(1)) if m else 0


def _gender(desc):
    d = desc or ""
    f, m = len(FEMALE.findall(d)), len(MALE.findall(d))
    return "f" if f > m else "m" if m > f else ""


def _shot_type(t):
    t = t.strip().lower()
    t = ALIASES.get(t, t)
    return t if t in SHOT_TYPES else None


def new_shot(kind="medium", seconds=3.0, camera="", action="", lines=None, sfx=None):
    return {"type": kind, "seconds": float(seconds), "camera": camera or CAMERA[kind], "action": action, "lines": list(lines or []), "sfx": list(sfx or [])}


def parse(text):
    """Shot-list text (or JSON) -> movie dict {title, style, runtime, narrator, grade, characters{name: {desc, gender, voice?}}, scenes[...]}.
    Each scene: {heading, sound[], music, transition, shots[{type, seconds, camera, action, lines[[speaker, text]], sfx[]}]}."""
    text = (text or "").strip()
    if text.startswith("{"):
        mv = json.loads(text)
        for sc in mv.get("scenes", []):
            sc["shots"] = [new_shot(_shot_type(s.get("type", "medium")) or "medium", s.get("seconds", 3), s.get("camera", ""), s.get("action", ""),
                                    s.get("lines"), s.get("sfx")) for s in sc.get("shots", [])]
        return _finish(mv)
    mv = {"title": "", "style": "", "runtime": 0, "narrator": False, "grade": "", "characters": {}, "scenes": []}
    sc, shot, in_chars = None, None, False
    for raw in text.splitlines():
        ln = raw.strip()
        if not ln:
            in_chars = False
            continue
        low = ln.lower()
        key, _, val = ln.partition(":")
        k = key.strip().lower()
        if k in ("title", "style", "runtime", "grade", "look") and not sc:
            mv["grade" if k == "look" else k] = _runtime(val) if k == "runtime" else val.strip()
            continue
        if k == "narrator" and val.strip().lower() in ("on", "off", "yes", "no", "true", "false"):
            mv["narrator"] = val.strip().lower() in ("on", "yes", "true")
            continue
        if re.match(r"^characters?\s*:\s*$", low):
            in_chars = True
            continue
        if in_chars and ln[:1] in "-*":
            m = re.match(r"[-*]\s*([A-Z][\w .'-]{0,30}?)\s*(?:\(([^)]*)\))?\s*[:\-]\s*(.*)", ln)
            if m:
                tags, desc = (m.group(2) or ""), m.group(3).strip()
                vm = re.search(r"voice\s*[:=]\s*([\w-]+)", tags)
                g = "f" if re.search(r"\b(female|woman|f)\b", tags, re.I) else "m" if re.search(r"\b(male|man|m)\b", tags, re.I) else _gender(desc)
                mv["characters"][m.group(1).strip()] = {"desc": desc, "gender": g, "traits": tags.lower(), **({"voice": vm.group(1)} if vm else {})}
            continue
        in_chars = False
        if re.match(r"^(#+\s*)?(scene\s*\d+|int\.|ext\.|int/ext\.)", low):
            head = re.sub(r"^#+\s*", "", ln)
            sc = {"heading": head, "sound": [], "music": "", "transition": "fade", "shots": []}
            mv["scenes"].append(sc)
            shot = None
            continue
        if sc is None:
            sc = {"heading": "Scene 1", "sound": [], "music": "", "transition": "fade", "shots": []}
            mv["scenes"].append(sc)
        if k in ("sound", "sounds", "ambience", "sfx") and not SHOT_RE.match(ln):
            sc["sound"] = [s.strip().lower() for s in re.split(r"[,;/]", val) if s.strip().lower() in SFX]
            continue
        if k == "music":
            sc["music"] = val.strip().lower()
            continue
        if k == "transition":
            sc["transition"] = "cut" if "cut" in val.lower() else "fade"
            continue
        m = SHOT_RE.match(ln)
        if m:
            kind, secs, sfx = "medium", 3.0, []
            for part in [p.strip() for p in re.split(r"[,;]", m.group(1))]:
                if _shot_type(part):
                    kind = _shot_type(part)
                elif re.match(r"^[\d.]+\s*s(ec)?$", part.lower()):
                    secs = float(re.match(r"[\d.]+", part).group(0))
                elif part.lower().startswith("sfx"):
                    sfx += [s.strip().lower() for s in re.split(r"[ /+&]", part.split(":", 1)[-1]) if s.strip().lower() in SFX]
            body = m.group(2).strip()
            cam, _, act = body.partition("|") if "|" in body else ("", "", body)
            shot = new_shot(kind, max(MIN_CLIP, min(MAX_CLIP, secs)), cam.strip(), act.strip(), sfx=sfx)
            sc["shots"].append(shot)
            continue
        d = LINE_RE.match(ln)
        if d and d.group(1).strip().lower() not in ("style", "scene", "shot", "title"):
            who = d.group(1).strip()
            who = "NARRATOR" if who.lower() in ("narrator", "narration", "v.o") else who
            if shot is None:
                shot = new_shot("medium", 3.0, action=f"{who.title()} speaks")
                sc["shots"].append(shot)
            shot["lines"].append([who, d.group(3).strip()])
            continue
        if shot is None:                        # plain action line before any shot -> establishing shot
            shot = new_shot("establishing" if not sc["shots"] else "wide", 4.0, action=ln)
            sc["shots"].append(shot)
        else:
            shot["action"] = (shot["action"] + " " + ln).strip()
    return _finish(mv)


def _canon(mv, who):
    for n in mv["characters"]:
        if n.lower() == who.lower() or n.split()[0].lower() == who.lower() or n.split()[-1].lower() == who.lower():
            return n
    return who


def _finish(mv):
    mv.setdefault("characters", {})
    mv.setdefault("title", "")
    mv["runtime"] = float(mv.get("runtime") or 0)
    for sc in mv.get("scenes", []):
        sc.setdefault("sound", [])
        sc.setdefault("music", "")
        sc.setdefault("transition", "fade")
        txt = sc.get("heading", "") + " " + " ".join(s["action"] for s in sc["shots"])
        if not sc["sound"]:
            sc["sound"] = [k for k, rx in SFX.items() if re.search(rx, txt, re.I)]
        for s in sc["shots"]:
            s["lines"] = [[("NARRATOR" if w.upper() == "NARRATOR" else _canon(mv, w)), t] for w, t in s["lines"]]
            if not s["sfx"]:
                s["sfx"] = [k for k in ("gunfire", "explosion", "footsteps") if re.search(SFX[k], s["action"], re.I)]
            for w, _ in s["lines"]:
                if w != "NARRATOR" and w not in mv["characters"]:
                    mv["characters"][w] = {"desc": "", "gender": "", "traits": ""}
    mv["scenes"] = [sc for sc in mv.get("scenes", []) if sc["shots"]]
    return mv


def to_text(mv):
    """Movie dict -> editable shot-list text (round-trips through parse)."""
    out = [f"Title: {mv.get('title') or 'Untitled'}"]
    if mv.get("style"):
        out.append(f"Style: {mv['style']}")
    if mv.get("runtime"):
        r = int(round(mv["runtime"]))
        out.append(f"Runtime: {r // 60}:{r % 60:02d}")
    if mv.get("grade"):
        out.append(f"Grade: {mv['grade']}")
    out.append(f"Narrator: {'on' if mv.get('narrator') else 'off'}")
    out.append("Characters:")
    for n, c in mv["characters"].items():
        tags = ", ".join(x for x in [{"f": "female", "m": "male"}.get(c.get("gender"), "")] + ([f"voice: {c['voice']}"] if c.get("voice") else []) if x)
        out.append(f"- {n}{' (' + tags + ')' if tags else ''}: {c.get('desc', '')}")
    for sc in mv["scenes"]:
        out += ["", sc["heading"]]
        if sc["sound"]:
            out.append("Sound: " + ", ".join(sc["sound"]))
        if sc.get("music"):
            out.append("Music: " + sc["music"])
        if sc.get("transition") == "cut":
            out.append("Transition: cut")
        for i, s in enumerate(sc["shots"]):
            extra = (", sfx: " + " ".join(s["sfx"])) if s["sfx"] else ""
            out.append(f"Shot {i + 1} [{s['type']}, {s['seconds']:g}s{extra}] {s['camera']} | {s['action']}")
            out += [f"  {w}: {t}" for w, t in s["lines"]]
    return "\n".join(out) + "\n"


def is_shotlist(text):
    return bool(re.search(r"^\s*(?:[-*]\s*)?shot\s*\d*\s*\[", text or "", re.I | re.M)) or (text or "").lstrip().startswith("{")


def from_story(story, title=""):
    """Deterministic fallback: videogen.parse() scenes -> coverage (establishing, then medium / close-up / OTS per line)."""
    mv = {"title": title, "style": story.get("style", ""), "runtime": 0, "narrator": False, "grade": "",
          "characters": {n: {"desc": d, "gender": _gender(d), "traits": ""} for n, d in story.get("characters", {}).items()}, "scenes": []}
    for i, sc in enumerate(story["scenes"]):
        shots = [new_shot("establishing" if i == 0 else "wide", 4.0, action=sc["visual"] or sc["title"])]
        if re.search(SFX["footsteps"], sc["visual"], re.I):
            shots.append(new_shot("tracking", 3.0, action=sc["visual"]))
        cov = ["medium", "close-up", "ots"]
        for j, (who, line) in enumerate(sc["lines"]):
            k = cov[j % 3]
            act = f"{who} speaks, {('facing ' + sc['lines'][j - 1][0]) if j else 'tense expression'}"
            shots.append(new_shot(k, 3.0, action=act, lines=[[who, line]]))
        if not sc["lines"]:
            shots.append(new_shot("close-up", 3.0, action=sc["visual"]))
        mv["scenes"].append({"heading": sc["title"] if re.match(r"(scene|int|ext)", sc["title"], re.I) else f"Scene {i + 1}",
                             "sound": [], "music": "", "transition": "fade", "shots": shots})
    return _finish(mv)


PLAN_PROMPT = """Turn this story into a film SHOT LIST for a text-to-video model. Every shot is one 2-5 second clip.
Use exactly this format (no other text):
Title: <title>
Style: <one line visual style>
Characters:
- Name (male|female): <fixed look: age, clothes, hair>
Scene 1 - EXT. PLACE - TIME
Sound: <any of rain, wind, crowd, gunfire, explosion, footsteps>
Music: <tense|sad|hopeful|epic|none>
Shot 1 [establishing, 4s] <camera movement> | <visible action>
Shot 2 [close-up, 3s] <camera movement> | <character action>
  NAME: <short spoken line>
Shot types: establishing, wide, medium, close-up, ots, tracking, insert. Characters speak their own lines (no narrator).
About {shots} shots in {scenes} scenes. Keep it safe for work.
STORY:
{story}"""


def plan(cfg, task, runtime=0):
    """Story idea / script / shot list -> movie dict."""
    if is_shotlist(task):
        mv = parse(task)
    else:
        mv = None
        shots = int(max(8, min(60, (runtime or 90) / 3.6)))
        if cfg["engines"]["video"].get("expand", True) and cfg["engines"]["video"].get("mode") != "test":
            try:
                from . import llm
                r = llm.complete(cfg, "brain", [{"role": "user", "content": PLAN_PROMPT.format(shots=shots, scenes=max(2, shots // 5), story=task[:6000])}],
                                 max_tokens=3000, mode="light")
                cand = parse(r["text"])
                if sum(len(s["shots"]) for s in cand["scenes"]) >= 3:
                    mv = cand
            except Exception:
                mv = None
        if mv is None:
            story = vg.parse(task)
            if len(story["scenes"]) < 2 and len(task) < 400 and cfg["engines"]["video"].get("mode") != "test":
                story = vg.expand_with_brain(cfg, task)
            mv = from_story(story)
    if runtime:
        mv["runtime"] = float(runtime)
    if not mv["title"]:
        mv["title"] = (re.sub(r"[^\w '-]", "", (vg.parse(task)["scenes"] or [{"visual": "Untitled"}])[0]["visual"]).strip()[:40] or "Untitled").title()
    return mv


def screen(mv, raw=""):
    """All existing Drama Video guardrails + no cloning / face swap of real people."""
    from . import models as model_screen
    texts = [raw, mv.get("title", ""), mv.get("style", "")] + [c.get("desc", "") for c in mv["characters"].values()]
    texts += [s["action"] + " " + " ".join(t for _, t in s["lines"]) for sc in mv["scenes"] for s in sc["shots"]]
    for t in texts:
        bad = guard.screen_image_prompt(t)
        if bad:
            raise ValueError(guard.refusal(bad))
        if CLONE.search(t):
            raise ValueError("Movie mode never clones a real person's voice or face. Characters use the built-in synthetic Piper voices and "
                             "fictional looks only.")
    if model_screen.screen_text(raw):
        raise ValueError("I only use the official, safety-intact video models. Versions with content restrictions removed are not "
                         "available, and the content filter cannot be turned off.")


# ---------------------------------------------------------------------------------------------- voices
def installed_voices():
    d = os.path.join(config.root(), "models", "piper")
    return sorted(f[:-5] for f in os.listdir(d) if f.endswith(".onnx") and os.path.exists(os.path.join(d, f + ".json"))) if os.path.isdir(d) else []


def voice_gender(v):
    name = (v.split("-") + ["", ""])[1]
    return KNOWN_GENDER.get(name, "f" if "female" in v else "m" if "male" in v else "")


def cast(mv, voices=None, narrator_voice=None):
    """name -> {voice, pitch (semitones), speed}. Distinct per character; same gender pool first; reuse = shifted pitch/speed."""
    voices = installed_voices() if voices is None else voices
    if not voices:
        return {}
    pools = {"m": [v for v in voices if voice_gender(v) == "m"], "f": [v for v in voices if voice_gender(v) == "f"]}
    used, out = {}, {}
    alt = 0
    names = list(mv["characters"]) + (["NARRATOR"] if any(w == "NARRATOR" for sc in mv["scenes"] for s in sc["shots"] for w, _ in s["lines"]) else [])
    for n in names:
        c = mv["characters"].get(n, {"gender": "m", "traits": "", "desc": "calm narrator"})
        g = c.get("gender") or ("m" if alt % 2 == 0 else "f")
        alt += 1
        base_pitch = 0.0
        if c.get("voice") in voices:
            v = c["voice"]
        else:
            pool = pools[g] or voices
            v = min(pool, key=lambda x: (used.get(x, 0), pool.index(x)))
            if not pools[g] and g == "f":
                base_pitch = 3.5 + 2.5 * (used.get(v, 0) % 2)        # no female voice installed: raised male voice (the voice add-on installs en_US-amy-medium)
            if not pools[g] and g == "m":
                base_pitch = -3.0
        k = used.get(v, 0)
        used[v] = k + 1
        p, sp = VARIANTS[k % len(VARIANTS)]
        tr = (c.get("traits", "") + " " + c.get("desc", "")).lower()
        if re.search(r"\b(deep|old|elderly|colonel|general|grandfather)\b", tr):
            p, sp = p - 1.5, sp * 0.93
        if re.search(r"\b(young|child|boy|girl|high)\b", tr):
            p, sp = p + 1.5, sp * 1.04
        out[n] = {"voice": narrator_voice if n == "NARRATOR" and narrator_voice in voices else v, "pitch": round(base_pitch + p, 2), "speed": round(sp, 3)}
    return out


def speak(cfg, spec, text, out):
    """One line with one character voice -> 44.1 kHz WAV. Only installed Piper voices; no reference audio (no cloning)."""
    from . import voice
    exe, model = voice.piper_paths(cfg, spec["voice"])
    if not (os.path.exists(exe) and os.path.exists(model)):
        raise voice.VoiceUnavailable("Piper voice not installed: " + spec["voice"])
    raw = out + ".raw.wav"
    base = float(cfg["engines"]["voice"].get("speed", 1.0)) or 1.0
    p = subprocess.run([exe, "--model", model, "--length_scale", str(round(1.0 / (base * spec.get("speed", 1.0)), 3)), "--output_file", raw],
                       input=voice._clean_for_speech(text)[:600].encode("utf-8"), capture_output=True, cwd=os.path.dirname(exe), timeout=180)
    if p.returncode or not os.path.exists(raw):
        raise voice.VoiceUnavailable("Piper failed: " + p.stderr.decode("utf-8", "replace")[-200:])
    try:
        with wave.open(raw) as w:
            sr = w.getframerate()
    except Exception:
        sr = 22050
    f = 2 ** (float(spec.get("pitch", 0)) / 12.0)
    af = f"asetrate={sr}*{f:.5f},aresample=44100,atempo={1 / f:.5f}" if abs(f - 1) > 1e-3 else "aresample=44100"
    vg._ff(["-i", raw, "-af", af, "-ac", "1", out])
    os.remove(raw)
    return out


def wav_seconds(path):
    try:
        with wave.open(path) as w:
            return w.getnframes() / float(w.getframerate())
    except Exception:
        return vg._dur(path)


# ---------------------------------------------------------------------------------------------- timing
LEAD, GAP, TAIL = 0.3, 0.25, 0.45


def need(shot):
    """Minimum seconds a shot must last for its dialogue."""
    d = [x.get("dur", 0.0) for x in shot.get("timed") or []]
    return LEAD + sum(d) + GAP * max(0, len(d) - 1) + TAIL if d else MIN_CLIP


def split_long(mv):
    """A shot whose dialogue runs past MAX_CLIP becomes several shots (reverse angle / close-up coverage), lines kept whole."""
    flip = {"medium": "close-up", "close-up": "ots", "ots": "close-up", "wide": "medium", "establishing": "medium", "tracking": "medium", "insert": "close-up"}
    for sc in mv["scenes"]:
        out = []
        for s in sc["shots"]:
            t = s.get("timed") or []
            if need(s) <= MAX_CLIP or len(t) < 2:
                out.append(s)
                continue
            cur = []
            for x in t:
                if cur and LEAD + sum(y["dur"] for y in cur + [x]) + GAP * len(cur) + TAIL > MAX_CLIP:
                    out.append({**s, "timed": cur, "lines": [[y["who"], y["text"]] for y in cur]})
                    nk = flip.get(s["type"], "close-up")
                    s = {**s, "type": nk, "camera": CAMERA[nk]}
                    cur = []
                cur.append(x)
            out.append({**s, "timed": cur, "lines": [[y["who"], y["text"]] for y in cur]})
        sc["shots"] = out
    return mv


def fit_runtime(mv, target, title_s=TITLE_S, credits_s=CREDITS_S):
    """Set every shot's final 'dur' so the whole film (title + shots + credits) lasts the target seconds (0 = natural length).
    Dialogue never gets cut: if the lines alone are longer than the target the film runs long; returns the overrun in seconds."""
    shots = [s for sc in mv["scenes"] for s in sc["shots"]]
    for s in shots:
        s["dur"] = max(need(s), min(MAX_CLIP, max(MIN_CLIP, s["seconds"])))
    if not target:
        return 0.0
    body = target - title_s - credits_s
    for s in shots:
        s["dur"] = max(need(s), MIN_CLIP)
    total = sum(s["dur"] for s in shots)
    if body <= total:
        return round(total - body, 2)
    for cap in ("plan", "max"):           # 1) lengthen shots toward their planned length, then toward MAX_CLIP
        room = [(s, (min(MAX_CLIP, max(MIN_CLIP, s["seconds"])) if cap == "plan" else MAX_CLIP) - s["dur"]) for s in shots]
        room = [(s, r) for s, r in room if r > 0]
        extra, have = body - sum(s["dur"] for s in shots), sum(r for _, r in room)
        if extra <= 0 or not have:
            continue
        k = min(1.0, extra / have)
        for s, r in room:
            s["dur"] += r * k
    i = 0                                 # 2) still short: add cutaway coverage shots round-robin over the scenes
    kinds = ["wide", "insert", "tracking", "establishing"]
    while body - sum(s["dur"] for sc in mv["scenes"] for s in sc["shots"]) >= MIN_CLIP and i < 400:
        sc = mv["scenes"][i % len(mv["scenes"])]
        left = body - sum(s["dur"] for x in mv["scenes"] for s in x["shots"])
        k = kinds[(i // len(mv["scenes"])) % len(kinds)]
        base = next((s["action"] for s in sc["shots"] if not s["lines"]), sc["shots"][0]["action"])
        cut = new_shot(k, min(MAX_CLIP, left), action=f"{SHOT_TYPES[k]} of the scene: {base}")
        cut.update(dur=min(MAX_CLIP, left), cutaway=True, timed=[])
        sc["shots"].insert(min(len(sc["shots"]), 1 + (i // len(mv["scenes"])) * 2), cut)
        i += 1
    left = body - sum(s["dur"] for sc in mv["scenes"] for s in sc["shots"])     # 3) residual (< MIN_CLIP) to the last shots
    for s in reversed([s for sc in mv["scenes"] for s in sc["shots"]]):
        if abs(left) < 1e-6:
            break
        add = min(left, MAX_CLIP + 1.0 - s["dur"]) if left > 0 else max(left, max(need(s), MIN_CLIP) - s["dur"])
        s["dur"] += add
        left -= add
    return 0.0


def timeline(mv, title_s=TITLE_S):
    """Absolute start / end per shot and per spoken line (lines start LEAD s into their shot). Returns the end of the last shot."""
    t = title_s
    for sc in mv["scenes"]:
        sc["start"] = t
        for s in sc["shots"]:
            s["start"], u = t, t + LEAD
            for x in s.get("timed") or []:
                x["start"], x["end"] = u, u + x["dur"]
                u = x["end"] + GAP
            t += s["dur"]
        sc["end"] = t
    return t


# ---------------------------------------------------------------------------------------------- prompts
def char_seed(base, name):
    return (int(base) + int(hashlib.sha1(name.encode()).hexdigest()[:6], 16)) % 2**31


def shot_prompt(mv, sc, s):
    """Motion prompt: shot type + camera movement + action + fixed character sheet text (same words every shot -> consistency)."""
    said = s["action"] + " " + " ".join(w for w, _ in s["lines"])
    who = [f"{n}: {c['desc']}" for n, c in mv["characters"].items() if c.get("desc") and re.search(r"\b" + re.escape(n.split()[0]) + r"\b", said, re.I)]
    parts = [mv.get("style") or "cinematic film, 35mm, natural light", SHOT_TYPES[s["type"]], sc["heading"], s["action"], "camera: " + s["camera"]]
    if who:
        parts.append("Characters - " + "; ".join(who))
    return ". ".join(p.strip(" .") for p in parts if p)[:900]


def main_char(mv, s):
    for w, _ in s["lines"]:
        if w != "NARRATOR":
            return w
    for n in mv["characters"]:
        if re.search(r"\b" + re.escape(n.split()[0]) + r"\b", s["action"], re.I):
            return n
    return ""


# ---------------------------------------------------------------------------------------------- sound (procedural, CC0 by construction)
SFX_RECIPES = {   # ffmpeg lavfi sources: synthesized noise / tones, no recorded samples
    "rain": "anoisesrc=c=pink:a=0.5:d={d}:r=44100,highpass=f=700,lowpass=f=9000,volume=0.55",
    "wind": "anoisesrc=c=brown:a=0.9:d={d}:r=44100,lowpass=f=420,tremolo=f=0.12:d=0.75,volume=1.6",
    "crowd": "anoisesrc=c=pink:a=0.6:d={d}:r=44100,bandpass=f=650:width_type=h:w=500,tremolo=f=3.3:d=0.45,volume=0.8",
    "gunshot": "anoisesrc=c=white:a=1:d=0.5:r=44100,lowpass=f=3500,afade=t=out:st=0.005:d=0.45:curve=exp,volume=2.2",
    "explosion": "anoisesrc=c=brown:a=1:d=3.5:r=44100,lowpass=f=260,afade=t=in:d=0.015,afade=t=out:st=0.08:d=3.4:curve=exp,volume=5",
    "footsteps": "aevalsrc='0.9*sin(2*PI*85*t)*exp(-35*mod(t\\,0.52))':d={d}:s=44100,lowpass=f=400,volume=0.9",
}


def sfx_file(name, work, d=12.0):
    user = os.path.join(config.root(), "data", "sfx", name + ".wav")      # optional user-supplied CC0 file (docs/MOVIE.md)
    if os.path.exists(user):
        return user
    p = os.path.join(work, f"sfx-{name}.wav")
    if not os.path.exists(p):
        vg._ff(["-f", "lavfi", "-i", SFX_RECIPES[name].format(d=d), "-ac", "1", "-ar", "44100", p])
    return p


def score_expr(mood, total):
    a, b, c = MOODS.get(mood, MOODS["tense"])
    lfo = "(0.65+0.35*sin(2*PI*0.07*t))"
    return (f"aevalsrc='{lfo}*(0.10*sin(2*PI*{a}*t)+0.07*sin(2*PI*{b}*t)+0.06*sin(2*PI*{c}*t)+0.05*sin(2*PI*{a / 2}*t))':d={total:.2f}:s=44100,"
            f"lowpass=f=1400,aecho=0.8:0.7:120|260:0.3|0.2,afade=t=in:d=3,afade=t=out:st={max(0, total - 4):.2f}:d=4")


def events(mv, seed=7):
    """SFX hits: (name, at) or ('footsteps', at, dur), from the scene sound list + per-shot sfx."""
    rnd, ev = random.Random(seed), []
    for sc in mv["scenes"]:
        for s in sc["shots"]:
            sfx = set(s["sfx"]) | ({"gunfire"} if "gunfire" in sc["sound"] and not s["lines"] else set())
            if "gunfire" in sfx:
                t = s["start"] + 0.2
                for _ in range(rnd.randint(2, 5)):
                    ev.append(("gunshot", round(t, 2)))
                    t += rnd.uniform(0.12, 0.6)
            if "explosion" in sfx or ("explosion" in sc["sound"] and s.get("cutaway")):
                ev.append(("explosion", round(s["start"] + min(0.6, s["dur"] / 3), 2)))
            if "footsteps" in sfx:
                ev.append(("footsteps", round(s["start"], 2), round(s["dur"], 2)))
    return ev[:120]


def mix_audio(mv, work, total, music=True, sfx=True, duck=True, mood_default="tense"):
    """Dialogue + ambience/SFX + score -> one 44.1 kHz stereo WAV. Music and ambience are side-chain ducked under dialogue."""
    lines = [x for sc in mv["scenes"] for s in sc["shots"] for x in (s.get("timed") or []) if x.get("wav")]
    dlg = os.path.join(work, "dialogue.wav")
    args, fl = ["-f", "lavfi", "-t", f"{total:.2f}", "-i", "anullsrc=r=44100:cl=mono"], []
    for i, x in enumerate(lines):
        args += ["-i", x["wav"]]
        fl.append(f"[{i + 1}:a]aresample=44100,adelay={int(x['start'] * 1000)}:all=1[d{i}]")
    fl.append("[0:a]" + "".join(f"[d{i}]" for i in range(len(lines))) + f"amix=inputs={len(lines) + 1}:normalize=0:duration=first[out]")
    vg._ff(args + ["-filter_complex", ";".join(fl), "-map", "[out]", "-ac", "1", dlg])
    bed = os.path.join(work, "bed.wav")
    args, fl, n = ["-f", "lavfi", "-t", f"{total:.2f}", "-i", "anullsrc=r=44100:cl=mono"], [], 0
    if sfx:
        for sc in mv["scenes"]:
            for b in [x for x in sc["sound"] if x in BEDS]:
                n += 1
                args += ["-stream_loop", "-1", "-i", sfx_file(b, work)]
                d = sc["end"] - sc["start"]
                fl.append(f"[{n}:a]atrim=0:{d:.2f},afade=t=in:d=0.6,afade=t=out:st={max(0, d - 0.6):.2f}:d=0.6,volume=0.5,adelay={int(sc['start'] * 1000)}:all=1[b{n}]")
        for e in events(mv):
            n += 1
            if e[0] == "footsteps":
                args += ["-i", sfx_file("footsteps", work)]
                fl.append(f"[{n}:a]atrim=0:{e[2]:.2f},volume=0.6,adelay={int(e[1] * 1000)}:all=1[b{n}]")
            else:
                args += ["-i", sfx_file(e[0], work)]
                fl.append(f"[{n}:a]volume={0.55 if e[0] == 'gunshot' else 0.9},adelay={int(e[1] * 1000)}:all=1[b{n}]")
    moods = [sc.get("music") for sc in mv["scenes"] if sc.get("music") and sc.get("music") != "none"]
    if music and not (mv["scenes"] and all(sc.get("music") == "none" for sc in mv["scenes"])):
        n += 1
        args += ["-f", "lavfi", "-i", score_expr((moods or [mood_default])[0], total)]
        fl.append(f"[{n}:a]volume=0.55[b{n}]")
    fl.append("[0:a]" + "".join(f"[b{i}]" for i in range(1, n + 1)) + f"amix=inputs={n + 1}:normalize=0:duration=first[out]")
    vg._ff(args + ["-filter_complex", ";".join(fl), "-map", "[out]", "-ac", "1", bed])
    final = os.path.join(work, "mix.wav")
    if duck:
        g = ("[1:a]asplit=2[sc][dv];[0:a][sc]sidechaincompress=threshold=0.02:ratio=10:attack=15:release=350:makeup=1[ducked];"
             "[ducked][dv]amix=inputs=2:normalize=0:weights='0.8 1.3',alimiter=limit=0.95[out]")
    else:
        g = "[0:a][1:a]amix=inputs=2:normalize=0:weights='0.8 1.3',alimiter=limit=0.95[out]"
    vg._ff(["-i", bed, "-i", dlg, "-filter_complex", g, "-map", "[out]", "-ac", "2", "-ar", "44100", final])
    return {"mix": final, "dialogue": dlg, "bed": bed}


# ---------------------------------------------------------------------------------------------- picture
def layout(w, h, letterbox=True, ratio=2.39):
    """Screen regions. The watermark lives top-right (inside the top letterbox bar when there is one); subtitles live in the
    bottom zone. The two rectangles never intersect, whatever the size (fixes the v2.6 watermark/subtitle overlap)."""
    bar = int(max(0, (h - w / ratio) / 2)) // 2 * 2 if letterbox else 0
    fs = max(12, h // 30)
    wm_y = (bar - fs) // 2 if bar >= fs + 8 else 10
    tw = int(fs * 0.62 * len("JUJUMAN"))
    sub_h = max(int(h * 0.22), bar)
    return {"bar": bar, "wm_font": fs, "wm": (w - tw - 14, wm_y, tw, fs), "subs": (0, h - sub_h, w, sub_h),
            "sub_margin_v": max(10, bar // 2 - 4) if bar else int(h * 0.05)}


def overlaps(a, b):
    return not (a[0] + a[2] <= b[0] or b[0] + b[2] <= a[0] or a[1] + a[3] <= b[1] or b[1] + b[3] <= a[1])


def grade_filter(g):
    g = (g or "none").strip()
    if g.lower().endswith(".cube"):
        p = g if os.path.isabs(g) else os.path.join(config.root(), "data", "luts", g)
        return "lut3d='%s'" % _esc_path(p) if os.path.exists(p) else ""
    return GRADES.get(g.lower(), "")


def motion_filter(kind, fr, w, h):
    """Storyboard preview camera moves per shot type (still image -> moving frame)."""
    zs = round(0.16 / max(fr, 1), 6)
    if kind == "tracking":
        return f"scale={w * 2}:-2,zoompan=z=1.15:x='(iw-iw/zoom)*on/{fr}':y='ih/2-(ih/zoom/2)':d={fr}:s={w}x{h}:fps=24"
    if kind in ("ots", "medium"):
        return f"scale={w * 2}:-2,zoompan=z='1.12':x='(iw-iw/zoom)*(1-on/{fr})':y='ih/2-(ih/zoom/2)':d={fr}:s={w}x{h}:fps=24"
    if kind == "establishing":
        return f"scale={w * 2}:-2,zoompan=z='max(1.2-{zs}*on,1.0)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={fr}:s={w}x{h}:fps=24"
    return f"scale={w * 2}:-2,zoompan=z='min(1+{zs}*on,1.16)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={fr}:s={w}x{h}:fps=24"


def conform(src, out, dur, w, h, lay, grade="", fade_in=False, fade_out=False, still=False, kind="medium"):
    """Any clip (or still keyframe) -> exactly dur seconds at w x h, 24 fps, graded, letterboxed, optional scene fades.
    Short model clips are slowed (<= 1.6x) and then held, so a 2 s clip can fill a 3-5 s shot."""
    vf = []
    if still:
        vf.append(motion_filter(kind, int(round(dur * 24)), w, h))
        inp = ["-loop", "1", "-i", src]
    else:
        k = min(1.6, max(1.0, dur / max(0.1, vg._dur(src))))
        vf += [f"scale={w}:{h}:force_original_aspect_ratio=increase", f"crop={w}:{h}", f"setpts={k:.4f}*PTS", "fps=24",
               "tpad=stop_mode=clone:stop_duration=30"]
        inp = ["-i", src]
    if grade:
        vf.append(grade)
    if lay["bar"]:
        vf.append(f"drawbox=x=0:y=0:w=iw:h={lay['bar']}:color=black:t=fill,drawbox=x=0:y=ih-{lay['bar']}:w=iw:h={lay['bar']}:color=black:t=fill")
    if fade_in:
        vf.append("fade=t=in:st=0:d=0.4")
    if fade_out:
        vf.append(f"fade=t=out:st={max(0, dur - 0.45):.2f}:d=0.45")
    vf.append("format=yuv420p")
    vg._ff(inp + ["-vf", ",".join(vf), "-t", f"{dur:.3f}", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-r", "24"] + SAME_TB + [out])
    return out


def _esc_path(p):
    return p.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def card(out, dur, w, h, lines, kind="title", work="."):
    """Title card (fade in/out) or scrolling end credits. Text comes from a file, so any title is safe to draw."""
    txt = os.path.join(work, f"{kind}.txt")
    with open(txt, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    fs = max(14, h // (14 if kind == "title" else 26))
    if kind == "title":
        a = f"if(lt(t\\,0.8)\\,t/0.8\\,if(gt(t\\,{dur - 0.8:.2f})\\,({dur:.2f}-t)/0.8\\,1))"
        dt = f"drawtext=textfile='{_esc_path(txt)}':fontcolor=white:fontsize={fs}:line_spacing={fs // 2}:x=(w-tw)/2:y=(h-th)/2:alpha='{a}'"
    else:
        dt = f"drawtext=textfile='{_esc_path(txt)}':fontcolor=white:fontsize={fs}:line_spacing={fs // 2}:x=(w-tw)/2:y=h-(t/{dur:.2f})*(h+th+{fs})"
    base = ["-f", "lavfi", "-i", f"color=c=black:s={w}x{h}:d={dur:.2f}:r=24"]
    tail = ["-t", f"{dur:.2f}", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", "-r", "24"] + SAME_TB + [out]
    try:
        vg._ff(base + ["-vf", dt + ",format=yuv420p"] + tail)
        return True
    except RuntimeError:
        vg._ff(base + tail)            # ffmpeg without drawtext: plain black card
        return False


def credits_lines(mv, voices, route_label):
    out = [mv["title"].upper(), "", "Written & directed by", "JUJUMAN", "", "CAST"]
    for n, v in voices.items():
        out.append(f"{n.title() if n == 'NARRATOR' else n}  -  {v['voice']} (synthetic Piper voice)")
    out += ["", "Picture", route_label, "", "Sound & music", "synthesized locally (procedural, no samples)", "", "Made with AIO Hub", "(c) JUJUMAN"]
    return out


def write_srt(mv, path):
    rows, i = [], 0
    for sc in mv["scenes"]:
        for s in sc["shots"]:
            for x in s.get("timed") or []:
                i += 1
                who = "" if x["who"] == "NARRATOR" else x["who"].upper() + ": "
                rows.append(f"{i}\n{vg._ts(x['start'])} --> {vg._ts(x['end'])}\n{who}{x['text']}\n")
    if not rows:
        return None
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(rows))
    return path


# ---------------------------------------------------------------------------------------------- estimates
def estimate(n_shots, mid, ram, g, keyframes=True):
    """Honest render-time estimate for a movie of n_shots on this machine (per shot + total)."""
    if mid == "storyboard":
        per = vg.calc("storyboard", ram, g)["est_s_per_clip"]
        return {"model": mid, "per_shot_s": per, "total_s": per * n_shots, "shots": n_shots, "motion": False}
    pre = {**{k: vg.MODELS[mid][k] for k in ("w", "h", "frames")}, **vg.low_vram_preset(mid, g)}
    c = vg.calc(mid, ram, g, **pre)
    vram = (g or {}).get("vram_gib", 0)
    kf = (25 if vram >= 3 else 90) if keyframes and vg.MODELS[mid].get("i2v") else 0
    per = c["est_s_per_clip"] + kf
    return {"model": mid, "per_shot_s": per, "clip_s": c["est_s_per_clip"], "keyframe_s": kf, "total_s": per * n_shots + 120,
            "shots": n_shots, "clip_seconds": c["seconds"], "w": c["w"], "h": c["h"], "mode": c["mode"], "motion": True}


def shots_for_runtime(seconds, avg=3.6):
    return int(math.ceil(max(0, seconds - TITLE_S - CREDITS_S) / avg))


# ---------------------------------------------------------------------------------------------- entry point
def make(cfg, task, progress=None, g=None, runtime=None, shotlist=None, out_name=None):
    """Story / script / shot list -> finished film MP4. Returns dict like videogen.make plus shots, timeline, handoff."""
    from . import detect, voice
    vc = cfg["engines"]["video"]
    prog = progress or (lambda p: None)
    raw = shotlist or task
    bad = guard.screen_image_prompt(raw)
    if bad:
        raise ValueError(guard.refusal(bad))
    runtime = float(runtime if runtime is not None else (vc.get("runtime") or 0))
    prog({"stage": "plan"})
    mv = parse(shotlist) if shotlist else plan(cfg, task, runtime)
    if runtime:
        mv["runtime"] = runtime
    screen(mv, raw)
    if not mv["scenes"]:
        raise ValueError("Give me a story, a script or a shot list to film.")
    if not (vc.get("narrator", False) or mv.get("narrator")):
        for sc in mv["scenes"]:
            for s in sc["shots"]:
                s["lines"] = [l for l in s["lines"] if l[0] != "NARRATOR"]
    nshots = sum(len(sc["shots"]) for sc in mv["scenes"])
    if nshots > int(vc.get("max_shots", 80)):
        raise ValueError(f"That shot list has {nshots} shots; the limit is {vc.get('max_shots', 80)} (Settings -> Drama Video).")
    route, mid = vg.choose(cfg, g)
    notes = []
    stamp = out_name or time.strftime("movie-%Y%m%d-%H%M%S-") + "%03d" % (int(time.time() * 1000) % 1000)
    work = os.path.join(vg.out_dir(), stamp + ".work")
    os.makedirs(work, exist_ok=True)
    t0 = time.time()
    prog({"stage": "cast"})
    voices = cast(mv, narrator_voice=vc.get("narrator_voice")) if vc.get("voiceover", True) and voice.tts_available(cfg) else {}
    if vc.get("voiceover", True) and not voices:
        notes.append("dialogue skipped: install the Voice add-on for local Piper character voices")
    n = 0
    for sc in mv["scenes"]:
        for s in sc["shots"]:
            s["timed"] = []
            for who, text in s["lines"]:
                x = {"who": who, "text": text, "dur": max(0.8, len(text.split()) / 2.7)}
                if voices.get(who):
                    n += 1
                    x["wav"] = speak(cfg, voices[who], text, os.path.join(work, f"line{n:03d}.wav"))
                    x["dur"] = wav_seconds(x["wav"])
                s["timed"].append(x)
    prog({"stage": "voices", "lines": n, "characters": len(voices)})
    split_long(mv)
    over = fit_runtime(mv, mv.get("runtime") or 0)
    if over > 0.5:
        notes.append(f"runs {over:.0f} s longer than requested: the dialogue alone needs that long")
    timeline(mv)
    W, H = (int(x) for x in str(vc.get("movie_size", "1280x720")).split("x"))
    lay = layout(W, H, vc.get("letterbox", True))
    grade = grade_filter(vc.get("grade") or mv.get("grade") or "war")
    shots = [(sc, s) for sc in mv["scenes"] for s in sc["shots"]]
    clips = [os.path.join(work, f"shot{i:03d}.mp4") for i in range(len(shots))]
    prompts = [shot_prompt(mv, sc, s) for sc, s in shots]
    for p in prompts:
        b = guard.screen_image_prompt(p)
        if b:
            raise ValueError(guard.refusal(b))
    base_seed = int(vc.get("seed") or 1234)
    seeds = [char_seed(base_seed, main_char(mv, s) or sc["heading"]) for sc, s in shots]
    sheet, preview = None, route in ("storyboard", "stub")
    if route == "storyboard" or (route == "local" and vg.MODELS[mid].get("i2v")):
        sheet = reference_sheet(cfg, mv, work, base_seed, notes)
    raw_clips, stills = [None] * len(shots), [False] * len(shots)
    if route == "local":
        g = detect.gpu() if g is None else g
        pre = {**{k: vg.MODELS[mid][k] for k in ("w", "h", "frames")}, **vg.low_vram_preset(mid, g)}
        c = vg.calc(mid, detect.ram_gib(), g, **pre)
        pre.update(mode=vc.get("offload") if vc.get("offload", "auto") != "auto" else c["mode"], precision=c["precision"])
        images = keyframes(cfg, prompts, seeds, work, prog, notes) if vg.MODELS[mid].get("i2v") and vc.get("keyframes", True) else None
        raw_clips = [os.path.join(work, f"raw{i:03d}.mp4") for i in range(len(shots))]
        vg.local_clips(cfg, mid, prompts, raw_clips, pre, base_seed,
                       lambda p: prog({**p, "stage": "shot", "shot": p.get("scene"), "of": len(shots)}) if p.get("stage") == "generate" else prog(p),
                       images=images, seeds=seeds)
    else:
        for i, ((sc, s), p) in enumerate(zip(shots, prompts)):
            prog({"stage": "shot", "shot": i + 1, "of": len(shots), "type": s["type"], "route": route})
            o = os.path.join(work, f"raw{i:03d}.mp4")
            if route == "stub":
                raw_clips[i] = vg.stub_clip(p, o, 640, 360, 2.0, i)
            elif route == "storyboard":
                from . import imagegen
                raw_clips[i], stills[i] = imagegen.generate(cfg, p, seed=seeds[i])["path"], True
            else:
                raw_clips[i] = vg.api_clip(p, o, max(4, s["dur"]))
    prog({"stage": "edit"})
    for i, (sc, s) in enumerate(shots):
        first, last = s is sc["shots"][0], s is sc["shots"][-1]
        fade = sc.get("transition") != "cut"
        conform(raw_clips[i], clips[i], s["dur"], W, H, lay, grade, fade_in=first and fade, fade_out=last and fade, still=stills[i], kind=s["type"])
    route_label = {"local": "official " + vg.MODELS.get(mid, {}).get("label", str(mid)), "storyboard": "storyboard stills (PREVIEW, not motion)",
                   "stub": "test generator (placeholder cards)", "api": "cloud API " + str(mid)}[route]
    text_ok, parts = True, []
    title_s = TITLE_S if vc.get("title_card", True) else 0.0
    if title_s:
        parts.append(os.path.join(work, "title.mp4"))
        text_ok = card(parts[-1], TITLE_S, W, H, ["JUJUMAN presents", "", mv["title"].upper()], "title", work)
    else:
        timeline(mv, 0.0)
    parts += clips
    if vc.get("credits", True):
        parts.append(os.path.join(work, "credits.mp4"))
        text_ok = card(parts[-1], CREDITS_S, W, H, credits_lines(mv, voices, route_label), "credits", work) and text_ok
    if not text_ok:
        notes.append("this ffmpeg has no drawtext filter: title card and credits are plain black")
    lst = os.path.join(work, "list.txt")
    with open(lst, "w") as f:
        f.writelines(f"file '{os.path.abspath(p)}'\n" for p in parts)
    joined = os.path.join(work, "joined.mp4")
    vg._ff(["-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", joined])
    total = vg._dur(joined)
    prog({"stage": "sound"})
    audio = mix_audio(mv, work, total, music=vc.get("music", True), sfx=vc.get("sfx", True), duck=vc.get("duck", True))
    out = os.path.join(vg.out_dir(), stamp + ("-preview" if preview else "") + ".mp4")
    srt = write_srt(mv, os.path.splitext(out)[0] + ".srt") if vc.get("subtitles", True) else None
    vf = []
    if vc.get("watermark", True):
        vf.append(f"drawtext=text='JUJUMAN':fontcolor=white@0.55:fontsize={lay['wm_font']}:x=w-tw-14:y={lay['wm'][1]}:shadowcolor=black@0.4:shadowx=1:shadowy=1")
    if preview:
        vf.append(f"drawtext=text='PREVIEW - storyboard stills, not motion':fontcolor=yellow@0.8:fontsize={max(12, H // 34)}:x=14:y={lay['wm'][1]}")
    burn = bool(vc.get("burn_subtitles", False) and srt)
    if burn:
        vf.append(f"subtitles='{_esc_path(srt)}':force_style='Alignment=2,MarginV={lay['sub_margin_v']},FontSize=18,Outline=1'")
    soft = bool(srt and not burn)
    head = ["-i", joined, "-i", audio["mix"]] + (["-i", srt] if soft else []) + ["-map", "0:v", "-map", "1:a"] + (["-map", "2:s"] if soft else [])
    tail = ["-c:a", "aac", "-b:a", "160k", "-t", f"{total:.3f}"] + (["-c:s", "mov_text", "-metadata:s:s:0", "language=eng"] if soft else []) + ["-movflags", "+faststart", out]
    try:
        vg._ff(head + (["-vf", ",".join(vf), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20"] if vf else ["-c:v", "copy"]) + tail)
    except RuntimeError:
        if not vf:
            raise
        vg._ff(head + ["-c:v", "copy"] + tail)
        notes.append("watermark / labels skipped: this ffmpeg has no drawtext filter")
    if preview:
        notes.append("PREVIEW, not motion: " + ("storyboard stills with camera moves" if route == "storyboard" else "placeholder cards") +
                     ". Install the video tier for your PC (Settings -> Drama Video) for real motion.")
    tl = {"title": mv["title"], "file": os.path.basename(out), "route": route, "model": mid, "duration": round(vg._dur(out), 2), "voices": voices,
          "shots": [{"scene": sc["heading"], "type": s["type"], "start": round(s["start"], 2), "dur": round(s["dur"], 2), "camera": s["camera"],
                     "action": s["action"], "lines": [[x["who"], x["text"], round(x["start"], 2), round(x["end"], 2)] for x in s.get("timed") or []]}
                    for sc, s in shots]}
    tlp = os.path.splitext(out)[0] + ".timeline.json"
    with open(tlp, "w", encoding="utf-8") as f:
        json.dump(tl, f, indent=1)
    with open(os.path.splitext(out)[0] + ".shots.txt", "w", encoding="utf-8") as f:
        f.write(to_text(mv))
    if sheet:
        shutil.copy(sheet, os.path.splitext(out)[0] + ".cast.png")
    if not vc.get("keep_work"):
        shutil.rmtree(work, ignore_errors=True)
    res = {"file": os.path.basename(out), "path": out, "srt": srt and os.path.basename(srt), "route": route, "model": mid, "movie": True,
           "preview": preview, "scenes": len(mv["scenes"]), "shots": len(shots), "seconds": round(time.time() - t0, 1), "duration": tl["duration"],
           "target": mv.get("runtime") or 0, "voices": voices, "timeline": tlp, "notes": notes, "title": mv["title"]}
    res["handoff"] = editor_handoff(res)
    prog({"stage": "done", "file": res["file"]})
    return res


def editor_handoff(res):
    """Clean hook for the Editor agent / team chain: the finished file plus its subtitles and shot timeline (cut points)."""
    d = os.path.dirname(res["path"])
    return {"to": "editor", "video": res["path"], "srt": res["srt"] and os.path.join(d, res["srt"]), "timeline": res["timeline"],
            "hint": "trim / reorder at the shot boundaries in timeline.json; keep the JUJUMAN watermark and the subtitles in sync"}


def reference_sheet(cfg, mv, work, base_seed, notes):
    """One portrait per character with that character's fixed seed, tiled into a reference sheet (saved next to the film)."""
    from . import imagegen
    if not imagegen.local_available(cfg):
        return None
    imgs = []
    for n, c in list(mv["characters"].items())[:6]:
        if not c.get("desc"):
            continue
        try:
            p = f"{mv.get('style') or 'cinematic film still'}. character reference portrait, neutral background. {n}: {c['desc']}"
            imgs.append(imagegen.generate(cfg, p, seed=char_seed(base_seed, n))["path"])
        except Exception as e:
            notes.append("reference sheet skipped: " + config.redact(str(e))[:120])
            return None
    if not imgs:
        return None
    out = os.path.join(work, "cast.png")
    ins = sum((["-i", p] for p in imgs), [])
    fl = "".join(f"[{i}:v]scale=320:320[s{i}];" for i in range(len(imgs))) + "".join(f"[s{i}]" for i in range(len(imgs))) + \
        (f"hstack=inputs={len(imgs)}" if len(imgs) > 1 else "null")
    vg._ff(ins + ["-filter_complex", fl, "-frames:v", "1", out])
    return out


def keyframes(cfg, prompts, seeds, work, prog, notes):
    """Image-to-video: a still keyframe per shot (fixed per-character seed) that the video model then animates."""
    from . import imagegen
    if not imagegen.local_available(cfg):
        notes.append("keyframes skipped (image add-on not installed): text-to-video with fixed seeds instead")
        return None
    out = []
    for i, (p, s) in enumerate(zip(prompts, seeds)):
        prog({"stage": "keyframe", "shot": i + 1, "of": len(prompts)})
        out.append(imagegen.generate(cfg, p, seed=s)["path"])
    return out
