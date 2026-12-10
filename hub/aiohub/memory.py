"""Long-term memory and personalization. Local only (data/memory/): a key-value list of facts and preferences with an
optional vector index (nomic-embed-text through Ollama) and keyword fallback. Past chats are searched from the saved
sessions. Secrets (keys, passwords, card numbers, private keys, seed phrases) are NEVER stored. The user can see, edit
and forget everything in the Memory screen or by chat ("remember that...", "forget ...", "what do you remember about me")."""
import json, math, os, re, threading, time, uuid
from . import activity, config, store

_LOCK = threading.RLock()
STOP = set("the and for are but not you your with that this have from they will what when where which who how was were been has had its "
           "about into than then them there their out our can all any one get got just like also very more some would could should".split())
SECRET_WORDS = re.compile(r"\b(password|passcode|passphrase|pass ?word|pin( code)?|cvv|cvc|api[ _-]?key|secret( key)?|private key|seed phrase|"
                          r"recovery phrase|mnemonic|token|otp|2fa code|ssn|social security|bvn|routing number|account number)\b\s*(is|are|was|=|:|-)?", re.I)
LONG_TOKEN = re.compile(r"\b[A-Za-z0-9_\-]{28,}\b")
PERSONAL_RE = re.compile(r"\b(i am|i'm|im|i live|i work|i study|my name|call me|i prefer|i like|i love|i hate|i don't like|i do not like|i usually|"
                         r"i always|i never|my (favou?rite|job|wife|husband|partner|son|daughter|kids?|boss|company|business|goal|birthday|"
                         r"timezone|language|laptop|phone|team|project)|i speak|remind me that|i need you to always|from now on)\b", re.I)


def is_secret(text):
    t = text or ""
    if config.looks_secret(t) or LONG_TOKEN.search(t):
        return True
    if SECRET_WORDS.search(t) and re.search(r"[:=]|\bis\b", t):
        return True
    for m in re.finditer(r"(?:\d[ \-]?){13,19}", t):             # card numbers (Luhn)
        d = [int(c) for c in re.sub(r"\D", "", m.group(0))]
        if 13 <= len(d) <= 19 and sum(x if i % 2 == 0 else (x * 2 - 9 if x * 2 > 9 else x * 2) for i, x in enumerate(reversed(d))) % 10 == 0:
            return True
    return False


def _dir():
    return config.data_dir("memory")


def _file():
    return os.path.join(_dir(), "memory.json")


def _vec_file():
    return os.path.join(_dir(), "vectors.json")


def _load():
    with _LOCK:
        try:
            with open(_file(), encoding="utf-8") as f:
                items = json.load(f)
        except (OSError, ValueError):
            items = []
        legacy = os.path.join(_dir(), "memory.jsonl")             # v2.0 file: migrate once
        if os.path.exists(legacy):
            try:
                with open(legacy, encoding="utf-8") as f:
                    for line in f:
                        try:
                            d = json.loads(line)
                            if d.get("text") and not any(i["text"] == d["text"] for i in items):
                                items.append(_new(d["text"], "fact", "user", d.get("t")))
                        except ValueError:
                            pass
                os.replace(legacy, legacy + ".migrated")
                _save(items)
            except OSError:
                pass
        return items


def _save(items):
    with _LOCK:
        tmp = _file() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=1)
        os.replace(tmp, _file())


def _vecs():
    try:
        with open(_vec_file(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _new(text, kind, src, t=None):
    return {"id": uuid.uuid4().hex[:8], "text": text.strip(), "kind": kind, "src": src, "t": t or time.time(), "hits": 0}


def words(text):
    return {w for w in re.findall(r"[a-z0-9]{3,}", (text or "").lower()) if w not in STOP}


def settings(cfg):
    return {"enabled": True, "auto_extract": True, "embeddings": "auto", "max_context": 4, **cfg.get("memory", {})}


def _norm(s):
    return re.sub(r"\W+", " ", s.lower()).strip()


def kind_of(text):
    return "preference" if re.search(r"\b(prefer|like|love|hate|favou?rite|always|never|call me|from now on|don't like|do not like)\b", text, re.I) else "fact"


def add(cfg, text, kind=None, src="user"):
    """Returns (ok, message, entry)."""
    text = re.sub(r"\s+", " ", (text or "")).strip().strip('"')
    if len(text) < 3:
        return False, "nothing to remember", None
    if len(text) > 400:
        text = text[:400]
    if is_secret(text):
        return False, ("refused: that looks like a secret (password, key, token, card or recovery phrase). I never store those. "
                       "Keep them in a password manager."), None
    with _LOCK:
        items = _load()
        for i in items:
            if _norm(i["text"]) == _norm(text) or (len(words(text)) >= 3 and len(words(i["text"]) & words(text)) / max(1, len(words(i["text"]) | words(text))) > 0.8):
                i["t"] = time.time()
                _save(items)
                return True, "already known", i
        e = _new(text, kind or kind_of(text), src)
        items.append(e)
        cap = int(settings(cfg).get("max_items", 500))
        if len(items) > cap:                                   # drop the oldest automatic ones first
            items.sort(key=lambda x: (x["src"] != "auto", x["t"]))
            items = items[len(items) - cap:]
        _save(items)
    activity.emit("memory", op="add", text=text[:120], src=src)
    if settings(cfg).get("embeddings", "auto") != "off":
        threading.Thread(target=_embed_one, args=(cfg, e["id"], text), daemon=True).start()
    return True, "saved", e


def _embed_one(cfg, eid, text):
    try:
        from . import llm
        v, tag = llm.embed(cfg, [text])
        with _LOCK:
            vs = _vecs()
            vs[eid] = [round(x, 5) for x in v[0]]
            vs["_model"] = tag
            tmp = _vec_file() + ".tmp"
            with open(tmp, "w") as f:
                json.dump(vs, f)
            os.replace(tmp, _vec_file())
    except Exception:
        pass


def list_all(q=None, kind=None):
    items = _load()
    if kind:
        items = [i for i in items if i["kind"] == kind]
    if q:
        w = words(q)
        items = [i for i in items if w & words(i["text"]) or q.lower() in i["text"].lower()]
    return sorted(items, key=lambda i: -i["t"])


def edit(eid, text):
    if is_secret(text):
        return False, "refused: that looks like a secret"
    with _LOCK:
        items = _load()
        for i in items:
            if i["id"] == eid:
                i["text"], i["t"], i["src"] = text.strip()[:400], time.time(), "user"
                _save(items)
                vs = _vecs()
                if eid in vs:
                    vs.pop(eid)
                    with open(_vec_file(), "w") as f:
                        json.dump(vs, f)
                return True, "updated"
    return False, "no such memory"


def forget(eid):
    with _LOCK:
        items = _load()
        keep = [i for i in items if i["id"] != eid]
        if len(keep) == len(items):
            return False
        _save(keep)
        vs = _vecs()
        if vs.pop(eid, None) is not None:
            with open(_vec_file(), "w") as f:
                json.dump(vs, f)
    activity.emit("memory", op="forget", id=eid)
    return True


def forget_matching(query):
    w = words(query)
    if not w:
        return []
    gone = []
    with _LOCK:
        items = _load()
        keep = []
        for i in items:
            iw = words(i["text"])
            if iw and (len(w & iw) >= max(1, min(2, len(w))) and len(w & iw) / len(w) >= 0.5):
                gone.append(i)
            else:
                keep.append(i)
        if gone:
            _save(keep)
            vs = _vecs()
            for g in gone:
                vs.pop(g["id"], None)
            with open(_vec_file(), "w") as f:
                json.dump(vs, f)
    return gone


def forget_all():
    with _LOCK:
        n = len(_load())
        _save([])
        with open(_vec_file(), "w") as f:
            json.dump({}, f)
    return n


def _cos(a, b):
    na = math.sqrt(sum(x * x for x in a)) or 1
    nb = math.sqrt(sum(x * x for x in b)) or 1
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


def search(cfg, query, k=5):
    """Hybrid ranking: keyword overlap (+ vector similarity when it helps). Returns [(score, entry)]."""
    items = _load()
    if not items:
        return []
    qw = words(query)
    scored = []
    for i in items:
        iw = words(i["text"])
        kw = len(qw & iw) / math.sqrt(max(1, len(iw))) if qw else 0.0
        scored.append([kw, i])
    mode = settings(cfg).get("embeddings", "auto")
    top_kw = max((s for s, _ in scored), default=0)
    if mode != "off" and qw and (mode == "on" or top_kw < 1.0):          # keywords were weak: try the vectors
        vs = _vecs()
        have = [s for s in scored if s[1]["id"] in vs]
        if have:
            try:
                from . import llm
                qv = llm.embed(cfg, [query])[0][0]
                for s in have:
                    s[0] += max(0.0, _cos(qv, vs[s[1]["id"]]) - 0.45) * 4
            except Exception:
                pass
    out = [(round(s, 3), i) for s, i in sorted(scored, key=lambda x: -x[0]) if s >= 0.3][:k]
    return out


def past_chats(query, k=3, exclude=None):
    qw = words(query)
    if len(qw) < 1:
        return []
    out = []
    for s in store.list_sessions(40):
        if s["id"] == exclude:
            continue
        try:
            sess = store.load_session(s["id"])
        except ValueError:
            continue
        for a, b in zip(sess.get("messages", [])[::2], sess.get("messages", [])[1::2]):
            txt = (a.get("content") or "") + " " + (b.get("content") or "")[:400]
            ov = len(qw & words(txt))
            if ov >= max(2, len(qw) // 2):
                out.append((ov, s["title"], (a.get("content") or "")[:120], (b.get("content") or "")[:200]))
    return sorted(out, key=lambda x: -x[0])[:k]


PAST_RE = re.compile(r"\b(last time|earlier|we (talked|discussed|spoke)|remember when|previous(ly)?|you (said|told me|suggested)|our (last )?(chat|conversation)|yesterday)\b", re.I)


def context(cfg, query, session_id=None):
    """System-prompt block with what is relevant to this request. Empty string when memory is off or nothing matches."""
    s = settings(cfg)
    if not s["enabled"] or not query:
        return ""
    lines = []
    hits = search(cfg, query, int(s["max_context"]))
    for _, e in hits:
        lines.append("- " + e["text"])
    prefs = [i for i in list_all(kind="preference")[:3] if not any(i["text"] in l for l in lines)]
    for p in prefs:
        lines.append("- " + p["text"])
    block = ""
    if lines:
        block = "What you know about the user (use it naturally, never recite it, and don't mention memory unless asked):\n" + "\n".join(lines[:int(s["max_context"]) + 3])
    if PAST_RE.search(query):
        pc = past_chats(query, 2, exclude=session_id)
        if pc:
            block += "\nRelevant earlier chats:\n" + "\n".join(f"- [{t}] user: {a} | you: {b}" for _, t, a, b in pc)
    return block


FORGET_ALL_RE = re.compile(r"^\s*(please )?(forget|delete|erase|wipe) (everything|all( of)? (my )?(memor(y|ies)|data)|all you know)( about me)?\W*$", re.I)


def handle_command(cfg, task):
    """Chat commands that need no model. Returns a result dict or None."""
    t = (task or "").strip()
    m = re.match(r"^\s*(please\s+)?remember( that|:)?\s+(.+)", t, re.I | re.S)
    if m:
        ok, msg, e = add(cfg, m.group(3), src="user")
        return {"text": ("Noted. I'll remember that." if ok and msg == "saved" else "I already knew that." if ok else msg), "via": "memory", "model": "-"}
    if FORGET_ALL_RE.match(t):
        return {"text": "I won't wipe everything from a chat message by accident. Open Memory in the launcher and press \"Forget everything\" "
                        "(it asks you to confirm), or tell me what to forget, for example: forget my favourite colour.", "via": "memory", "model": "-"}
    m = re.match(r"^\s*(please\s+)?forget( about| that)?( what i said about)?\s+(.+)", t, re.I | re.S)
    if m and not re.search(r"\b(it|this)\s*$", m.group(4).strip(), re.I):
        gone = forget_matching(m.group(4))
        return {"text": (f"Forgotten ({len(gone)}): " + "; ".join(g["text"] for g in gone)) if gone else "I couldn't find anything like that in memory.",
                "via": "memory", "model": "-"}
    if re.search(r"\b(what (do|did|have) you (remember|know|learn\w*|store\w*)|show (me )?(my |your )?memor(y|ies)|what('s| is) in your memory)\b.{0,30}\b(me|about me|memory|memories|so far)?\b", t, re.I) and len(t) < 90:
        items = list_all()
        if not items:
            return {"text": "I don't know anything about you yet. Tell me things (\"remember that I prefer short answers\") and I'll keep them on this computer.", "via": "memory", "model": "-"}
        return {"text": "Here's what I remember about you (open Memory in the launcher to edit or forget):\n" +
                "\n".join(f"- {i['text']}" + (" (learned automatically)" if i["src"] == "auto" else "") for i in items[:40]), "via": "memory", "model": "-"}
    return None


EXTRACT_PROMPT = ("From the user's message, extract durable facts or preferences about THE USER that would help a personal assistant later "
                  "(name, location, job, language, tastes, goals, routines, people, preferences about how you answer). "
                  "Only use statements the user makes about themselves, never their questions. Ignore the task itself, one-off requests, opinions about the world, and anything secret (passwords, keys, card numbers). "
                  'Reply with only a JSON list like [{"text":"The user lives in Lagos","kind":"fact"}] or [] if there is nothing. '
                  "Write each text in the third person, under 20 words. Max 3 items.\n\nUser message: ")


def maybe_extract(cfg, user_msg, source="text"):
    """Background, gated and cheap: only messages that talk about the user trigger one small-model call."""
    s = settings(cfg)
    if not (s["enabled"] and s["auto_extract"]) or source in ("schedule", "team") or not PERSONAL_RE.search(user_msg or "") or len(user_msg) > 600 \
            or re.match(r"^\s*(please\s+)?(remember|forget)\b", user_msg, re.I) \
            or user_msg.strip().endswith("?") or re.match(r"^\s*(what|where|who|when|why|how|do|does|did|can|could|is|are|will)\b", user_msg, re.I):
        return

    def work():
        try:
            from . import llm
            r = llm.complete(cfg, "brain", [{"role": "user", "content": EXTRACT_PROMPT + user_msg[:600]}], max_tokens=160, mode="light")
            m = re.search(r"\[.*\]", r["text"], re.S)
            for d in (json.loads(m.group(0)) if m else [])[:3]:
                if isinstance(d, dict) and d.get("text") and not re.search(r"\b(seeks?|asks?|asking|wants? to know|is curious|inquir)", str(d["text"]), re.I):
                    add(cfg, str(d["text"]), kind=d.get("kind") if d.get("kind") in ("fact", "preference") else None, src="auto")
        except Exception:
            pass
    threading.Thread(target=work, daemon=True).start()


def export():
    return {"exported": time.strftime("%Y-%m-%d %H:%M:%S"), "items": [{k: v for k, v in i.items() if k != "hits"} for i in _load()]}
