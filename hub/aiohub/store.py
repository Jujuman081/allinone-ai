"""Chat history (one JSON file per session), long-term memory (JSONL) and skills (Markdown files).
All stored under AIO_ROOT/data so a USB drive carries them between PCs."""
import glob, json, os, re, time, uuid
from . import config

SAFE_ID = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")


def _session_path(sid):
    if not SAFE_ID.match(sid or ""):
        raise ValueError("bad session id")
    return os.path.join(config.data_dir("history"), sid + ".json")


def new_session_id():
    return time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]


def load_session(sid):
    try:
        with open(_session_path(sid), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"id": sid, "title": "", "messages": []}


def save_session(s):
    p = _session_path(s["id"])
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def list_sessions(limit=100):
    out = []
    for p in sorted(glob.glob(os.path.join(config.data_dir("history"), "*.json")), key=os.path.getmtime, reverse=True)[:limit]:
        try:
            with open(p, encoding="utf-8") as f:
                s = json.load(f)
            out.append({"id": s["id"], "title": s.get("title") or "(untitled)", "updated": os.path.getmtime(p),
                        "count": len(s.get("messages", []))})
        except (OSError, ValueError, KeyError):
            continue
    return out


def delete_session(sid):
    try:
        os.remove(_session_path(sid))
        return True
    except OSError:
        return False


# ---------- memory ----------
def _mem_path():
    return os.path.join(config.data_dir("memory"), "memory.jsonl")


def remember(text):
    text = (text or "").strip()
    if not text:
        return False, "nothing to remember"
    if config.looks_secret(text) or re.search(r"\b(password|passcode|api[_ ]?key|secret key|pin)\b\s*[:=]", text, re.I):
        return False, "refused: that looks like a secret; keep secrets in a password manager, not in memory"
    with open(_mem_path(), "a", encoding="utf-8") as f:
        f.write(json.dumps({"t": time.time(), "text": text}, ensure_ascii=False) + "\n")
    return True, "saved"


def memories():
    out = []
    try:
        with open(_mem_path(), encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line)["text"])
                except (ValueError, KeyError):
                    pass
    except OSError:
        pass
    return out


def recall(query, k=4):
    words = {w for w in re.findall(r"[a-z0-9]{3,}", (query or "").lower())}
    scored = []
    for m in memories():
        s = len(words & set(re.findall(r"[a-z0-9]{3,}", m.lower())))
        if s:
            scored.append((s, m))
    return [m for _, m in sorted(scored, key=lambda x: -x[0])[:k]]


# ---------- skills ----------
def _skill_dirs():
    return [os.path.join(config.HUB_DIR, "skills"), config.data_dir("skills")]


def _parse_skill(path):
    with open(path, encoding="utf-8") as f:
        raw = f.read()
    meta, body = {}, raw
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) == 3:
            for line in parts[1].splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip()
            body = parts[2].strip()
    name = meta.get("name") or os.path.splitext(os.path.basename(path))[0]
    return {"name": name, "description": meta.get("description", ""), "engine": meta.get("engine", "auto"),
            "body": body, "user": path.startswith(config.data_dir("skills"))}


def list_skills():
    seen = {}
    for d in _skill_dirs():
        for p in sorted(glob.glob(os.path.join(d, "*.md"))):
            try:
                s = _parse_skill(p)
                seen[s["name"]] = s
            except OSError:
                pass
    return list(seen.values())


def get_skill(name):
    for s in list_skills():
        if s["name"] == name:
            return s
    return None
