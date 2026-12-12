"""Editor agent (v2.7, built by JUJUMAN): edit videos, photos and documents with open-source tools only.

videos / audio : ffmpeg (trim, cut, split, merge, transitions, crop/resize/rotate, speed, music, volume, titles, fades, subtitles incl.
                 auto-subtitles with the Whisper voice add-on, extract audio/frames, convert, compress for phone / WhatsApp)
photos         : Pillow (+ ImageMagick for odd formats, rembg for background removal, optional AI touch-up with the SD-Turbo image add-on)
documents      : stdlib DOCX/ODT/PDF/CSV handling, vendored pypdf, LibreOffice headless and pandoc for conversions, openpyxl for XLSX

A plain-English instruction ("trim the first 10 seconds and add music") is planned into a list of operations (rules first, the local
model only as a fallback) and run as a pipeline. Originals are never modified: every result is a NEW file in data/outputs/edits.
The image add-on's guardrails (guard.screen_image_prompt) apply to every photo/video instruction and AI touch-up prompt."""
import csv, glob, html, io, json, os, re, shutil, subprocess, sys, tempfile, time, zipfile
from . import config, guard

sys.path.insert(0, os.path.join(config.HUB_DIR, "vendor"))
VIDEO_EXT = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".gif", ".3gp")
AUDIO_EXT = (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".opus")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".heic")
DOC_EXT = (".docx", ".odt", ".md", ".markdown", ".txt", ".html", ".htm", ".pdf", ".xlsx", ".ods", ".csv", ".pptx", ".odp", ".rtf", ".doc", ".ppt", ".xls")
SUB_EXT = (".srt", ".vtt", ".ass")
MAX_UPLOAD = 1024 * 1024 * 1024
EXE = ".exe" if os.name == "nt" else ""
WIN = os.name == "nt"


class EditError(Exception):
    pass


def kind_of(path):
    e = os.path.splitext(str(path))[1].lower()
    return ("video" if e in VIDEO_EXT else "audio" if e in AUDIO_EXT else "image" if e in IMAGE_EXT else
            "doc" if e in DOC_EXT else "subtitle" if e in SUB_EXT else None)


def _ext(p):
    return os.path.splitext(p)[1].lower()


# ---------------------------------------------------------------------------------------------- folders + tools
def inputs_dir():
    p = os.path.join(config.root(), "data", "edits", "inputs")
    os.makedirs(p, exist_ok=True)
    return p


def out_dir():
    p = os.path.join(config.root(), "data", "outputs", "edits")
    os.makedirs(p, exist_ok=True)
    return p


def _pylibs():
    p = os.path.join(config.root(), "runtime", "pylibs")
    if os.path.isdir(p) and p not in sys.path:
        sys.path.insert(0, p)


def _first(*cands):
    for c in cands:
        for x in (glob.glob(c) if any(ch in c for ch in "*?") else [c]):
            if x and os.path.isfile(x):
                return x
    return None


def _which(name, *extra):
    rt = os.path.join(config.root(), "runtime")
    return _first(os.path.join(rt, name, name + EXE), os.path.join(rt, name, "bin", name + EXE), os.path.join(rt, "editor", name + EXE),
                  *extra) or shutil.which(name)


def ffmpeg():
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    return _which("ffmpeg", *( [os.path.join(pf, "ffmpeg", "bin", "ffmpeg.exe"), r"C:\ffmpeg\bin\ffmpeg.exe"] if WIN else []))


def ffprobe():
    f = ffmpeg()
    if f:
        p = os.path.join(os.path.dirname(f), "ffprobe" + EXE)
        if os.path.isfile(p):
            return p
    return shutil.which("ffprobe")


def soffice():
    pf, pf86 = os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    win = [os.path.join(pf, "LibreOffice", "program", "soffice.exe"), os.path.join(pf86, "LibreOffice", "program", "soffice.exe")] if WIN else []
    mac = ["/Applications/LibreOffice.app/Contents/MacOS/soffice"] if sys.platform == "darwin" else []
    return _first(os.path.join(config.root(), "runtime", "libreoffice", "program", "soffice" + EXE), *win, *mac) or \
        shutil.which("soffice") or shutil.which("libreoffice")


def pandoc():
    la = os.environ.get("LOCALAPPDATA", "")
    return _which("pandoc", *([os.path.join(la, "Pandoc", "pandoc.exe"), r"C:\Program Files\Pandoc\pandoc.exe"] if WIN else []),
                  os.path.join(config.root(), "runtime", "pandoc", "pandoc-*", "bin", "pandoc" + EXE))


def magick():
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    return _first(*( [os.path.join(pf, "ImageMagick-*", "magick.exe")] if WIN else [])) or shutil.which("magick") or \
        (shutil.which("convert") if not WIN else None)


def _has(mod):
    _pylibs()
    try:
        __import__(mod)
        return True
    except Exception:
        return False


def tools(cfg=None):
    """What this PC can do right now: {tool: path or bool}."""
    whisper = False
    try:
        from . import voice
        whisper = bool(cfg) and voice.stt_available(cfg)
    except Exception:
        pass
    sd = False
    try:
        from . import imagegen
        sd = bool(cfg) and imagegen.local_available(cfg)
    except Exception:
        pass
    return {"ffmpeg": ffmpeg(), "ffprobe": ffprobe(), "imagemagick": magick(), "libreoffice": soffice(), "pandoc": pandoc(),
            "pillow": _has("PIL"), "rembg": _has("rembg"), "pypdf": _has("pypdf"), "openpyxl": _has("openpyxl"),
            "whisper": whisper, "sd_turbo": sd}


# ---------------------------------------------------------------------------------------------- small helpers
def parse_time(s):
    """'90', '1:30', '00:01:05.5', '10s', '2 min', '1.5 minutes' -> seconds."""
    s = str(s).strip().lower()
    m = re.match(r"^(\d+(?:\.\d+)?)\s*(h|hr|hours?|m|mins?|minutes?|s|secs?|seconds?)?$", s)
    if m:
        n, u = float(m.group(1)), (m.group(2) or "s")[0]
        return n * {"h": 3600, "m": 60, "s": 1}[u]
    parts = s.split(":")
    if 2 <= len(parts) <= 3 and all(re.match(r"^\d+(\.\d+)?$", p) for p in parts):
        v = 0.0
        for p in parts:
            v = v * 60 + float(p)
        return v
    raise EditError(f"can't read the time '{s}'")


def _work():
    return tempfile.mkdtemp(prefix="aio-edit-")


def _tmp(work, ext):
    n = len(os.listdir(work))
    return os.path.join(work, f"step{n:02d}{ext}")


def final_name(src, ext, tag="edit"):
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.splitext(os.path.basename(src or "output"))[0])[:60].strip("._") or "output"
    stem = re.sub(r"-edit-\d{8}-\d{6}(-\d+)?$", "", stem)
    base = f"{stem}-{tag}-{time.strftime('%Y%m%d-%H%M%S')}"
    p, k = os.path.join(out_dir(), base + ext), 1
    while os.path.exists(p):
        k += 1
        p = os.path.join(out_dir(), f"{base}-{k}{ext}")
    return p


def _run(cmd, timeout=3600):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace")
    except subprocess.TimeoutExpired:
        raise EditError(os.path.basename(cmd[0]) + " timed out")
    if p.returncode:
        raise EditError(os.path.basename(cmd[0]) + ": " + config.redact((p.stderr or p.stdout or "")[-400:]).strip())
    return p


def _ff(args, timeout=3600):
    f = ffmpeg()
    if not f:
        raise EditError("ffmpeg is not installed: run  aio-hub addons install editor")
    return _run([f, "-y", "-hide_banner", "-loglevel", "error"] + args, timeout)


def probe(path):
    """{duration, w, h, audio, video, fps} via ffprobe (or ffmpeg -i when ffprobe is missing)."""
    fp = ffprobe()
    if fp:
        p = subprocess.run([fp, "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height,r_frame_rate", "-of", "json", path],
                           capture_output=True, text=True, timeout=60)
        try:
            d = json.loads(p.stdout or "{}")
            st = d.get("streams", [])
            v = next((s for s in st if s.get("codec_type") == "video"), {})
            fr = v.get("r_frame_rate", "0/1").split("/")
            return {"duration": float(d.get("format", {}).get("duration") or 0), "w": int(v.get("width") or 0), "h": int(v.get("height") or 0),
                    "audio": any(s.get("codec_type") == "audio" for s in st), "video": bool(v),
                    "fps": round(float(fr[0]) / float(fr[1] or 1), 2) if len(fr) == 2 and float(fr[1] or 0) else 0}
        except (ValueError, ZeroDivisionError):
            pass
    p = subprocess.run([ffmpeg(), "-hide_banner", "-i", path], capture_output=True, text=True, timeout=60)
    e = p.stderr
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", e)
    wh = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", e)
    return {"duration": int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0,
            "w": int(wh.group(1)) if wh else 0, "h": int(wh.group(2)) if wh else 0, "audio": "Audio:" in e, "video": "Video:" in e, "fps": 0}


V_ENC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p"]
A_ENC = ["-c:a", "aac", "-b:a", "160k"]


def _enc(out):
    e = _ext(out)
    if e == ".webm":
        return ["-c:v", "libvpx-vp9", "-b:v", "0", "-crf", "34", "-deadline", "realtime", "-cpu-used", "8", "-c:a", "libopus"]
    if e in AUDIO_EXT:
        return {".mp3": ["-c:a", "libmp3lame", "-q:a", "3"], ".wav": ["-c:a", "pcm_s16le"], ".ogg": ["-c:a", "libvorbis"],
                ".opus": ["-c:a", "libopus"], ".flac": ["-c:a", "flac"]}.get(e, A_ENC)
    return V_ENC + A_ENC + (["-movflags", "+faststart"] if e in (".mp4", ".m4v", ".mov") else [])


def _even(n):
    return max(2, int(n) // 2 * 2)


def _font():
    for c in ([r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\arial.ttf"] if WIN else
              ["/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/Library/Fonts/Arial.ttf"] if sys.platform == "darwin" else
              ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
               "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"]):
        if os.path.isfile(c):
            return c
    g = glob.glob("/usr/share/fonts/**/*.ttf", recursive=True)
    return g[0] if g else None


def _fesc(path):
    """Escape a path for use inside an ffmpeg filter argument."""
    return path.replace("\\", "/").replace(":", r"\:").replace("'", r"\'")


# ================================================================================ VIDEO / AUDIO (ffmpeg)
def v_trim(src, out, start=0, end=None, duration=None):
    d = probe(src)["duration"]
    start = parse_time(start) if start not in (None, "") else 0.0
    if end not in (None, ""):
        end = parse_time(str(end).lstrip("-")) if not str(end).startswith("-") else max(0.0, d - parse_time(str(end)[1:]))
    if duration not in (None, ""):
        end = start + parse_time(duration)
    end = min(end, d) if end and d else end
    if end is not None and end <= start:
        raise EditError(f"nothing left after trimming (start {start:g}s, end {end:g}s, length {d:g}s)")
    _ff(["-ss", f"{start:.3f}", "-i", src] + (["-t", f"{end - start:.3f}"] if end else []) + _enc(out) + [out])
    return out


def v_cut(src, out, start, end):
    a, b = parse_time(start), parse_time(end)
    info = probe(src)
    keep = f"not(between(t,{a:.3f},{b:.3f}))"
    args = ["-i", src]
    if info["video"]:
        args += ["-vf", f"select='{keep}',setpts=N/FRAME_RATE/TB"]
    if info["audio"]:
        args += ["-af", f"aselect='{keep}',asetpts=N/SR/TB"]
    _ff(args + _enc(out) + [out])
    return out


def v_split(src, out, at=None, every=None):
    d = probe(src)["duration"]
    pts = sorted({parse_time(x) for x in (at or [])}) if at else []
    if every:
        e = parse_time(every)
        pts = [round(e * k, 3) for k in range(1, int(d // e) + 1) if e * k < d - 0.05]
    pts = [p for p in pts if 0 < p < d]
    if not pts:
        raise EditError("tell me where to split, e.g. 'split at 10s' or 'split every 30 seconds'")
    edges = [0.0] + pts + [d]
    outs = []
    base, ext = os.path.splitext(out)
    for k in range(len(edges) - 1):
        o = f"{base}-part{k + 1}{ext}"
        _ff(["-ss", f"{edges[k]:.3f}", "-i", src, "-t", f"{edges[k + 1] - edges[k]:.3f}"] + _enc(o) + [o])
        outs.append(o)
    return outs


def _norm_inputs(srcs, w=None, h=None, fps=30):
    infos = [probe(s) for s in srcs]
    w = _even(w or next((i["w"] for i in infos if i["w"]), 1280))
    h = _even(h or next((i["h"] for i in infos if i["h"]), 720))
    args, fl, extra = [], [], len(srcs)
    for s in srcs:
        args += ["-i", s]
    for k, (s, i) in enumerate(zip(srcs, infos)):
        fl.append(f"[{k}:v]scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps},format=yuv420p[v{k}]")
        if i["audio"]:
            fl.append(f"[{k}:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[a{k}]")
        else:
            args += ["-f", "lavfi", "-t", f"{i['duration']:.3f}", "-i", "anullsrc=r=44100:cl=stereo"]
            fl.append(f"[{extra}:a]aformat=sample_fmts=fltp:channel_layouts=stereo[a{k}]")
            extra += 1
    return args, fl, infos


def v_concat(srcs, out):
    if len(srcs) < 2:
        raise EditError("merging needs two or more clips")
    args, fl, _ = _norm_inputs(srcs)
    n = len(srcs)
    fl.append("".join(f"[v{k}][a{k}]" for k in range(n)) + f"concat=n={n}:v=1:a=1[v][a]")
    _ff(args + ["-filter_complex", ";".join(fl), "-map", "[v]", "-map", "[a]"] + _enc(out) + [out])
    return out


XFADES = {"fade": "fade", "crossfade": "fade", "dissolve": "dissolve", "wipe": "wipeleft", "slide": "slideleft", "zoom": "zoomin",
          "circle": "circleopen", "black": "fadeblack", "white": "fadewhite", "pixelize": "pixelize"}


def v_transition(srcs, out, style="fade", duration=1.0):
    if len(srcs) < 2:
        raise EditError("a transition needs two or more clips")
    args, fl, infos = _norm_inputs(srcs)
    d = float(duration)
    if min(i["duration"] for i in infos) <= d:
        d = max(0.2, min(i["duration"] for i in infos) / 2)
    tr = XFADES.get(style, style if re.match(r"^[a-z]+$", style or "") else "fade")
    pv, pa, acc = "v0", "a0", infos[0]["duration"]
    for k in range(1, len(srcs)):
        off = acc - d
        fl.append(f"[{pv}][v{k}]xfade=transition={tr}:duration={d:.3f}:offset={off:.3f}[vx{k}]")
        fl.append(f"[{pa}][a{k}]acrossfade=d={d:.3f}[ax{k}]")
        pv, pa, acc = f"vx{k}", f"ax{k}", off + infos[k]["duration"]
    _ff(args + ["-filter_complex", ";".join(fl), "-map", f"[{pv}]", "-map", f"[{pa}]"] + _enc(out) + [out])
    return out


ASPECTS = {"square": (1, 1), "1:1": (1, 1), "9:16": (9, 16), "vertical": (9, 16), "portrait": (4, 5), "4:5": (4, 5), "16:9": (16, 9),
           "landscape": (16, 9), "widescreen": (16, 9), "4:3": (4, 3), "3:4": (3, 4)}


def _crop_box(W, H, aspect=None, w=None, h=None, x=None, y=None):
    if aspect:
        a, b = ASPECTS.get(str(aspect), None) or tuple(int(v) for v in str(aspect).split(":"))
        if W / H > a / b:
            h_, w_ = H, round(H * a / b)
        else:
            w_, h_ = W, round(W * b / a)
        w, h = w_, h_
    w, h = min(int(w or W), W), min(int(h or H), H)
    x = (W - w) // 2 if x in (None, "") else int(x)
    y = (H - h) // 2 if y in (None, "") else int(y)
    return w, h, x, y


def v_crop(src, out, aspect=None, w=None, h=None, x=None, y=None):
    i = probe(src)
    w, h, x, y = _crop_box(i["w"], i["h"], aspect, w, h, x, y)
    _ff(["-i", src, "-vf", f"crop={_even(w)}:{_even(h)}:{x}:{y}"] + _enc(out) + [out])
    return out


def _scale_expr(w=None, h=None, preset=None, percent=None):
    if preset:
        h = int(str(preset).rstrip("p"))
        return f"scale=-2:{h}"
    if percent:
        f = float(percent) / 100
        return f"scale=trunc(iw*{f}/2)*2:trunc(ih*{f}/2)*2"
    return f"scale={_even(w) if w else -2}:{_even(h) if h else -2}"


def v_resize(src, out, w=None, h=None, preset=None, percent=None):
    _ff(["-i", src, "-vf", _scale_expr(w, h, preset, percent)] + _enc(out) + [out])
    return out


def v_rotate(src, out, degrees=90, flip=None):
    f = {"h": "hflip", "horizontal": "hflip", "v": "vflip", "vertical": "vflip"}.get(flip or "")
    if not f:
        deg = int(float(degrees)) % 360
        f = {90: "transpose=1", 180: "transpose=1,transpose=1", 270: "transpose=2", 0: "null"}.get(deg)
        if not f:
            f = f"rotate={deg}*PI/180"
    _ff(["-i", src, "-vf", f] + _enc(out) + [out])
    return out


def _atempo(f):
    parts = []
    while f > 2.0:
        parts.append("atempo=2.0")
        f /= 2.0
    while f < 0.5:
        parts.append("atempo=0.5")
        f /= 0.5
    parts.append(f"atempo={f:.4f}")
    return ",".join(parts)


def v_speed(src, out, factor=2.0):
    f = float(factor)
    if not 0.1 <= f <= 16:
        raise EditError("speed must be between 0.1x and 16x")
    i = probe(src)
    args = ["-i", src]
    if i["video"]:
        args += ["-vf", f"setpts=PTS/{f:.4f}"]
    if i["audio"]:
        args += ["-af", _atempo(f)]
    _ff(args + _enc(out) + [out])
    return out


def v_add_music(src, out, music=None, volume=0.35, replace=False, loop=True):
    if not music:
        raise EditError("add a music/audio file too (drop it in the Editor tab, or name the file), then ask again")
    i = probe(src)
    vol = float(volume)
    args = ["-i", src] + (["-stream_loop", "-1"] if loop else []) + ["-i", music]
    if replace or not i["audio"]:
        fl = f"[1:a]volume={1.0 if replace else vol:.3f},atrim=0:{i['duration']:.3f}[a]"
    else:
        fl = f"[1:a]volume={vol:.3f}[m];[0:a][m]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[a]"
    maps = (["-map", "0:v"] if i["video"] else []) + ["-map", "[a]"]
    _ff(args + ["-filter_complex", fl] + maps + _enc(out) + ["-t", f"{i['duration']:.3f}", out])
    return out


def v_volume(src, out, factor=1.0, mute=False):
    vid = probe(src)["video"]
    if mute:
        _ff(["-i", src, "-an"] + V_ENC + [out])
    else:
        _ff(["-i", src, "-af", f"volume={float(factor):.3f}"] + (["-c:v", "copy"] + A_ENC if vid and _ext(out) not in AUDIO_EXT else _enc(out)) + [out])
    return out


POS = {"top": "x=(w-text_w)/2:y=h*0.06", "bottom": "x=(w-text_w)/2:y=h-text_h-h*0.08", "center": "x=(w-text_w)/2:y=(h-text_h)/2",
       "top-left": "x=w*0.04:y=h*0.05", "top-right": "x=w-text_w-w*0.04:y=h*0.05", "bottom-left": "x=w*0.04:y=h-text_h-h*0.06",
       "bottom-right": "x=w-text_w-w*0.04:y=h-text_h-h*0.06"}


def v_text(src, out, text, position="bottom", start=None, end=None, size=None, color="white"):
    if not text:
        raise EditError("what should the text say? put it in quotes, e.g. add a title 'Chapter One'")
    work = os.path.dirname(out)
    tf = os.path.join(work, f"text-{abs(hash(text)) % 99999}.txt")
    with open(tf, "w", encoding="utf-8") as f:
        f.write(text)
    i = probe(src)
    size = int(size or max(18, (i["h"] or 720) // (9 if position == "center" else 16)))
    font = _font()
    col = re.sub(r"[^a-zA-Z0-9#]", "", color or "white") or "white"
    dt = (f"drawtext=textfile='{_fesc(tf)}':" + (f"fontfile='{_fesc(font)}':" if font else "") +
          f"fontsize={size}:fontcolor={col}:borderw=2:bordercolor=black@0.7:box=1:boxcolor=black@0.25:boxborderw={size // 3}:" + POS.get(position, POS["bottom"]))
    if start not in (None, "") or end not in (None, ""):
        a = parse_time(start or 0)
        b = parse_time(end) if end not in (None, "") else (i["duration"] or 1e6)
        dt += f":enable='between(t,{a:.2f},{b:.2f})'"
    _ff(["-i", src, "-vf", dt] + _enc(out) + [out])
    return out


def v_fade(src, out, fade_in=1.0, fade_out=1.0):
    i = probe(src)
    d = i["duration"]
    vf, af = [], []
    if fade_in:
        vf.append(f"fade=t=in:st=0:d={float(fade_in):.2f}")
        af.append(f"afade=t=in:st=0:d={float(fade_in):.2f}")
    if fade_out:
        st = max(0.0, d - float(fade_out))
        vf.append(f"fade=t=out:st={st:.2f}:d={float(fade_out):.2f}")
        af.append(f"afade=t=out:st={st:.2f}:d={float(fade_out):.2f}")
    args = ["-i", src]
    if i["video"] and vf:
        args += ["-vf", ",".join(vf)]
    if i["audio"] and af:
        args += ["-af", ",".join(af)]
    _ff(args + _enc(out) + [out])
    return out


def v_subtitles(src, out, subs=None, burn=False):
    if not subs:
        raise EditError("add a .srt subtitle file, or ask for auto subtitles")
    if burn:
        _ff(["-i", src, "-vf", f"subtitles='{_fesc(subs)}'"] + _enc(out) + [out])
    else:
        sc = "webvtt" if _ext(out) == ".webm" else "srt" if _ext(out) == ".mkv" else "mov_text"
        _ff(["-i", src, "-i", subs, "-map", "0", "-map", "1:0", "-c:v", "copy", "-c:a", "copy", "-c:s", sc, "-metadata:s:s:0", "language=eng", out])
    return out


def _srt_ts(s):
    ms = int(round(s * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def write_srt(segments, path):
    with open(path, "w", encoding="utf-8") as f:
        for k, (a, b, t) in enumerate(segments, 1):
            f.write(f"{k}\n{_srt_ts(a)} --> {_srt_ts(b)}\n{t.strip()}\n\n")
    return path


def transcribe_segments(cfg, media, language=None):
    """[(start, end, text)] from the Whisper voice add-on (faster-whisper, CPU int8)."""
    from . import voice
    if not voice.stt_available(cfg):
        raise EditError("auto subtitles need the Voice add-on (Whisper): aio-hub addons install voice")
    wav = media + ".16k.wav"
    _ff(["-i", media, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav])
    from faster_whisper import WhisperModel
    name = cfg["engines"]["voice"].get("stt_model", "base.en")
    m = WhisperModel(os.path.join(config.root(), "models", "whisper", name), device="cpu", compute_type="int8", cpu_threads=min(8, os.cpu_count() or 4))
    segs, _ = m.transcribe(wav, language=language or ("en" if name.endswith(".en") else None), beam_size=1, vad_filter=True)
    return [(s.start, s.end, s.text) for s in segs if s.text.strip()]


def v_auto_subtitles(src, out, burn=False, language=None, cfg=None, _segments=None):
    segs = _segments if _segments is not None else transcribe_segments(cfg or config.load_config(), src, language)
    if not segs:
        raise EditError("no speech found to subtitle")
    srt = os.path.splitext(out)[0] + ".srt"
    write_srt(segs, srt)
    v_subtitles(src, out, srt, burn)
    return [out, srt]


def v_extract_audio(src, out):
    _ff(["-i", src, "-vn"] + _enc(out) + [out])
    return out


def v_frames(src, out, at=None, every=None, count=None):
    base = os.path.splitext(out)[0]
    if at not in (None, ""):
        o = base + ".png"
        _ff(["-ss", f"{parse_time(at):.3f}", "-i", src, "-frames:v", "1", o])
        return o
    d = probe(src)["duration"] or 1
    e = parse_time(every) if every else (d / int(count) if count else max(1.0, d / 10))
    _ff(["-i", src, "-vf", f"fps=1/{e:.4f}", "-frames:v", "60", base + "-%03d.png"])
    return sorted(glob.glob(glob.escape(base) + "-*.png"))


def v_convert(src, out):
    e = _ext(out)
    if e == ".gif":
        _ff(["-i", src, "-vf", "fps=12,scale='min(480,iw)':-2:flags=lanczos,split[a][b];[a]palettegen[p];[b][p]paletteuse", "-loop", "0", out])
    elif e in AUDIO_EXT:
        v_extract_audio(src, out)
    else:
        _ff(["-i", src] + _enc(out) + [out])
    return out


def v_compress(src, out, target="whatsapp", size_mb=None):
    i = probe(src)
    d = max(1.0, i["duration"])
    limit = float(size_mb or (15.5 if target == "whatsapp" else 0))
    scale = "scale='if(gt(iw,ih),min(1280,iw),-2)':'if(gt(iw,ih),-2,min(1280,ih))'" if target == "whatsapp" else \
        "scale='if(gt(iw,ih),min(1280,iw),-2)':'if(gt(iw,ih),-2,min(1280,ih))'"
    args = ["-i", src] + (["-vf", scale + ",format=yuv420p"] if i["video"] else [])
    if limit:
        kbps = max(80, int(limit * 8192 * 0.92 / d) - 96)
        args += ["-c:v", "libx264", "-preset", "veryfast", "-b:v", f"{kbps}k", "-maxrate", f"{int(kbps * 1.2)}k", "-bufsize", f"{kbps * 2}k"]
    else:
        args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "28"]
    args += ["-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-movflags", "+faststart", "-profile:v", "main"]
    _ff(args + [out])
    return out


# ================================================================================ PHOTOS (Pillow / ImageMagick / rembg / SD-Turbo)
def _img(src):
    _pylibs()
    from PIL import Image, ImageOps
    try:
        im = Image.open(src)
        im.load()
    except Exception:
        mg = magick()
        if not mg:
            raise EditError("can't open this image (install ImageMagick for HEIC/odd formats)")
        tmp = src + ".conv.png"
        _run([mg, src, tmp])
        im = Image.open(tmp)
        im.load()
    return ImageOps.exif_transpose(im)


def _save(im, out):
    e = _ext(out)
    if e in (".jpg", ".jpeg") and im.mode not in ("RGB", "L"):
        bg = __import__("PIL.Image", fromlist=["x"]).new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[-1] if im.mode in ("RGBA", "LA") else None)
        im = bg
    kw = {"quality": 92} if e in (".jpg", ".jpeg", ".webp") else {}
    if e == ".pdf":
        im = im.convert("RGB")
    im.save(out, **kw)
    return out


def p_crop(src, out, aspect=None, w=None, h=None, x=None, y=None):
    im = _img(src)
    w, h, x, y = _crop_box(im.width, im.height, aspect, w, h, x, y)
    return _save(im.crop((x, y, x + w, y + h)), out)


def p_resize(src, out, w=None, h=None, preset=None, percent=None):
    im = _img(src)
    if percent:
        w, h = int(im.width * float(percent) / 100), int(im.height * float(percent) / 100)
    elif preset:
        h = int(str(preset).rstrip("p"))
        w = None
    if w and not h:
        h = round(im.height * int(w) / im.width)
    if h and not w:
        w = round(im.width * int(h) / im.height)
    return _save(im.resize((max(1, int(w)), max(1, int(h))), 1), out)


def p_rotate(src, out, degrees=90, flip=None):
    from PIL import ImageOps
    im = _img(src)
    if flip in ("h", "horizontal"):
        im = ImageOps.mirror(im)
    elif flip in ("v", "vertical"):
        im = ImageOps.flip(im)
    else:
        im = im.rotate(-float(degrees), expand=True)        # positive = clockwise, like the video rotate
    return _save(im, out)


def p_adjust(src, out, brightness=1.0, contrast=1.0, saturation=1.0, sharpness=1.0):
    from PIL import ImageEnhance
    im = _img(src)
    a = im.split()[-1] if im.mode == "RGBA" else None
    im2 = im.convert("RGB")
    for cls, f in ((ImageEnhance.Brightness, brightness), (ImageEnhance.Contrast, contrast), (ImageEnhance.Color, saturation),
                   (ImageEnhance.Sharpness, sharpness)):
        if float(f) != 1.0:
            im2 = cls(im2).enhance(float(f))
    if a:
        im2.putalpha(a)
    return _save(im2, out)


def p_filter(src, out, name="grayscale"):
    from PIL import ImageFilter, ImageOps, ImageEnhance
    im = _img(src).convert("RGB")
    n = (name or "").lower()
    if n in ("grayscale", "greyscale", "bw", "black and white", "mono"):
        im = ImageOps.grayscale(im)
    elif n == "sepia":
        g = ImageOps.grayscale(im)
        im = ImageOps.colorize(g, "#2e1f0f", "#f3e3c3")
    elif n == "vintage":
        im = ImageOps.colorize(ImageOps.grayscale(im), "#3a2a1a", "#f6e7cc").filter(ImageFilter.GaussianBlur(0.6))
        im = ImageEnhance.Contrast(im).enhance(0.85)
    elif n in ("invert", "negative"):
        im = ImageOps.invert(im)
    elif n == "blur":
        im = im.filter(ImageFilter.GaussianBlur(3))
    elif n == "sharpen":
        im = im.filter(ImageFilter.UnsharpMask(2, 140, 2))
    elif n == "emboss":
        im = im.filter(ImageFilter.EMBOSS)
    elif n in ("sketch", "contour"):
        im = ImageOps.grayscale(im).filter(ImageFilter.CONTOUR)
    elif n == "posterize":
        im = ImageOps.posterize(im, 3)
    elif n in ("auto", "enhance"):
        im = ImageEnhance.Sharpness(ImageEnhance.Color(ImageOps.autocontrast(im, cutoff=1)).enhance(1.12)).enhance(1.3)
    else:
        raise EditError(f"unknown filter '{name}' (try grayscale, sepia, vintage, invert, blur, sharpen, emboss, sketch, posterize)")
    return _save(im, out)


def _pfont(size):
    from PIL import ImageFont
    f = _font()
    try:
        return ImageFont.truetype(f, size) if f else ImageFont.load_default()
    except Exception:
        return ImageFont.load_default()


def p_text(src, out, text, position="bottom", size=None, color="white", opacity=1.0):
    from PIL import Image, ImageDraw
    if not text:
        raise EditError("what should the text say? put it in quotes")
    im = _img(src).convert("RGBA")
    size = int(size or max(14, im.height // 14))
    layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    font = _pfont(size)
    l, t, r, b = d.textbbox((0, 0), text, font=font, stroke_width=max(1, size // 18))
    tw, th = r - l, b - t
    mx, my = int(im.width * 0.04), int(im.height * 0.05)
    pos = {"top": ((im.width - tw) // 2, my), "center": ((im.width - tw) // 2, (im.height - th) // 2), "top-left": (mx, my),
           "top-right": (im.width - tw - mx, my), "bottom-left": (mx, im.height - th - my), "bottom-right": (im.width - tw - mx, im.height - th - my)
           }.get(position, ((im.width - tw) // 2, im.height - th - my))
    a = int(255 * float(opacity))
    from PIL import ImageColor
    try:
        rgb = ImageColor.getrgb(color or "white")[:3]
    except ValueError:
        rgb = (255, 255, 255)
    d.text((pos[0] - l, pos[1] - t), text, font=font, fill=rgb + (a,), stroke_width=max(1, size // 18), stroke_fill=(0, 0, 0, int(a * 0.7)))
    return _save(Image.alpha_composite(im, layer), out)


def p_watermark(src, out, text="JUJUMAN", logo=None, opacity=0.45, position="bottom-right"):
    if logo:
        from PIL import Image
        im = _img(src).convert("RGBA")
        lg = _img(logo).convert("RGBA")
        s = im.width * 0.18 / lg.width
        lg = lg.resize((max(1, int(lg.width * s)), max(1, int(lg.height * s))))
        lg.putalpha(lg.split()[-1].point(lambda v: int(v * float(opacity))))
        im.alpha_composite(lg, (im.width - lg.width - int(im.width * 0.03), im.height - lg.height - int(im.height * 0.03)))
        return _save(im, out)
    im = _img(src)
    return p_text(src, out, text or "JUJUMAN", position, max(12, im.height // 24), "white", opacity)


def p_collage(srcs, out, cols=None, gap=8, bg="white"):
    from PIL import Image
    if len(srcs) < 2:
        raise EditError("a collage needs two or more photos")
    ims = [_img(s).convert("RGB") for s in srcs]
    cols = int(cols or (2 if len(ims) <= 4 else 3))
    rows = -(-len(ims) // cols)
    cell = 512
    canvas = Image.new("RGB", (cols * cell + (cols + 1) * gap, rows * cell + (rows + 1) * gap), bg)
    for k, im in enumerate(ims):
        im.thumbnail((cell, cell))
        cx, cy = k % cols, k // cols
        canvas.paste(im, (gap + cx * (cell + gap) + (cell - im.width) // 2, gap + cy * (cell + gap) + (cell - im.height) // 2))
    return _save(canvas, out)


def _cutout(src):
    if not _has("rembg"):
        raise EditError("background removal needs rembg: aio-hub addons install editor")
    from rembg import remove, new_session
    os.environ.setdefault("U2NET_HOME", os.path.join(config.root(), "models", "rembg"))
    return remove(_img(src).convert("RGBA"), session=new_session(os.environ.get("AIO_REMBG_MODEL", "u2netp")))


def p_remove_bg(src, out):
    if _ext(out) in (".jpg", ".jpeg"):
        out = os.path.splitext(out)[0] + ".png"
    return _save(_cutout(src), out)


def p_replace_bg(src, out, color="white", background=None, _cut=None):
    from PIL import Image, ImageColor
    fg = _cut if _cut is not None else _cutout(src)
    if background:
        bg = _img(background).convert("RGBA").resize(fg.size)
    else:
        try:
            bg = Image.new("RGBA", fg.size, ImageColor.getrgb(color or "white"))
        except ValueError:
            raise EditError(f"unknown colour '{color}'")
    bg.alpha_composite(fg)
    return _save(bg, out)


def p_convert(src, out):
    return _save(_img(src), out)


def p_touch_up(src, out, prompt=None, strength=0.3, cfg=None):
    """Local enhance (auto-contrast, colour, sharpen). With a prompt: AI img2img touch-up via the SD-Turbo image add-on, screened by
    the same image guardrails as the image maker."""
    if not prompt:
        return p_filter(src, out, "auto")
    bad = guard.screen_image_prompt(prompt)
    if bad:
        raise ValueError(guard.refusal(bad))
    from . import imagegen
    cfg = cfg or config.load_config()
    if not imagegen.local_available(cfg):
        raise EditError("AI touch-up needs the Image add-on (SD-Turbo): aio-hub addons install image")
    kind, exe = imagegen.sd_binaries()[0]
    ic = cfg["engines"]["image"]
    tmpin = out + ".in.png"
    im = _img(src).convert("RGB")
    im.thumbnail((768, 768))
    im = im.resize((max(64, im.width // 64 * 64), max(64, im.height // 64 * 64)))
    im.save(tmpin)
    _run([exe, "-M", "img2img", "-m", imagegen.model_path(cfg), "-i", tmpin, "-p", imagegen.clean_prompt(prompt), "--strength", str(float(strength)),
          "-o", out if _ext(out) == ".png" else out + ".png", "--steps", str(ic.get("steps", 4)), "--cfg-scale", str(ic.get("cfg", 1.0)),
          "-W", str(im.width), "-H", str(im.height), "--vae-tiling"] + (["--clip-on-cpu"] if kind != "cpu" else []), 1800)
    if _ext(out) != ".png":
        _save(_img(out + ".png"), out)
    return out


# ================================================================================ DOCUMENTS
W_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _x(s):
    return html.escape(s, quote=False)


def write_docx(text, out, title=None):
    """Minimal valid DOCX from plain text / simple markdown (# headings, - bullets, **bold** lines)."""
    paras = []
    if title:
        paras.append(f'<w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:rPr><w:b/><w:sz w:val="36"/></w:rPr><w:t xml:space="preserve">{_x(title)}</w:t></w:r></w:p>')
    for line in (text or "").splitlines():
        m = re.match(r"^(#{1,6})\s+(.*)", line)
        if m:
            sz = {1: 32, 2: 28, 3: 26}.get(len(m.group(1)), 24)
            paras.append(f'<w:p><w:r><w:rPr><w:b/><w:sz w:val="{sz}"/></w:rPr><w:t xml:space="preserve">{_x(m.group(2))}</w:t></w:r></w:p>')
            continue
        b = re.match(r"^\s*[-*•]\s+(.*)", line)
        t = ("• " + b.group(1)) if b else line
        t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
        paras.append(f'<w:p><w:r><w:t xml:space="preserve">{_x(t)}</w:t></w:r></w:p>')
    body = "".join(paras) + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134"/></w:sectPr>'
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {W_NS}><w:body>{body}</w:body></w:document>')
    return out


def write_pdf(text, out, title=None):
    """Plain-text PDF (Helvetica, A4, word-wrapped) with no dependencies."""
    import textwrap
    lines = ([title.upper(), ""] if title else [])
    for ln in (text or "").splitlines() or [""]:
        ln = re.sub(r"^#{1,6}\s+", "", ln).replace("**", "")
        lines += textwrap.wrap(ln, 92) or [""]
    pages = [lines[i:i + 60] for i in range(0, len(lines), 60)] or [[]]
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    kids = []
    for pg in pages:
        s = "BT /F1 10 Tf 50 800 Td 13 TL " + " ".join("(" + l.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ") '" for l in pg) + " ET"
        data = s.encode("cp1252", "replace")
        objs.append(f"<< /Length {len(data)} >>\nstream\n".encode() + data + b"\nendstream")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> /Contents {len(objs)} 0 R >>")
        kids.append(len(objs))
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>"
    buf, offs = io.BytesIO(), []
    buf.write(b"%PDF-1.4\n")
    for k, o in enumerate(objs, 1):
        offs.append(buf.tell())
        buf.write(f"{k} 0 obj\n".encode() + (o if isinstance(o, bytes) else o.encode()) + b"\nendobj\n")
    x = buf.tell()
    buf.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + "".join(f"{o:010d} 00000 n \n" for o in offs).encode())
    buf.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode())
    with open(out, "wb") as f:
        f.write(buf.getvalue())
    return out


def _md_to_html(text, title=None):
    out = [f"<h1>{_x(title)}</h1>"] if title else []
    for ln in (text or "").splitlines():
        m = re.match(r"^(#{1,6})\s+(.*)", ln)
        out.append(f"<h{len(m.group(1))}>{_x(m.group(2))}</h{len(m.group(1))}>" if m else
                   f"<li>{_x(ln.strip()[2:])}</li>" if re.match(r"^\s*[-*]\s", ln) else f"<p>{_x(ln)}</p>" if ln.strip() else "")
    return "<!doctype html><meta charset='utf-8'><title>" + _x(title or "Document") + "</title><body>" + "\n".join(o for o in out if o) + "</body>"


def doc_text(path):
    """Plain text of a document (for previews, the reviewer and the voice agent)."""
    e = _ext(path)
    if e in (".txt", ".md", ".markdown", ".csv"):
        return open(path, encoding="utf-8", errors="replace").read()
    if e in (".html", ".htm"):
        return re.sub(r"\s+\n", "\n", html.unescape(re.sub(r"<[^>]+>", "\n", open(path, encoding="utf-8", errors="replace").read()))).strip()
    if e == ".docx":
        x = zipfile.ZipFile(path).read("word/document.xml").decode("utf-8", "replace")
        return "\n".join(html.unescape("".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", p))) for p in re.findall(r"<w:p[ >].*?</w:p>", x, re.S))
    if e == ".odt":
        x = zipfile.ZipFile(path).read("content.xml").decode("utf-8", "replace")
        return "\n".join(html.unescape(re.sub(r"<[^>]+>", "", p)) for p in re.findall(r"<text:[ph][ >].*?</text:[ph]>", x, re.S))
    if e == ".pdf":
        from pypdf import PdfReader
        return "\n".join((pg.extract_text() or "") for pg in PdfReader(path).pages)
    if e == ".xlsx" and _has("openpyxl"):
        import openpyxl
        wb = openpyxl.load_workbook(path, data_only=True)
        return "\n".join(",".join("" if c is None else str(c) for c in row) for row in wb.active.iter_rows(values_only=True))
    return ""


def _rezip(src, out, edits):
    """Copy a zip (DOCX/ODT) with some members replaced; ODT keeps 'mimetype' first and stored."""
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zo:
        names = zi.namelist()
        if "mimetype" in names:
            zo.writestr(zipfile.ZipInfo("mimetype"), zi.read("mimetype"), compress_type=zipfile.ZIP_STORED)
        for n in names:
            if n != "mimetype":
                zo.writestr(n, edits[n] if n in edits else zi.read(n))
    return out


def d_replace(src, out, find, replace=""):
    if not find:
        raise EditError("tell me what to replace, e.g. replace 'Draft' with 'Final'")
    e, count = _ext(src), 0
    if e in (".txt", ".md", ".markdown", ".html", ".htm", ".csv"):
        t = open(src, encoding="utf-8", errors="replace").read()
        count = t.count(find)
        open(out, "w", encoding="utf-8").write(t.replace(find, replace))
    elif e == ".docx":
        z = zipfile.ZipFile(src)
        edits = {}
        for n in [n for n in z.namelist() if re.match(r"word/(document|header\d*|footer\d*|footnotes)\.xml$", n)]:
            x = z.read(n).decode("utf-8")

            def para(m):
                nonlocal count
                p = m.group(0)
                ts = list(re.finditer(r"(<w:t(?: [^>]*)?>)([^<]*)(</w:t>)", p))
                joined = html.unescape("".join(t.group(2) for t in ts))
                if find not in joined:
                    return p
                count += joined.count(find)
                new = _x(joined.replace(find, replace))
                res, last = [], 0
                for k, t in enumerate(ts):
                    res.append(p[last:t.start()])
                    res.append('<w:t xml:space="preserve">' + (new if k == 0 else "") + "</w:t>")
                    last = t.end()
                return "".join(res) + p[last:]
            edits[n] = re.sub(r"<w:p[ >].*?</w:p>", para, x, flags=re.S).encode("utf-8")
        _rezip(src, out, edits)
    elif e == ".odt":
        x = zipfile.ZipFile(src).read("content.xml").decode("utf-8")
        f_, r_ = _x(find), _x(replace)
        count = x.count(f_)
        _rezip(src, out, {"content.xml": re.sub(r">([^<]*)<", lambda m: ">" + m.group(1).replace(f_, r_) + "<", x).encode("utf-8")})
    elif e == ".xlsx":
        import openpyxl
        wb = openpyxl.load_workbook(src)
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for c in row:
                    if isinstance(c.value, str) and find in c.value:
                        count += c.value.count(find)
                        c.value = c.value.replace(find, replace)
        wb.save(out)
    else:
        raise EditError(f"find-and-replace works on DOCX, ODT, MD, TXT, HTML, CSV and XLSX (convert the {e} first, e.g. 'convert to docx')")
    if not count:
        raise EditError(f"'{find}' was not found in {os.path.basename(src)}")
    return out


def d_append(src, out, text):
    e = _ext(src)
    if e in (".txt", ".md", ".markdown"):
        t = open(src, encoding="utf-8", errors="replace").read()
        open(out, "w", encoding="utf-8").write(t.rstrip("\n") + "\n\n" + text + "\n")
    elif e in (".html", ".htm"):
        t = open(src, encoding="utf-8", errors="replace").read()
        p = f"<p>{_x(text)}</p>"
        open(out, "w", encoding="utf-8").write(t.replace("</body>", p + "</body>") if "</body>" in t else t + p)
    elif e == ".docx":
        x = zipfile.ZipFile(src).read("word/document.xml").decode("utf-8")
        p = f'<w:p><w:r><w:t xml:space="preserve">{_x(text)}</w:t></w:r></w:p>'
        i = x.rfind("<w:sectPr")
        x = x[:i] + p + x[i:] if i > 0 else x.replace("</w:body>", p + "</w:body>")
        _rezip(src, out, {"word/document.xml": x.encode("utf-8")})
    elif e == ".odt":
        x = zipfile.ZipFile(src).read("content.xml").decode("utf-8")
        _rezip(src, out, {"content.xml": x.replace("</office:text>", f"<text:p>{_x(text)}</text:p></office:text>").encode("utf-8")})
    else:
        raise EditError(f"adding text works on DOCX, ODT, MD, TXT and HTML, not {e}")
    return out


def _pages(spec, n):
    out = []
    for part in re.split(r"\s*,\s*|\s+and\s+", str(spec).strip()):
        if not part:
            continue
        m = re.match(r"^(\d+)\s*(?:-|to)\s*(\d+|end|last)$", part)
        if m:
            b = n if m.group(2) in ("end", "last") else int(m.group(2))
            out += list(range(int(m.group(1)), b + 1))
        elif part.isdigit():
            out.append(int(part))
        elif part in ("last", "end"):
            out.append(n)
    out = [p for p in out if 1 <= p <= n]
    if not out:
        raise EditError(f"no valid pages in '{spec}' (this PDF has {n})")
    return out


def pdf_merge(srcs, out):
    from pypdf import PdfWriter, PdfReader
    if len(srcs) < 2:
        raise EditError("merging needs two or more PDFs")
    w = PdfWriter()
    for s in srcs:
        for pg in PdfReader(s).pages:
            w.add_page(pg)
    with open(out, "wb") as f:
        w.write(f)
    return out


def pdf_split(src, out, pages=None, each=False):
    from pypdf import PdfWriter, PdfReader
    r = PdfReader(src)
    n = len(r.pages)
    base = os.path.splitext(out)[0]
    groups = [[k] for k in range(1, n + 1)] if each or not pages else [_pages(pages, n)]
    outs = []
    for g in groups:
        w = PdfWriter()
        for p in g:
            w.add_page(r.pages[p - 1])
        o = f"{base}-p{g[0]}{'-' + str(g[-1]) if len(g) > 1 else ''}.pdf" if len(groups) > 1 else out
        with open(o, "wb") as f:
            w.write(f)
        outs.append(o)
    return outs if len(outs) > 1 else outs[0]


def pdf_rotate(src, out, degrees=90, pages=None):
    from pypdf import PdfWriter, PdfReader
    r = PdfReader(src)
    sel = set(_pages(pages, len(r.pages))) if pages else set(range(1, len(r.pages) + 1))
    w = PdfWriter()
    for k, pg in enumerate(r.pages, 1):
        if k in sel:
            pg.rotate(int(degrees) // 90 * 90)
        w.add_page(pg)
    with open(out, "wb") as f:
        w.write(f)
    return out


def pdf_fill(src, out, fields):
    from pypdf import PdfWriter, PdfReader
    r = PdfReader(src)
    have = r.get_fields() or {}
    if not have:
        raise EditError("this PDF has no fillable form fields")
    lower = {k.lower(): k for k in have}
    vals = {lower.get(k.lower(), k): v for k, v in (fields or {}).items()}
    miss = [k for k in vals if k not in have]
    if miss:
        raise EditError("no field named " + ", ".join(miss) + ". Fields: " + ", ".join(list(have)[:20]))
    w = PdfWriter()
    w.append(r)
    for pg in w.pages:
        w.update_page_form_field_values(pg, vals, auto_regenerate=False)
    w.set_need_appearances_writer(True)
    with open(out, "wb") as f:
        w.write(f)
    return out


def _col(ref):
    m = re.match(r"^([A-Za-z]{1,3})(\d+)$", ref.strip())
    if not m:
        raise EditError(f"bad cell '{ref}' (use e.g. B2)")
    c = 0
    for ch in m.group(1).upper():
        c = c * 26 + ord(ch) - 64
    return c, int(m.group(2))


def _val(v):
    v = str(v).strip()
    try:
        return int(v) if re.match(r"^-?\d+$", v) else float(v) if re.match(r"^-?\d*\.\d+$", v) else v
    except ValueError:
        return v


def _rows(src):
    if _ext(src) == ".csv":
        return [r for r in csv.reader(open(src, encoding="utf-8", errors="replace", newline=""))]
    import openpyxl
    return [["" if c is None else c for c in r] for r in openpyxl.load_workbook(src).active.iter_rows(values_only=True)]


def _write_rows(src, out, rows):
    if _ext(out) == ".csv":
        with open(out, "w", encoding="utf-8", newline="") as f:
            csv.writer(f).writerows(rows)
        return out
    import openpyxl
    wb = openpyxl.load_workbook(src)
    ws = wb.active
    ws.delete_rows(1, ws.max_row)
    for r in rows:
        ws.append(list(r))
    wb.save(out)
    return out


def sheet_set(src, out, cell, value):
    c, r = _col(cell)
    if _ext(src) == ".xlsx":
        import openpyxl
        wb = openpyxl.load_workbook(src)
        wb.active.cell(row=r, column=c, value=_val(value) if not str(value).startswith("=") else str(value))
        wb.save(out)
        return out
    rows = _rows(src)
    while len(rows) < r:
        rows.append([])
    while len(rows[r - 1]) < c:
        rows[r - 1].append("")
    rows[r - 1][c - 1] = value
    return _write_rows(src, out, rows)


def sheet_add_row(src, out, values):
    vals = values if isinstance(values, list) else [v.strip() for v in str(values).split(",")]
    if _ext(src) == ".xlsx":
        import openpyxl
        wb = openpyxl.load_workbook(src)
        wb.active.append([_val(v) for v in vals])
        wb.save(out)
        return out
    return _write_rows(src, out, _rows(src) + [vals])


def sheet_sort(src, out, column, descending=False, header=True):
    rows = _rows(src)
    head, body = (rows[:1], rows[1:]) if header else ([], rows)
    if str(column).isdigit():
        k = int(column) - 1
    elif head and str(column).lower() in [str(h).lower() for h in head[0]]:
        k = [str(h).lower() for h in head[0]].index(str(column).lower())
    elif re.match(r"^[A-Za-z]{1,2}$", str(column)):
        k = _col(str(column) + "1")[0] - 1
    else:
        raise EditError(f"no column '{column}'")

    def key(r):
        v = _val(r[k]) if k < len(r) else ""
        return (0, v) if isinstance(v, (int, float)) else (1, str(v).lower())
    return _write_rows(src, out, head + sorted(body, key=key, reverse=bool(descending)))


def _soffice_convert(src, fmt, work):
    so = soffice()
    if not so:
        return None
    prof = "file:///" + os.path.join(tempfile.gettempdir(), "aio-lo-profile").replace("\\", "/").lstrip("/")
    filt = {"csv": "csv:Text - txt - csv (StarCalc):44,34,76,1", "txt": "txt:Text (encoded):UTF8"}.get(fmt, fmt)
    extra = ["--infilter=writer_pdf_import"] if _ext(src) == ".pdf" else []
    _run([so, "-env:UserInstallation=" + prof, "--headless", "--norestore"] + extra + ["--convert-to", filt, "--outdir", work, src], 600)
    p = os.path.join(work, os.path.splitext(os.path.basename(src))[0] + "." + fmt)
    return p if os.path.isfile(p) else None


def d_convert(src, out):
    """Any supported document -> another format. pandoc for markup, LibreOffice headless for office formats, built-ins as fallback."""
    s, t = _ext(src), _ext(out)
    fmt = t.lstrip(".")
    if s == t:
        shutil.copyfile(src, out)
        return out
    work = tempfile.mkdtemp(prefix="aio-conv-")
    markup = (".md", ".markdown", ".txt", ".html", ".htm", ".docx", ".odt", ".rtf")
    pd = pandoc()
    if pd and s in markup and t in (".md", ".html", ".docx", ".odt", ".txt", ".rtf"):
        _run([pd, src, "-o", out, "-s"] + (["-t", "plain"] if t == ".txt" else ["-t", "gfm"] if t == ".md" else []), 600)
        return out
    if s in (".md", ".markdown", ".txt") and t in (".pdf", ".xlsx", ".pptx", ".ods", ".odp"):
        tmp = os.path.join(work, os.path.splitext(os.path.basename(src))[0] + ".docx")
        if pd:
            _run([pd, src, "-o", tmp], 600)
        else:
            write_docx(open(src, encoding="utf-8", errors="replace").read(), tmp)
        src, s = tmp, ".docx"
    office = (".docx", ".doc", ".odt", ".rtf", ".html", ".htm", ".txt", ".xlsx", ".xls", ".ods", ".csv", ".pptx", ".ppt", ".odp", ".pdf")
    if s in office and t in (".pdf", ".docx", ".odt", ".rtf", ".html", ".txt", ".xlsx", ".ods", ".csv", ".pptx", ".odp"):
        try:
            p = _soffice_convert(src, fmt, work)
        except EditError:
            p = None
        if p:
            shutil.move(p, out)
            return out
    # built-in fallbacks (no LibreOffice / pandoc on this PC)
    text_src = s in (".md", ".markdown", ".txt", ".docx", ".odt", ".pdf", ".html", ".htm")
    if text_src and t in (".docx", ".pdf", ".md", ".txt", ".html"):
        txt = doc_text(src)
        if t == ".docx":
            return write_docx(txt, out)
        if t == ".pdf":
            return write_pdf(txt, out)
        if t == ".html":
            open(out, "w", encoding="utf-8").write(_md_to_html(txt))
            return out
        open(out, "w", encoding="utf-8").write(txt)
        return out
    if s == ".csv" and t == ".xlsx" and _has("openpyxl"):
        import openpyxl
        wb = openpyxl.Workbook()
        for r in _rows(src):
            wb.active.append([_val(v) for v in r])
        wb.save(out)
        return out
    if s == ".xlsx" and t in (".csv", ".md") and _has("openpyxl"):
        rows = _rows(src)
        if t == ".csv":
            return _write_rows(src, out, rows)
        md = ["| " + " | ".join(str(c) for c in rows[0]) + " |", "|" + "---|" * len(rows[0])] + ["| " + " | ".join(str(c) for c in r) + " |" for r in rows[1:]]
        open(out, "w", encoding="utf-8").write("\n".join(md) + "\n")
        return out
    if s == ".csv" and t == ".md":
        rows = _rows(src)
        md = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * len(rows[0])] + ["| " + " | ".join(r) + " |" for r in rows[1:]]
        open(out, "w", encoding="utf-8").write("\n".join(md) + "\n")
        return out
    raise EditError(f"converting {s} to {t} needs LibreOffice" + (" or pandoc" if t in (".md", ".html", ".docx") else "") +
                    " (aio-hub addons install editor shows how to get them)")


def make_doc(out, text, title=None):
    """New document from text (e.g. a research summary handed over by another agent)."""
    t = _ext(out)
    if not (text or "").strip():
        raise EditError("there is no text to put in the document yet")
    if t == ".docx":
        return write_docx(text, out, title)
    if t == ".pdf":
        so = soffice()
        if so:
            work = tempfile.mkdtemp(prefix="aio-mk-")
            tmp = write_docx(text, os.path.join(work, os.path.splitext(os.path.basename(out))[0] + ".docx"), title)
            try:
                p = _soffice_convert(tmp, "pdf", work)
                if p:
                    shutil.move(p, out)
                    return out
            except EditError:
                pass
        return write_pdf(text, out, title)
    if t in (".md", ".txt"):
        open(out, "w", encoding="utf-8").write((f"# {title}\n\n" if title and t == ".md" else (title + "\n\n" if title else "")) + text + "\n")
        return out
    if t == ".html":
        open(out, "w", encoding="utf-8").write(_md_to_html(text, title))
        return out
    md = os.path.join(tempfile.mkdtemp(prefix="aio-mk-"), "document.md")
    open(md, "w", encoding="utf-8").write(text)
    return d_convert(md, out)


# ================================================================================ operation registry
# name: (kinds it applies to, function, multi-input?, output extension rule, help)
OPS = {
    "trim":           (("video", "audio"), v_trim, False, None, "keep start..end (or the first N seconds)"),
    "cut":            (("video", "audio"), v_cut, False, None, "remove the part between start and end"),
    "split":          (("video", "audio"), v_split, False, None, "split at times / every N seconds"),
    "concat":         (("video",), v_concat, True, None, "merge clips into one"),
    "transition":     (("video",), v_transition, True, None, "merge clips with fade/dissolve/wipe/slide transitions"),
    "crop":           (("video", "image"), None, False, None, "crop to an aspect (square, 9:16, 16:9) or WxH"),
    "resize":         (("video", "image"), None, False, None, "resize to 720p / WxH / percent"),
    "rotate":         (("video", "image"), None, False, None, "rotate 90/180/270 or flip"),
    "speed":          (("video", "audio"), v_speed, False, None, "speed up / slow down"),
    "add_music":      (("video", "audio"), v_add_music, False, None, "add or replace background music"),
    "volume":         (("video", "audio"), v_volume, False, None, "louder / quieter / mute"),
    "text":           (("video", "image"), None, False, None, "add a title, caption or text"),
    "fade":           (("video", "audio"), v_fade, False, None, "fade in / out"),
    "subtitles":      (("video",), v_subtitles, False, None, "attach or burn a .srt"),
    "auto_subtitles": (("video", "audio"), None, False, None, "make subtitles with Whisper (voice add-on)"),
    "extract_audio":  (("video",), v_extract_audio, False, ".mp3", "audio track only"),
    "frames":         (("video",), v_frames, False, ".png", "still frames / thumbnail"),
    "compress":       (("video",), v_compress, False, ".mp4", "smaller file for phone / WhatsApp"),
    "convert":        (("video", "audio", "image", "doc"), None, False, None, "convert format"),
    "adjust":         (("image",), p_adjust, False, None, "brightness / contrast / saturation / sharpness"),
    "filter":         (("image",), p_filter, False, None, "grayscale, sepia, vintage, invert, blur, sharpen, sketch"),
    "watermark":      (("image",), p_watermark, False, None, "text (default JUJUMAN) or logo watermark"),
    "collage":        (("image",), p_collage, True, ".jpg", "grid collage of photos"),
    "remove_bg":      (("image",), p_remove_bg, False, ".png", "remove the background (rembg)"),
    "replace_bg":     (("image",), p_replace_bg, False, ".png", "new background colour or photo"),
    "touch_up":       (("image",), None, False, None, "auto enhance; with a prompt, AI touch-up (SD-Turbo)"),
    "replace":        (("doc",), d_replace, False, None, "find and replace text"),
    "append":         (("doc",), d_append, False, None, "add a paragraph"),
    "pdf_merge":      (("doc",), pdf_merge, True, ".pdf", "merge PDFs"),
    "pdf_split":      (("doc",), pdf_split, False, ".pdf", "split / extract pages"),
    "pdf_rotate":     (("doc",), pdf_rotate, False, ".pdf", "rotate PDF pages"),
    "pdf_fill":       (("doc",), pdf_fill, False, ".pdf", "fill form fields"),
    "sheet_set":      (("doc",), sheet_set, False, None, "set a spreadsheet cell"),
    "sheet_add_row":  (("doc",), sheet_add_row, False, None, "add a spreadsheet row"),
    "sheet_sort":     (("doc",), sheet_sort, False, None, "sort a spreadsheet by a column"),
    "make_doc":       (("none", "doc"), None, False, None, "new DOCX/PDF/MD/HTML from text (e.g. another agent's result)"),
}
FORMATS = ("mp4", "mov", "mkv", "webm", "gif", "avi", "mp3", "wav", "m4a", "ogg", "flac", "png", "jpg", "jpeg", "webp", "bmp", "tiff", "pdf",
           "docx", "odt", "md", "markdown", "html", "txt", "xlsx", "csv", "pptx", "ods", "odp", "rtf")
FORMAT_WORDS = {"word": "docx", "word document": "docx", "markdown": "md", "excel": "xlsx", "spreadsheet": "xlsx", "powerpoint": "pptx",
                "web page": "html", "text": "txt", "jpeg": "jpg", "audio": "mp3", "mp 3": "mp3", "mp 4": "mp4"}


def _dispatch(op, kind, src, out, p, cfg):
    if op == "crop":
        return (v_crop if kind == "video" else p_crop)(src, out, **p)
    if op == "resize":
        return (v_resize if kind == "video" else p_resize)(src, out, **p)
    if op == "rotate":
        if kind == "doc":
            return pdf_rotate(src, out, **p)
        return (v_rotate if kind == "video" else p_rotate)(src, out, **p)
    if op == "text":
        return (v_text if kind == "video" else p_text)(src, out, **p)
    if op == "convert":
        return (v_convert if kind in ("video", "audio") else p_convert if kind == "image" else d_convert)(src, out)
    if op == "auto_subtitles":
        return v_auto_subtitles(src, out, cfg=cfg, **p)
    if op == "touch_up":
        return p_touch_up(src, out, cfg=cfg, **p)
    return OPS[op][1](src, out, **p)


# ================================================================================ natural-language planner
NUM = r"(\d+(?:\.\d+)?(?::\d+(?:\.\d+)?){0,2})\s*(hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)?\b"
Q = r"[\"“”'‘’]([^\"“”'‘’]{1,300})[\"“”'‘’]"


def _t(n, u):
    return parse_time(n + (u or ""))


def _fmt_in(text):
    t = text.lower()
    for w, f in sorted(FORMAT_WORDS.items(), key=lambda kv: -len(kv[0])):
        if re.search(r"\b(to|as|into|in|an?)\s+(a |an )?" + w + r"\b", t):
            return f
    m = re.search(r"\b(?:to|as|into|in|an?|export|save)\s+(?:a |an )?\.?(" + "|".join(FORMATS) + r")\b(?:\s+file)?", t)
    return ("jpg" if m.group(1) == "jpeg" else "md" if m.group(1) == "markdown" else m.group(1)) if m else None


def plan(text, kind="video", n_inputs=1, extras=None):
    """Rule-based plan: [{"op": name, ...params}] in the order the user said them. Empty when nothing matched."""
    t = " " + (text or "").strip() + " "
    low = t.lower()
    ops = []
    extras = extras or {}

    def add(pos, op, **p):
        ops.append((pos, dict(op=op, **{k: v for k, v in p.items() if v is not None})))

    av = kind in ("video", "audio")
    # ---- multi-input
    if n_inputs > 1:
        m = re.search(r"\b(merge|join|combine|concatenat\w*|stitch|put together)\b", low)
        tr = re.search(r"\b(cross ?fade|fade|dissolve|wipe|slide|zoom|circle)\b[^.]{0,20}\btransitions?\b|\btransitions?\b", low)
        if kind == "video" and (m or tr):
            style = re.search(r"\b(crossfade|cross fade|fade|dissolve|wipe|slide|zoom|circle)\b", low)
            if tr:
                add((tr or m).start(), "transition", style=(style.group(1).replace(" ", "") if style else "fade"))
            else:
                add(m.start(), "concat")
        elif kind == "doc" and m:
            add(m.start(), "pdf_merge")
        if kind == "image" and (re.search(r"\b(collage|grid|mosaic)\b", low) or m):
            add((m or re.search(r"collage|grid|mosaic", low)).start(), "collage")
    # ---- time edits (video / audio)
    if av:
        for m in re.finditer(r"\b(?:trim|cut|remove|drop|skip|delete|chop)\s+(?:off\s+|out\s+)?the\s+first\s+" + NUM, low):
            add(m.start(), "trim", start=_t(m.group(1), m.group(2)))
        for m in re.finditer(r"\b(?:trim|cut|remove|drop|delete|chop)\s+(?:off\s+|out\s+)?the\s+last\s+" + NUM, low):
            add(m.start(), "trim", end="-" + str(_t(m.group(1), m.group(2))))
        for m in re.finditer(r"\b(?:keep|trim it to|trim to|cut it to|cut to|shorten(?: it)? to)\s+(?:only\s+)?(?:the\s+)?(?:first\s+)?" + NUM, low):
            if not re.search(r"\d+p\b", low[m.start():m.end() + 2]):
                add(m.start(), "trim", start=0, duration=_t(m.group(1), m.group(2)))
        for m in re.finditer(r"\b(?:trim|keep|clip|use)\s+(?:it\s+|only\s+)?(?:from|between)\s+" + NUM + r"\s*(?:to|and|-|until)\s*" + NUM, low):
            add(m.start(), "trim", start=_t(m.group(1), m.group(2)), end=_t(m.group(3), m.group(4)))
        for m in re.finditer(r"\b(?:cut|remove|delete|drop)\s+(?:out\s+)?(?:the\s+(?:part|bit|section)\s+)?(?:from|between)\s+" + NUM + r"\s*(?:to|and|-|until)\s*" + NUM, low):
            add(m.start(), "cut", start=_t(m.group(1), m.group(2)), end=_t(m.group(3), m.group(4)))
        m = re.search(r"\bsplit\b[^.]{0,20}\bevery\s+" + NUM, low)
        if m:
            add(m.start(), "split", every=_t(m.group(1), m.group(2)))
        else:
            m = re.search(r"\bsplit\b[^.]{0,20}\bat\s+((?:" + NUM + r"(?:\s*(?:,|and)\s*)?)+)", low)
            if m:
                add(m.start(), "split", at=[_t(a, b) for a, b in re.findall(NUM, m.group(1))])
        m = re.search(r"\b(speed(?: it)? up|faster|fast[- ]forward)\b(?:\D{0,12}(\d+(?:\.\d+)?)\s*x)?|\b(\d+(?:\.\d+)?)\s*x\s+(?:speed|faster)", low)
        if m:
            add(m.start(), "speed", factor=float(m.group(2) or m.group(3) or 2))
        m = re.search(r"\b(slow(?: it)?(?: down)?|slow[- ]?mo(?:tion)?|slower)\b(?:\D{0,12}(\d*\.?\d+)\s*x)?|\b(0?\.\d+)\s*x\b", low)
        if m:
            add(m.start(), "speed", factor=float(m.group(2) or m.group(3) or 0.5))
        m = re.search(r"\b(replace|swap)\b[^.]{0,20}\b(audio|sound|music|soundtrack)\b[^.]{0,10}\bwith\b|\b(add|put|play|include|use)\b[^.]{0,25}\b(music|song|soundtrack|beat|background audio|backing track)\b", low)
        if m:
            vol = re.search(r"\b(?:music|song)\b[^.]{0,20}?\b(?:at|to)\s+(\d{1,3})\s*%", low)
            add(m.start(), "add_music", music=extras.get("music"), replace=bool(m.group(1)) or None, volume=(int(vol.group(1)) / 100 if vol else None))
        m = re.search(r"\b(mute|remove the (audio|sound)|no sound|silent)\b", low)
        if m:
            add(m.start(), "volume", mute=True)
        m = re.search(r"\b(louder|volume up|increase (the )?volume|boost (the )?(audio|volume|sound)|quieter|softer|volume down|lower (the )?volume|reduce (the )?volume|(set )?volume to)\b(?:\D{0,10}(?P<pct>\d{1,3})\s*%)?", low)
        if m:
            pct = m.group("pct")
            up = re.match(r"louder|volume up|increase|boost", m.group(1))
            f = (int(pct) / 100 if "to" in m.group(1) else 1 + int(pct) / 100 if up else 1 - int(pct) / 100) if pct else (1.6 if up else 0.6)
            add(m.start(), "volume", factor=round(max(0.0, f), 3))
        fi, fo = re.search(r"\bfade[- ]?in\b|\bfade (it )?in and out\b", low), re.search(r"\bfade[- ]?out\b|\bin and out\b", low)
        if (fi or fo) and not any(o[1]["op"] == "transition" for o in ops):
            dd = re.search(r"\bfade\w*[^.]{0,20}?(\d+(?:\.\d+)?)\s*(?:s|sec|seconds?)\b", low)
            d = float(dd.group(1)) if dd else 1.0
            add((fi or fo).start(), "fade", fade_in=d if fi else 0, fade_out=d if fo else 0)
        m = re.search(r"\b(auto[- ]?(?:subtitle|caption)s?|(?:add|generate|make|create|burn)\b[^.]{0,20}\b(?:subtitles?|captions?|subs)\b|transcri\w+[^.]{0,30}\b(?:subtitles?|captions?))", low)
        if m and kind == "video":
            burn = bool(re.search(r"\bburn|\bhard[- ]?(?:code|sub)|\bon (the )?(screen|video)\b", low))
            add(m.start(), "subtitles" if extras.get("subs") else "auto_subtitles", **({"subs": extras["subs"]} if extras.get("subs") else {}), burn=burn)
        m = re.search(r"\b(extract|get|rip|pull|save)\b[^.]{0,15}\b(audio|sound|soundtrack|voice)\b|\baudio only\b", low)
        if m and kind == "video":
            add(m.start(), "extract_audio")
        m = re.search(r"\b(?:thumbnail|screenshot|still|frame|snapshot)\b[^.]{0,20}?\bat\s+" + NUM, low)
        if m and kind == "video":
            add(m.start(), "frames", at=_t(m.group(1), m.group(2)))
        else:
            m = re.search(r"\b(?:extract|export|grab|save)\b[^.]{0,10}\bframes?\b(?:[^.]{0,15}\bevery\s+" + NUM + ")?", low)
            if m and kind == "video":
                add(m.start(), "frames", every=_t(m.group(1), m.group(2)) if m.group(1) else None)
        m = re.search(r"\b(compress|smaller|shrink|reduce (the )?(file )?size|for whatsapp|whatsapp|for (my |a )?phone)\b", low)
        if m and kind == "video":
            mb = re.search(r"\b(?:under|below|max|to)\s+(\d+(?:\.\d+)?)\s*mb\b", low)
            add(m.start(), "compress", target="whatsapp" if "whatsapp" in low else "phone", size_mb=float(mb.group(1)) if mb else None)
    # ---- geometry (video / image)
    if kind in ("video", "image"):
        m = re.search(r"\bcrop\b[^.]{0,20}?\b(square|vertical|portrait|landscape|widescreen|\d{1,2}:\d{1,2})\b", low)
        if m:
            add(m.start(), "crop", aspect=m.group(1))
        else:
            m = re.search(r"\bcrop\b[^.]{0,15}?\b(\d{2,5})\s*[x×]\s*(\d{2,5})\b", low)
            if m:
                add(m.start(), "crop", w=int(m.group(1)), h=int(m.group(2)))
        m = re.search(r"\b(?:resize|scale|downscale|upscale|make it)\b[^.]{0,15}?\b(?:to\s+)?(?:(\d{3,4})p|(\d{2,5})\s*[x×]\s*(\d{2,5})|(\d{1,3})\s*%|(\d{2,5})\s*(?:px|pixels)?\s*wide)\b", low)
        if m:
            add(m.start(), "resize", preset=(m.group(1) + "p") if m.group(1) else None, w=int(m.group(2) or m.group(5) or 0) or None,
                h=int(m.group(3)) if m.group(3) else None, percent=int(m.group(4)) if m.group(4) else None)
        elif kind == "video":
            m = re.search(r"\b(?:to|in|at)\s+(480|720|1080|1440|2160)p\b", low)
            if m and not re.search(r"\bcompress|whatsapp|phone\b", low):
                add(m.start(), "resize", preset=m.group(1) + "p")
        m = re.search(r"\brotate\b[^.]{0,12}?(?:(-?\d{2,3})\s*(?:°|deg|degrees)?|\b(left|right|upside down|counter[- ]?clockwise|anti[- ]?clockwise|clockwise)\b)", low)
        if m:
            d = m.group(1) or {"left": 270, "counter-clockwise": 270, "counterclockwise": 270, "counter clockwise": 270, "anti-clockwise": 270,
                               "anticlockwise": 270, "anti clockwise": 270, "upside down": 180}.get(m.group(2) or "", 90)
            add(m.start(), "rotate", degrees=int(d))
        m = re.search(r"\b(flip|mirror)\b[^.]{0,15}?\b(horizontal\w*|vertical\w*|upside)?", low)
        if m:
            add(m.start(), "rotate", flip="vertical" if (m.group(2) or "").startswith(("vert", "upside")) else "horizontal")
        m = re.search(r"\b(?:add|put|write|place|overlay|and|with|plus)\s+(?:a\s+|the\s+|some\s+)?(title|caption|text|heading|headline|subtitle text|words?)\b[^\"“'‘]{0,40}?" + Q, t, re.I)
        if m:
            title = m.group(1).lower() in ("title", "heading", "headline")
            pos = re.search(r"\b(top[- ]left|top[- ]right|bottom[- ]left|bottom[- ]right|top|bottom|center|centre|middle)\b", low[m.end():m.end() + 40]) or \
                re.search(r"\b(?:at|on|in) the (top|bottom|center|centre|middle)\b", low)
            p = (pos.group(1).replace(" ", "-").replace("centre", "center").replace("middle", "center") if pos else ("center" if title else "bottom"))
            dur = re.search(r"\b(?:for|first)\s+" + NUM, low[m.end():m.end() + 60])
            add(m.start(), "text", text=m.group(2), position=p,
                **({"start": 0, "end": _t(dur.group(1), dur.group(2)) if dur else 4} if title and kind == "video" else {}))
    # ---- photos
    if kind == "image":
        for rx, key, up in ((r"\b(brighter|brighten|lighten|increase (the )?brightness|more bright)\b", "brightness", True),
                            (r"\b(darker|darken|decrease (the )?brightness|less bright|dim)\b", "brightness", False),
                            (r"\b(more contrast|increase (the )?contrast|boost (the )?contrast|punchier)\b", "contrast", True),
                            (r"\b(less contrast|reduce (the )?contrast|decrease (the )?contrast|softer look)\b", "contrast", False),
                            (r"\b(more (vivid|saturated|colou?rful)|increase (the )?saturation|boost (the )?colou?rs?|vibrant)\b", "saturation", True),
                            (r"\b(less saturated|desaturate|reduce (the )?saturation|muted colou?rs)\b", "saturation", False)):
            m = re.search(rx + r"(?:\D{0,12}(\d{1,3})\s*%)?", low)
            if m:
                pct = int(m.groups()[-1]) / 100 if m.groups()[-1] else 0.25
                add(m.start(), "adjust", **{key: round(1 + pct if up else max(0.05, 1 - pct), 3)})
        for rx, name in ((r"\b(black and white|black & white|b&w|grayscale|greyscale|monochrome)\b", "grayscale"), (r"\bsepia\b", "sepia"),
                         (r"\b(vintage|retro|old[- ]photo)\b", "vintage"), (r"\b(invert|negative)\b", "invert"), (r"\bblur\b", "blur"),
                         (r"\bsharpen\b", "sharpen"), (r"\bemboss\b", "emboss"), (r"\b(sketch|pencil)\b", "sketch"), (r"\bposteri[sz]e\b", "posterize")):
            m = re.search(rx, low)
            if m and not (name == "blur" and "background" in low[m.start():m.start() + 30]):
                add(m.start(), "filter", name=name)
        m = re.search(r"\b(remove|delete|erase|cut out|take out)\b[^.]{0,12}\b(background|bg|backdrop)\b|\btransparent background\b", low)
        r2 = re.search(r"\b(replace|change|swap|make|set)\b[^.]{0,15}\b(background|bg|backdrop)\b[^.]{0,15}?(?:to|with|into)?\s*(?:a\s+)?(#[0-9a-f]{3,6}|[a-z]+)?", low)
        if r2 and (r2.group(3) or extras.get("background")) and not m:
            col = r2.group(3) if r2.group(3) and r2.group(3) not in ("the", "a", "my", "this", "photo", "image", "picture") else None
            add(r2.start(), "replace_bg", color=col or "white", background=extras.get("background"))
        elif m:
            add(m.start(), "remove_bg")
        m = re.search(r"\bwatermark\b(?:[^\"“'‘]{0,30}?" + Q + ")?", t, re.I)
        if m:
            add(m.start(), "watermark", text=(m.group(1) if m.group(1) else "JUJUMAN"), logo=extras.get("logo"))
        m = re.search(r"\b(touch[- ]?up|retouch|enhance|improve|fix (the )?(colou?rs?|lighting)|clean up|auto[- ]?fix)\b(?:[^:]{0,20}:\s*(.+))?", low)
        if m:
            ai = re.search(r"\bai\b|\bsd\b|\bstable diffusion\b", low)
            add(m.start(), "touch_up", prompt=(m.group(4).strip() if m.group(4) else None) if ai or m.group(4) else None)
    # ---- documents
    if kind in ("doc", "none"):
        for m in re.finditer(r"\b(?:replace|change|swap)\s+(?:all\s+)?(?:the\s+word\s+)?" + Q + r"\s+(?:with|to|by|for)\s+" + Q, t, re.I):
            add(m.start(), "replace", find=m.group(1), replace=m.group(2))
        if not any(o[1]["op"] == "replace" for o in ops):
            m = re.search(r"\b(?:replace|change)\s+(?:all\s+|every\s+)?(?:the\s+word\s+)?([\w@.&-]+(?: [\w@.&-]+){0,3}?)\s+(?:with|to)\s+([\w@.&-]+(?: [\w@.&-]+){0,3}?)(?=\s+(?:and|then|in|everywhere)\b|[.,;]|\s*$)", t, re.I)
            if m and m.group(2).lower() not in FORMATS:
                add(m.start(), "replace", find=m.group(1), replace=m.group(2))
        m = re.search(r"\b(?:add|append|insert|write)\s+(?:a\s+|this\s+|the\s+)?(?:new\s+)?(?:paragraph|line|sentence|note|text|section)\b[^\"“'‘]{0,30}?" + Q, t, re.I)
        if m:
            add(m.start(), "append", text=m.group(1))
        m = re.search(r"\b(?:extract|keep|take|get|save|pull out)\s+(?:only\s+)?pages?\s+([\d][\d\s,\-andtolast]*)", low)
        if m:
            add(m.start(), "pdf_split", pages=m.group(1).strip(" ,"))
        else:
            m = re.search(r"\bsplit\b[^.]{0,30}\b(pages?|pdf)\b", low)
            if m:
                add(m.start(), "pdf_split", each=True)
        m = re.search(r"\brotate\b[^.]{0,20}?(?:(-?\d{2,3})\s*(?:°|deg|degrees)?|\b(left|right|upside down)\b)(?:[^.]{0,15}\bpages?\s+([\d][\d\s,\-and]*))?", low)
        if m:
            d = m.group(1) or {"left": 270, "upside down": 180}.get(m.group(2) or "", 90)
            add(m.start(), "pdf_rotate", degrees=int(d), pages=(m.group(3) or "").strip(" ,") or None)
        m = re.search(r"\bfill\b[^:]{0,30}?(?:with|:)\s*(.+)$", t.strip(), re.I) or re.search(r"\bset (?:the )?field\s+(.+)$", t.strip(), re.I)
        if m:
            fields = dict((k.strip(" '\""), v.strip(" '\".")) for k, v in re.findall(r"([\w ]{1,40}?)\s*(?:=|:| to | as )\s*([^,;]+)", m.group(1)))
            if fields:
                add(m.start(), "pdf_fill", fields=fields)
        for m in re.finditer(r"\bset\s+(?:cell\s+)?([A-Za-z]{1,3}\d{1,6})\s+(?:to|=|as)\s+" + r"(?:" + Q + r"|([^\s,;]+))", t, re.I):
            add(m.start(), "sheet_set", cell=m.group(1).upper(), value=m.group(2) if m.group(2) is not None else m.group(3))
        m = re.search(r"\badd (?:a |another |new )?row\b\s*(?:with|:)?\s*(.+?)(?=\s+(?:and\s+)?(?:then|sort|set|add|convert|save)\b|$)", t.strip(), re.I)
        if m:
            add(m.start(), "sheet_add_row", values=[v.strip(" '\"") for v in m.group(1).split(",")])
        m = re.search(r"\bsort\b[^.]{0,15}?\bby\s+(?:column\s+)?[\"']?([\w ]{1,30}?)[\"']?(\s+(?:descending|desc|high(?:est)? to low(?:est)?|z to a|largest first))?(?=\s+(?:and|then)\b|[.,;]|\s*$)", t.strip(), re.I)
        if m:
            add(m.start(), "sheet_sort", column=m.group(1).strip(), descending=bool(m.group(2)) or None)
    # ---- convert (any kind)
    fmt = _fmt_in(low)
    conv = re.search(r"\b(convert|turn|export|save|change|make)\b[^.]{0,40}?\b(to|as|into|an?)\s+(a |an )?\.?[a-z0-9 ]+", low)
    if fmt and conv and not (kind == "video" and fmt == "mp3" and any(o[1]["op"] == "extract_audio" for o in ops)):
        if kind == "none" or (kind == "doc" and re.search(r"\b(make|create|write|produce|draft|turn (this|that|it|the (summary|result|report|answer|findings))|save (this|that|it|the (summary|result|report|findings)))\b", low) and n_inputs == 0):
            add(conv.start(), "make_doc", fmt=fmt)
        else:
            add(conv.start(), "convert", fmt=fmt)
    elif kind == "none" and re.search(r"\b(word document|docx|pdf|report|document)\b", low):
        add(0, "make_doc", fmt=fmt or ("pdf" if "pdf" in low else "docx"))
    ops.sort(key=lambda x: x[0])
    seen, out = set(), []
    for _, o in ops:                                       # same op with the same params once
        k = json.dumps(o, sort_keys=True)
        if k not in seen:
            seen.add(k)
            out.append(o)
    return out


LLM_PROMPT = ("You plan edits for a media/document editor. Reply with ONLY a JSON list of operations, in order, like "
              '[{"op":"trim","start":10},{"op":"add_music","volume":0.3}]. The file is a %s. Allowed ops and params:\n%s\n'
              "Times are seconds. Use only ops valid for a %s. If nothing fits reply [].\n\nInstruction: %s")
PARAMS = {"trim": "start,end,duration", "cut": "start,end", "split": "at[],every", "concat": "", "transition": "style,duration", "crop": "aspect|w,h,x,y",
          "resize": "preset('720p')|w,h|percent", "rotate": "degrees|flip", "speed": "factor", "add_music": "volume,replace", "volume": "factor|mute",
          "text": "text,position,start,end", "fade": "fade_in,fade_out", "auto_subtitles": "burn", "extract_audio": "", "frames": "at|every",
          "compress": "target,size_mb", "convert": "fmt", "adjust": "brightness,contrast,saturation,sharpness (1.0 = unchanged)", "filter": "name",
          "watermark": "text", "collage": "cols", "remove_bg": "", "replace_bg": "color", "touch_up": "prompt", "replace": "find,replace",
          "append": "text", "pdf_merge": "", "pdf_split": "pages|each", "pdf_rotate": "degrees,pages", "pdf_fill": "fields{}", "sheet_set": "cell,value",
          "sheet_add_row": "values[]", "sheet_sort": "column,descending", "make_doc": "fmt,title"}


def llm_plan(cfg, text, kind):
    from . import llm
    allowed = [k for k, v in OPS.items() if kind in v[0]]
    spec = "\n".join(f"- {k}({PARAMS.get(k, '')}): {OPS[k][4]}" for k in allowed)
    try:
        r = llm.complete(cfg, "brain", [{"role": "user", "content": LLM_PROMPT % (kind, spec, kind, text[:800])}], max_tokens=300, mode="light")
        m = re.search(r"\[.*\]", r.get("text", ""), re.S)
        raw = json.loads(m.group(0)) if m else []
    except Exception:
        return []
    out = []
    for o in raw if isinstance(raw, list) else []:
        if isinstance(o, dict) and o.get("op") in allowed:
            allowed_p = set(re.findall(r"[a-z_]+", PARAMS.get(o["op"], "")))
            out.append({"op": o["op"], **{k: v for k, v in o.items() if k in allowed_p}})
    return out[:8]


# ================================================================================ files + pipeline
def save_upload(name, data):
    name = re.sub(r"[^A-Za-z0-9._ -]+", "_", os.path.basename(name or "file"))[:120].strip() or "file"
    if not kind_of(name):
        raise EditError("unsupported file type: " + (_ext(name) or name))
    if len(data) > MAX_UPLOAD:
        raise EditError("file too large (max 1 GB)")
    p = os.path.join(inputs_dir(), name)
    stem, ext = os.path.splitext(p)
    k = 1
    while os.path.exists(p):
        k += 1
        p = f"{stem}-{k}{ext}"
    with open(p, "wb") as f:
        f.write(data)
    return {"name": os.path.basename(p), "path": p, "kind": kind_of(p), "bytes": len(data)}


OUTPUT_DIRS = ("edits", "videos", "images", "audio")


def find_file(name):
    """A bare file name -> path in the Editor inputs or any outputs folder (never outside AIO_ROOT/data)."""
    if not name:
        return None
    if os.path.isabs(name) and os.path.isfile(name):
        return name
    b = os.path.basename(name)
    for d in [inputs_dir()] + [os.path.join(config.root(), "data", "outputs", k) for k in OUTPUT_DIRS] + [config.data_dir("docs", "files")]:
        p = os.path.join(d, b)
        if os.path.isfile(p):
            return p
    return None


def listing(limit=40):
    def rows(d, src):
        out = []
        for p in glob.glob(os.path.join(d, "*")):
            if os.path.isfile(p) and kind_of(p) and not p.endswith(".part"):
                out.append({"name": os.path.basename(p), "kind": kind_of(p), "bytes": os.path.getsize(p), "mtime": int(os.path.getmtime(p)), "from": src})
        return sorted(out, key=lambda r: -r["mtime"])[:limit]
    return {"inputs": rows(inputs_dir(), "upload"), "outputs": rows(out_dir(), "edits"),
            "media": sorted(rows(os.path.join(config.root(), "data", "outputs", "videos"), "videos") +
                            rows(os.path.join(config.root(), "data", "outputs", "images"), "images"), key=lambda r: -r["mtime"])[:limit]}


FILE_RX = re.compile(r"(?:[A-Za-z]:\\|/)?[\w\-. \\/]*?[\w\-]+\.(?:" + "|".join(e.lstrip(".") for e in VIDEO_EXT + AUDIO_EXT + IMAGE_EXT + DOC_EXT + SUB_EXT) + r")\b", re.I)


def resolve(text, given=None, inputs=None):
    """Files to edit: explicit ones (Editor tab), files handed over by another agent, names/paths in the text, else the latest
    upload/output of the kind the instruction talks about."""
    files = [p for p in (given or []) if p and os.path.isfile(p)]
    for f in inputs or []:
        p = find_file(f) if not os.path.isfile(str(f)) else f
        if p and p not in files:
            files.append(p)
    for m in FILE_RX.finditer(text or ""):
        toks = m.group(0).strip().split(" ")
        for i in range(len(toks)):                         # "in my report 2.docx" -> try the longest existing tail
            p = find_file(" ".join(toks[i:]))
            if p:
                if p not in files:
                    files.append(p)
                break
    if files:
        return files
    low = (text or "").lower()
    want = ("video" if re.search(r"\b(video|clip|movie|film|footage|drama)\b", low) else "image" if re.search(r"\b(photo|picture|image|pic|selfie)\b", low)
            else "audio" if re.search(r"\b(audio|song|music track|recording|voice note)\b", low) else
            "doc" if re.search(r"\b(pdf|docx|document|doc|spreadsheet|sheet|csv|xlsx|report|letter)\b", low) else None)
    if want and re.search(r"\b(it|this|that|the|my|last|latest)\b", low):
        ls = listing(200)
        cands = [(r["mtime"], d, r["name"]) for d, rows in (("in", ls["inputs"]), ("out", ls["outputs"]), ("media", ls["media"])) for r in rows if r["kind"] == want]
        if cands:
            return [find_file(sorted(cands, reverse=True)[0][2])]
    return []


def _split_roles(files, text):
    """Main inputs vs helpers (music for add_music, .srt, background / logo images)."""
    kinds = [kind_of(f) for f in files]
    low = (text or "").lower()
    main_kind = ("video" if "video" in kinds else "image" if "image" in kinds else "doc" if "doc" in kinds else "audio" if "audio" in kinds else "none")
    extras, main = {}, []
    for f, k in zip(files, kinds):
        if k == "subtitle":
            extras["subs"] = f
        elif k == "audio" and main_kind == "video":
            extras["music"] = f
        elif k == "image" and main_kind == "video":
            extras.setdefault("images", []).append(f)
        elif k == "image" and main_kind == "image" and main and re.search(r"\b(background|bg|backdrop)\b", low) and not re.search(r"\bcollage|grid\b", low):
            extras["background"] = f
        elif k == "image" and main_kind == "image" and main and "logo" in low:
            extras["logo"] = f
        elif k == "audio" and main_kind == "audio" and main and re.search(r"\b(music|song|soundtrack)\b", low):
            extras["music"] = f
        elif k == main_kind:
            main.append(f)
    return main_kind, main, extras


def screen(text, kind):
    """Guardrails: the general screen for everything, plus the image add-on's stricter screen for photo/video edits."""
    bad = guard.screen(text or "")
    if not bad and kind in ("image", "video", "none"):
        bad = guard.screen_image_prompt(text or "")
    if not bad and kind in ("image", "video") and re.search(r"\b(face[- ]?swap|swap (his|her|their|the|my) face|put \w+('s)? face on|deep ?fake|"
                                                            r"undress|nudify|remove (her|his|their) cloth)", (text or "").lower()):
        bad = "explicit or deceptive deepfakes of real people"
    return bad


def run(cfg, text, files=None, inputs=None, context="", ops=None, progress=None, emit=None):
    """Plan + run. Returns {outputs:[paths], ops, steps, kind, notes, preview}. Raises EditError / ValueError(guardrail)."""
    t0 = time.time()
    files = resolve(text, files, inputs)
    kind, main, extras = _split_roles(files, text)
    bad = screen(text, kind)
    if bad:
        raise ValueError(guard.refusal(bad))
    if files and not main:
        main = [f for f in files if kind_of(f) == kind] or files[:1]
    notes = []
    ops = ops or plan(text, kind, len(main), extras)
    if not ops and kind != "none" and (cfg or {}).get("engines", {}).get("editor", {}).get("planner", "auto") != "rules":
        ops = llm_plan(cfg, text, kind)
        if ops:
            notes.append("planned by the model")
    if not ops:
        if kind == "none":
            raise EditError("drop a video, photo or document into the Editor tab (or name the file), then say what to do, e.g. "
                            "'trim the first 10 seconds and add music', 'remove the background', 'convert to PDF'")
        raise EditError(f"I couldn't work out the edit for this {kind}. Try e.g. " + {
            "video": "'trim the first 10 seconds', 'add a title \"Chapter 1\"', 'compress for WhatsApp'",
            "audio": "'trim to 30 seconds', 'fade in and out', 'convert to mp3'",
            "image": "'remove the background', 'make it brighter', 'crop to square', 'add watermark'",
            "doc": "'replace \"Draft\" with \"Final\"', 'convert to PDF', 'extract pages 1-3', 'set B2 to 100'"}.get(kind, "'convert to pdf'"))
    for o in ops:
        if o["op"] not in OPS:
            raise EditError("unknown operation " + str(o.get("op")))
        if o["op"] == "touch_up" and o.get("prompt"):
            b2 = guard.screen_image_prompt(o["prompt"])
            if b2:
                raise ValueError(guard.refusal(b2))
        if o["op"] == "add_music" and not o.get("music"):
            o["music"] = extras.get("music")
    work = _work()
    cur = list(main)
    produced, steps = [], []
    for n, o in enumerate(ops, 1):
        op = o["op"]
        p = {k: v for k, v in o.items() if k != "op"}
        kinds, fn, multi, fixed_ext = OPS[op][0], OPS[op][1], OPS[op][2], OPS[op][3]
        ck = kind_of(cur[0]) if cur else "none"
        if ck not in kinds and not (op in ("make_doc",) and ck in ("none", "doc")):
            raise EditError(f"'{op}' doesn't apply to a {ck} file")
        if progress:
            progress(f"step {n}/{len(ops)}: {op}")
        if emit:
            emit("tool_call", name="edit_" + op, args={k: (os.path.basename(v) if isinstance(v, str) and os.path.isfile(v) else v) for k, v in p.items()})
        s0 = time.time()
        if op == "make_doc":
            fmt = p.pop("fmt", None) or "docx"
            body = (context or "").strip() or (doc_text(cur[0]) if cur else "")
            body = re.sub(r"^\[[a-z]+\]\s*", "", body, flags=re.M)
            out = _tmp(work, "." + fmt)
            res = make_doc(out, body, p.get("title"))
        elif multi:
            if len(cur) < 2:
                raise EditError(f"'{op}' needs two or more files")
            ext = fixed_ext or _ext(cur[0])
            res = fn(cur, _tmp(work, ext), **p)
        else:
            res = []
            for src in cur:                                    # batch: the same step on every file
                if op == "convert":
                    fmt = str(p.get("fmt", "")).lstrip(".").lower()
                    ext = "." + fmt
                else:
                    ext = fixed_ext or _ext(src)
                    if op == "extract_audio" and p.get("fmt"):
                        ext = "." + p.pop("fmt")
                out = _tmp(work, ext)
                r = _dispatch(op, ck, src, out, {k: v for k, v in p.items() if k != "fmt"} if op == "convert" else p, cfg)
                res += r if isinstance(r, list) else [r]
        res = res if isinstance(res, list) else [res]
        for r in res:
            if os.path.abspath(r) in [os.path.abspath(f) for f in files]:
                raise EditError("refused to overwrite an original")
        side = [r for r in res if kind_of(r) == "subtitle"]
        produced += side
        cur = [r for r in res if r not in side]
        steps.append({"op": op, "params": {k: (os.path.basename(v) if isinstance(v, str) and os.path.isfile(v) else v) for k, v in p.items()},
                      "seconds": round(time.time() - s0, 2), "outputs": len(res)})
    final = []
    origin = main[0] if main else "document"
    for f in cur + produced:
        dst = final_name(origin, _ext(f), "edit")
        shutil.move(f, dst)
        final.append(dst)
        if emit:
            emit("file", op="write", path=dst)
    shutil.rmtree(work, ignore_errors=True)
    preview = ""
    for f in final:
        if kind_of(f) == "doc":
            try:
                preview = doc_text(f)[:1500]
            except Exception:
                pass
            break
    return {"outputs": final, "names": [os.path.basename(f) for f in final], "ops": ops, "steps": steps, "kind": kind,
            "inputs": [os.path.basename(f) for f in files], "notes": notes, "preview": preview, "seconds": round(time.time() - t0, 1)}


def describe(r):
    ops = ", ".join(s["op"].replace("_", " ") for s in r["steps"])
    src = (" of " + ", ".join(r["inputs"][:3])) if r["inputs"] else ""
    txt = f"Done: {ops}{src}. New file{'s' if len(r['names']) > 1 else ''}: " + ", ".join(r["names"][:12]) + \
          f" (in data/outputs/edits; originals untouched; {r['seconds']} s)."
    if r.get("preview"):
        txt += "\n\nPreview:\n" + r["preview"][:900]
    return txt
