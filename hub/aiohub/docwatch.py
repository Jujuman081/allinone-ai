"""Documents folder watcher: keeps the document index in step with chosen folders.
New and changed PDF / DOCX / TXT / MD files are indexed a few seconds after they settle; deleted ones are dropped from the index.
Plain polling (standard library only, works the same on Windows / macOS / Linux / a USB stick), light on CPU: one directory walk every
`interval_s` (default 30 s). OFF by default. It only READS your folders and writes to AIO Hub's own index."""
import json, os, threading, time

from . import config, docs

_STATE = {"thread": None, "stop": threading.Event(), "last": {}, "scanning": False}
SETTLE_S = 3.0                    # a file must not have changed for this long (still being copied/saved otherwise)
MAX_PER_SCAN = 25                 # keep each pass short; the rest follows on the next pass


def _state_path():
    return os.path.join(config.data_dir("docs"), "watch-state.json")


def _load():
    try:
        with open(_state_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(st):
    tmp = _state_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f)
    os.replace(tmp, _state_path())


def display_name(folder, path):
    return os.path.relpath(path, os.path.dirname(os.path.abspath(folder))).replace("\\", "/")


def _walk(folder, recursive=True):
    out = {}
    for r, ds, fs in os.walk(folder):
        ds[:] = [d for d in ds if not d.startswith(".") and d not in ("node_modules", "__pycache__")]
        for f in fs:
            if os.path.splitext(f)[1].lower() in docs.EXTS and not f.startswith(("~$", ".")):
                p = os.path.join(r, f)
                try:
                    stt = os.stat(p)
                except OSError:
                    continue
                out[p] = (stt.st_mtime, stt.st_size)
        if not recursive:
            break
    return out


def scan(cfg, now=None):
    """One pass. Returns {"added": [...], "changed": [...], "removed": [...], "errors": [...], "pending": n}."""
    wc = cfg.get("docwatch", {})
    now = now or time.time()
    res = {"added": [], "changed": [], "removed": [], "errors": [], "pending": 0}
    st = _load()
    budget = MAX_PER_SCAN
    folders = [os.path.abspath(os.path.expanduser(f)) for f in wc.get("folders", []) if f]
    for folder in folders:
        if not os.path.isdir(folder):
            res["errors"].append(f"{folder}: folder not found")
            continue
        known = st.setdefault(folder, {})
        seen = _walk(folder, wc.get("recursive", True))
        for p, (mt, sz) in sorted(seen.items()):
            rel = known.get(p)
            if rel and rel["mtime"] == mt and rel["size"] == sz and rel.get("ok"):
                continue
            if now - mt < SETTLE_S:
                res["pending"] += 1
                continue
            if budget <= 0:
                res["pending"] += 1
                continue
            budget -= 1
            try:
                r = docs.add_file(cfg, p, display_name(folder, p))
                known[p] = {"mtime": mt, "size": sz, "ok": True, "name": r["name"]}
                (res["changed"] if rel else res["added"]).append(r["name"])
            except Exception as e:
                known[p] = {"mtime": mt, "size": sz, "ok": True, "name": display_name(folder, p), "error": str(e)[:80]}   # don't retry an unreadable file until it changes
                res["errors"].append(f"{os.path.basename(p)}: {str(e)[:80]}")
        if wc.get("remove_deleted", True):
            for p in [p for p in known if p not in seen]:
                name = known.pop(p).get("name") or display_name(folder, p)
                if docs.remove(name):
                    res["removed"].append(name)
    for folder in [f for f in st if f not in folders]:       # a folder taken off the watch list: forget our state (the index keeps its files)
        st.pop(folder)
    _save(st)
    return res


def summary(res):
    bits = []
    if res["added"]:
        bits.append(f"{len(res['added'])} new")
    if res["changed"]:
        bits.append(f"{len(res['changed'])} updated")
    if res["removed"]:
        bits.append(f"{len(res['removed'])} removed")
    return ", ".join(bits)


def status():
    cfg = config.load_config()
    wc = cfg.get("docwatch", {})
    return {"enabled": bool(wc.get("enabled")), "folders": wc.get("folders", []), "running": bool(_STATE["thread"] and _STATE["thread"].is_alive()),
            "last": _STATE["last"], "interval_s": wc.get("interval_s", 30)}


def _loop():
    while not _STATE["stop"].wait(5):
        try:
            cfg = config.load_config()
            wc = cfg.get("docwatch", {})
            if not wc.get("enabled") or not wc.get("folders"):
                continue
            if time.time() - _STATE["last"].get("t", 0) < max(10, int(wc.get("interval_s", 30))):
                continue
            if docs.JOB["running"]:
                continue
            _STATE["scanning"] = True
            res = scan(cfg)
            _STATE["scanning"] = False
            _STATE["last"] = {"t": time.time(), **{k: (v if k == "pending" else v[:20]) for k, v in res.items()}}
            if (res["added"] or res["changed"] or res["removed"]) and wc.get("notify", True):
                from . import scheduler
                names = (res["added"] + res["changed"])[:5]
                scheduler.push_inbox("📄 Documents updated", summary(res) + (": " + ", ".join(names) if names else ""), None, None, "docs")
        except Exception as e:
            _STATE["scanning"] = False
            _STATE["last"] = {"t": time.time(), "errors": [str(e)[:120]], "added": [], "changed": [], "removed": [], "pending": 0}


def start():
    if _STATE["thread"] and _STATE["thread"].is_alive():
        return
    _STATE["stop"].clear()
    t = threading.Thread(target=_loop, daemon=True, name="aio-docwatch")
    _STATE["thread"] = t
    t.start()


def stop():
    _STATE["stop"].set()
