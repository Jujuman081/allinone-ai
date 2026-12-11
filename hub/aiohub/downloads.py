"""Model-download manager: one queue (one download at a time so a slow link or a USB drive isn't thrashed), with live
progress (bytes, speed, ETA), pause / resume / cancel and a free-disk check. Partial files are kept, so pause and
restart resume where they stopped. Jobs: Ollama models, add-on installs and Piper voices. The launcher polls /api/downloads."""
import json, os, shutil, threading, time
from . import config

JOBS = {}            # id -> job dict
ORDER = []           # ids, oldest first
_LOCK = threading.RLock()
_WAKE = threading.Event()
_WORKER = {"t": None}
HISTORY_MAX = 30


class Cancelled(Exception):
    pass


def _path():
    return os.path.join(config.data_dir("config"), "downloads.json")


def _save():
    try:
        done = [JOBS[i] for i in ORDER if JOBS[i]["state"] in ("done", "error", "cancelled", "paused")][-HISTORY_MAX:]
        with open(_path(), "w", encoding="utf-8") as f:
            json.dump(done, f)
    except OSError:
        pass


def load():
    """Restore history; anything unfinished becomes 'paused' (resumable)."""
    try:
        with open(_path(), encoding="utf-8") as f:
            rows = json.load(f)
    except (OSError, ValueError):
        return
    with _LOCK:
        for j in rows:
            if j["id"] not in JOBS:
                if j["state"] in ("queued", "running"):
                    j["state"] = "paused"
                JOBS[j["id"]] = j
                ORDER.append(j["id"])


def free_gb(path=None):
    p = path or config.root()
    os.makedirs(p, exist_ok=True)
    return shutil.disk_usage(p).free / 1e9


def _new(kind, name, label, est_gb, args):
    jid = "d%d%s" % (int(time.time() * 1000) % 10**9, len(JOBS))
    j = {"id": jid, "kind": kind, "name": name, "label": label, "state": "queued", "done": 0, "total": int(est_gb * 1e9) if est_gb else 0,
         "speed": 0.0, "eta": None, "t_add": time.time(), "t_start": None, "t_end": None, "error": "", "note": "", "est_gb": est_gb,
         "args": args}
    with _LOCK:
        JOBS[jid] = j
        ORDER.append(jid)
    return j


def _find_active(kind, name):
    for i in ORDER:
        j = JOBS[i]
        if j["kind"] == kind and j["name"] == name and j["state"] in ("queued", "running"):
            return j


def enqueue(kind, name, label=None, est_gb=0.0, args=None):
    with _LOCK:
        j = _find_active(kind, name)
        if j:
            return j
        j = _new(kind, name, label or name, est_gb, args or {})
    _ensure_worker()
    _WAKE.set()
    return j


def pull_model(tag, est_gb=0.0):
    return enqueue("model", tag, tag, est_gb)


def install_addons(names, est_gb=0.0):
    names = [n for n in names]
    return enqueue("addon", ",".join(names), "Add-on: " + ", ".join(names), est_gb, {"names": names})


def nllb_model(size, est_gb=0.0):
    from . import nllb
    c = nllb.CATALOG[size]
    return enqueue("nllb", size, "Translation model: " + c["label"], est_gb or c["gb"], {"size": size})


def piper_voice(voice, est_gb=0.065):
    return enqueue("voice", voice, "Voice: " + voice, est_gb)


def snapshot():
    with _LOCK:
        out = []
        for i in ORDER:
            j = dict(JOBS[i])
            j.pop("args", None)
            j["pct"] = round(100.0 * j["done"] / j["total"], 1) if j["total"] else (100.0 if j["state"] == "done" else 0.0)
            out.append(j)
        return {"jobs": out[-40:], "free_gb": round(free_gb(), 1),
                "active": any(JOBS[i]["state"] in ("queued", "running") for i in ORDER)}


def pause(jid):
    with _LOCK:
        j = JOBS.get(jid)
        if j and j["state"] in ("queued", "running"):
            j["want"] = "paused"
            if j["state"] == "queued":
                j["state"] = "paused"
        return j


def resume(jid):
    with _LOCK:
        j = JOBS.get(jid)
        if j and j["state"] in ("paused", "error", "cancelled"):
            j.update(state="queued", error="", want=None)
    _ensure_worker()
    _WAKE.set()
    return j


def cancel(jid):
    with _LOCK:
        j = JOBS.get(jid)
        if j and j["state"] in ("queued", "running", "paused"):
            j["want"] = "cancelled"
            if j["state"] != "running":
                j["state"] = "cancelled"
        return j


def remove(jid):
    with _LOCK:
        j = JOBS.get(jid)
        if j and j["state"] not in ("running", "queued"):
            JOBS.pop(jid)
            ORDER.remove(jid)
            _save()
            return True
    return False


def _ensure_worker():
    with _LOCK:
        if _WORKER["t"] and _WORKER["t"].is_alive():
            return
        t = threading.Thread(target=_loop, daemon=True, name="aio-downloads")
        _WORKER["t"] = t
        t.start()


def _next():
    with _LOCK:
        for i in ORDER:
            if JOBS[i]["state"] == "queued":
                return JOBS[i]


def _loop():
    while True:
        j = _next()
        if not j:
            if not _WAKE.wait(30):
                with _LOCK:
                    if not _next():
                        return
            _WAKE.clear()
            continue
        _run(j)


def _run(j):
    from . import addons
    with _LOCK:
        j.update(state="running", t_start=time.time(), error="", want=None)
        j.setdefault("t_first", j["t_start"])
    last = {"t": time.time(), "b": j["done"], "v": 0.0}

    multi = {"base": 0, "pd": 0, "pt": 0}

    def progress(done, total):
        now = time.time()
        with _LOCK:
            if j["kind"] in ("addon", "nllb", "voice"):       # several files in sequence: report the running sum
                if done < multi["pd"]:
                    multi["base"] += multi["pt"]
                multi["pd"], multi["pt"] = done, total or done
                done, total = multi["base"] + done, max(j["total"], multi["base"] + (total or done))
            j["done"] = int(done)
            if total:
                j["total"] = int(total)
            dt = now - last["t"]
            if dt >= 1.0:
                inst = (done - last["b"]) / dt
                last["v"] = inst if not last["v"] else 0.6 * last["v"] + 0.4 * inst
                last.update(t=now, b=done)
                j["speed"] = last["v"]
                rem = max(0, (j["total"] or 0) - done)
                j["eta"] = int(rem / last["v"]) if last["v"] > 1 and rem else None

    def should_stop():
        return bool(j.get("want"))

    addons._TL.progress, addons._TL.cancel = progress, should_stop
    try:
        need = (j.get("est_gb") or 0) * 1.1 - (j["done"] / 1e9)
        if need > 0.05 and free_gb() < need:
            raise RuntimeError(f"not enough free disk space: need about {need:.1f} GB, {free_gb():.1f} GB free")
        if j["kind"] == "model":
            from . import models as _models            # always-on screen, also for jobs restored from history
            _why = _models.screen(j["name"])
            if _why:
                raise _models.ModelRefused(_models.refusal_message(j["name"], _why))
            addons.pull_ollama([j["name"]])
        elif j["kind"] == "model_install":
            from . import models as _models
            _models.perform(j, progress, should_stop)
        elif j["kind"] == "addon":
            addons.install(j["args"]["names"], log=lambda *a, **k: j.__setitem__("note", " ".join(str(x) for x in a)[-160:]))
        elif j["kind"] == "nllb":
            from . import nllb
            nllb.install(j["args"]["size"], log=lambda *a, **k: j.__setitem__("note", " ".join(str(x) for x in a)[-160:]))
        elif j["kind"] == "voice":
            from . import translator
            translator.install_voice(j["name"])
        else:
            raise RuntimeError("unknown download kind")
        with _LOCK:
            j.update(state="done", t_end=time.time(), speed=0.0, eta=None)
            if j["total"] and j["done"] < j["total"]:
                j["done"] = j["total"]
    except (addons.Cancelled, Cancelled):
        with _LOCK:
            j.update(state="cancelled" if j.get("want") == "cancelled" else "paused", speed=0.0, eta=None)
    except Exception as e:
        with _LOCK:
            j.update(state="error", error=config.redact(f"{type(e).__name__}: {e}")[:240], speed=0.0, eta=None)
    finally:
        addons._TL.progress = addons._TL.cancel = None
        with _LOCK:
            j["t_end"] = j.get("t_end") or time.time()
            j.pop("want", None)
        _save()
