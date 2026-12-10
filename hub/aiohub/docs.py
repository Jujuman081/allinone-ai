"""Documents agent backend: extract text from PDF / DOCX / TXT / MD, chunk it per page (or section), embed the chunks
with a local embedding model (nomic-embed-text via Ollama) and answer with file + page citations.
Index lives in AIO_ROOT/data/docs/ so it travels with the USB drive. DOCX uses only the stdlib; PDF uses the vendored
pypdf (BSD-3). If no embedding model is reachable the index falls back to keyword (BM25-style) search."""
import array, base64, hashlib, json, math, os, re, shutil, sys, threading, time, zipfile
import xml.etree.ElementTree as ET
from . import config, llm

sys.path.insert(0, os.path.join(config.HUB_DIR, "vendor"))
EXTS = (".pdf", ".docx", ".txt", ".md", ".markdown")
MAX_FILE = 80 * 1024 * 1024
_LOCK = threading.RLock()
JOB = {"running": False, "done": 0, "total": 0, "message": "", "errors": []}


def dirs():
    base = config.data_dir("docs")
    files = os.path.join(base, "files")
    os.makedirs(files, exist_ok=True)
    return base, files


def _paths():
    base, _ = dirs()
    return os.path.join(base, "chunks.jsonl"), os.path.join(base, "vectors.f32"), os.path.join(base, "index.json")


# ------------------------------------------------------------------ extraction -> [(label, text)]
def _pdf(path):
    from pypdf import PdfReader
    out = []
    for i, page in enumerate(PdfReader(path).pages, 1):
        try:
            t = page.extract_text() or ""
        except Exception:
            t = ""
        if t.strip():
            out.append((f"p.{i}", t))
    return out


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _docx(path):
    """Paragraph text with page numbers from explicit/rendered page breaks; when a file has none, pages are estimated
    (~3000 characters) and labelled with '~'."""
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    pages, cur, page, has_break = [], [], 1, False
    for p in root.iter(W + "p"):
        txt = []
        for el in p.iter():
            if el.tag == W + "t" and el.text:
                txt.append(el.text)
            elif el.tag == W + "tab":
                txt.append("\t")
            elif el.tag == W + "br" and el.get(W + "type") == "page":
                has_break = True
                pages.append((page, "\n".join(cur)))
                cur, page = [], page + 1
            elif el.tag == W + "lastRenderedPageBreak":
                has_break = True
                pages.append((page, "\n".join(cur)))
                cur, page = [], page + 1
        line = "".join(txt).strip()
        if line:
            cur.append(line)
    pages.append((page, "\n".join(cur)))
    pages = [(n, t) for n, t in pages if t.strip()]
    if has_break:
        return [(f"p.{n}", t) for n, t in pages]
    text = "\n".join(t for _, t in pages)
    return [(f"~p.{i + 1}", c) for i, c in enumerate(_split_pages(text, 3000))]


def _split_pages(text, size):
    out, cur = [], ""
    for para in text.split("\n"):
        if len(cur) + len(para) > size and cur:
            out.append(cur)
            cur = ""
        cur += para + "\n"
    if cur.strip():
        out.append(cur)
    return out


def _text(path, md=False):
    with open(path, encoding="utf-8", errors="replace") as f:
        t = f.read()
    if md:   # split on headings so a citation can name the section
        parts = re.split(r"(?m)^(#{1,4} .+)$", t)
        out, head = [], ""
        if parts and not parts[0].startswith("#"):
            if parts[0].strip():
                out.append(("intro", parts[0]))
            parts = parts[1:]
        for i in range(0, len(parts) - 1, 2):
            out.append((parts[i].lstrip("# ").strip()[:60], parts[i] + "\n" + parts[i + 1]))
        if out:
            return out
    return [(f"~p.{i + 1}", c) for i, c in enumerate(_split_pages(t, 3000))]


def extract(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return _pdf(path)
    if ext == ".docx":
        return _docx(path)
    if ext in (".md", ".markdown"):
        return _text(path, md=True)
    if ext == ".txt":
        return _text(path)
    raise ValueError("unsupported file type: " + ext)


def chunk(label_texts, size=1100, overlap=150):
    out = []
    for label, text in label_texts:
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n\s*\n+", "\n", text).strip()
        if len(text) <= size:
            if text:
                out.append((label, text))
            continue
        i = 0
        while i < len(text):
            j = min(len(text), i + size)
            if j < len(text):                      # cut at a sentence/line boundary when possible
                k = max(text.rfind(". ", i + size // 2, j), text.rfind("\n", i + size // 2, j))
                j = k + 1 if k > 0 else j
            out.append((label, text[i:j].strip()))
            if j >= len(text):
                break
            i = max(j - overlap, i + 1)
    return out


# ------------------------------------------------------------------ index storage
def _load():
    cp, vp, ip = _paths()
    meta = {"files": {}, "embed": "", "dim": 0}
    if os.path.exists(ip):
        with open(ip, encoding="utf-8") as f:
            meta = json.load(f)
    chunks = []
    if os.path.exists(cp):
        with open(cp, encoding="utf-8") as f:
            chunks = [json.loads(l) for l in f if l.strip()]
    vecs = array.array("f")
    if os.path.exists(vp) and meta.get("dim"):
        with open(vp, "rb") as f:
            vecs.frombytes(f.read())
    return meta, chunks, vecs


def _save(meta, chunks, vecs):
    cp, vp, ip = _paths()
    for path, data, mode in ((cp, "\n".join(json.dumps(c, ensure_ascii=False) for c in chunks) + "\n" if chunks else "", "w"),):
        with open(path + ".tmp", mode, encoding="utf-8") as f:
            f.write(data)
        os.replace(path + ".tmp", path)
    with open(vp + ".tmp", "wb") as f:
        f.write(vecs.tobytes())
    os.replace(vp + ".tmp", vp)
    with open(ip + ".tmp", "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)
    os.replace(ip + ".tmp", ip)


def _norm(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def add_file(cfg, path, display=None):
    """Index one file (re-indexes if its content changed). Returns dict(name, chunks, embedded, via)."""
    name = display or os.path.basename(path)
    if os.path.splitext(name)[1].lower() not in EXTS:
        raise ValueError("unsupported file type (use PDF, DOCX, TXT or MD)")
    if os.path.getsize(path) > MAX_FILE:
        raise ValueError("file too large (max 80 MB)")
    with open(path, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    with _LOCK:
        meta, chunks, vecs = _load()
        old = meta["files"].get(name)
        if old and old.get("sha") == sha and old.get("n"):
            return {"name": name, "chunks": old["n"], "embedded": bool(meta.get("dim")), "skipped": True}
        ecfg = cfg["engines"]["documents"]
        parts = chunk(extract(path), int(ecfg.get("chunk_chars", 1100)))
        if not parts:
            raise ValueError("no extractable text (scanned PDF? try an OCR'd copy)")
        # drop old chunks of this file
        dim = meta.get("dim", 0)
        keep_c, keep_v = [], array.array("f")
        for i, c in enumerate(chunks):
            if c["file"] != name:
                keep_c.append(c)
                if dim:
                    keep_v.extend(vecs[i * dim:(i + 1) * dim])
        chunks, vecs = keep_c, keep_v
        new_vecs, tag = [], ""
        try:
            for i in range(0, len(parts), 16):
                vs, tag = llm.embed(cfg, [t for _, t in parts[i:i + 16]])
                new_vecs += [_norm(v) for v in vs]
        except llm.LLMError:
            new_vecs = []
        if new_vecs and meta.get("embed") and meta["embed"] != tag and chunks:
            # embedding model changed: older vectors aren't comparable -> keep text, search those by keywords only
            meta["stale"] = True
        if new_vecs and (not dim or meta.get("embed") == tag or not chunks):
            if dim and dim != len(new_vecs[0]):
                chunks, vecs, dim = [], array.array("f"), 0
            dim = len(new_vecs[0])
            meta.update(embed=tag, dim=dim)
        elif dim:                                       # embeddings unavailable now: pad so offsets stay aligned
            new_vecs = [[0.0] * dim for _ in parts]
        for (label, text), idx in zip(parts, range(len(parts))):
            chunks.append({"file": name, "page": label, "text": text})
        for v in new_vecs:
            vecs.extend(v)
        if not meta.get("dim"):
            vecs = array.array("f")                     # keyword-only index
        meta["files"][name] = {"sha": sha, "n": len(parts), "added": time.time(), "src": path, "size": os.path.getsize(path)}
        _save(meta, chunks, vecs)
        return {"name": name, "chunks": len(parts), "embedded": bool(new_vecs), "via": tag or "keywords"}


def add_bytes(cfg, name, data):
    name = os.path.basename(name).replace("\\", "_")
    _, files = dirs()
    dst = os.path.join(files, name)
    with open(dst, "wb") as f:
        f.write(data)
    try:
        return add_file(cfg, dst, name)
    except Exception:
        os.remove(dst)
        raise


def add_folder(cfg, folder, recursive=True):
    """Index every supported file under `folder` (runs in the caller's thread; see start_folder_job)."""
    folder = os.path.abspath(os.path.expanduser(folder))
    if not os.path.isdir(folder):
        raise ValueError("not a folder: " + folder)
    found = []
    for r, ds, fs in os.walk(folder):
        ds[:] = [d for d in ds if not d.startswith(".") and d not in ("node_modules", "__pycache__")]
        for f in fs:
            if os.path.splitext(f)[1].lower() in EXTS:
                found.append(os.path.join(r, f))
        if not recursive:
            break
    return found[:2000]


def start_folder_job(cfg, folder):
    if JOB["running"]:
        raise ValueError("an indexing job is already running")
    paths = add_folder(cfg, folder)
    JOB.update(running=True, done=0, total=len(paths), message=f"indexing {len(paths)} files", errors=[])

    def work():
        for p in paths:
            try:
                add_file(cfg, p, os.path.relpath(p, os.path.dirname(os.path.abspath(folder))).replace("\\", "/"))
            except Exception as e:
                JOB["errors"].append(f"{os.path.basename(p)}: {e}")
            JOB["done"] += 1
        JOB.update(running=False, message=f"done: {JOB['done'] - len(JOB['errors'])} indexed, {len(JOB['errors'])} skipped")
    threading.Thread(target=work, daemon=True).start()
    return len(paths)


def remove(name):
    with _LOCK:
        meta, chunks, vecs = _load()
        if name not in meta["files"]:
            return False
        dim = meta.get("dim", 0)
        nc, nv = [], array.array("f")
        for i, c in enumerate(chunks):
            if c["file"] != name:
                nc.append(c)
                if dim:
                    nv.extend(vecs[i * dim:(i + 1) * dim])
        del meta["files"][name]
        _save(meta, nc, nv)
        _, files = dirs()
        try:
            os.remove(os.path.join(files, name))
        except OSError:
            pass
        return True


def listing():
    meta, chunks, _ = _load()
    return {"files": [{"name": n, "chunks": m["n"], "size": m.get("size", 0), "added": m.get("added", 0)}
                      for n, m in sorted(meta["files"].items())],
            "chunks": len(chunks), "embedding": meta.get("embed") or "keywords only", "job": dict(JOB)}


# ------------------------------------------------------------------ search
_TOK = re.compile(r"[a-z0-9]{2,}")


def _keyword_scores(query, chunks):
    q = set(_TOK.findall(query.lower()))
    if not q:
        return [0.0] * len(chunks)
    df = {w: 0 for w in q}
    toks = []
    for c in chunks:
        t = _TOK.findall(c["text"].lower())
        toks.append(t)
        for w in q & set(t):
            df[w] += 1
    n = len(chunks) or 1
    out = []
    for t in toks:
        sc = 0.0
        L = len(t) or 1
        for w in q:
            tf = t.count(w)
            if tf:
                idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
                sc += idf * (tf * 2.2) / (tf + 1.2 * (0.25 + 0.75 * L / 180))
        out.append(sc)
    return out


def search(cfg, query, k=5, only=None):
    """Return top-k [{file, page, text, score}] using embeddings when available (+ keyword boost)."""
    meta, chunks, vecs = _load()
    if only:
        idx = [i for i, c in enumerate(chunks) if c["file"] in only]
    else:
        idx = list(range(len(chunks)))
    if not idx:
        return []
    kw = _keyword_scores(query, [chunks[i] for i in idx])
    mx = max(kw) or 1.0
    scores = [x / mx * 0.35 for x in kw]
    dim = meta.get("dim", 0)
    if dim and len(vecs) >= dim * len(chunks):
        try:
            qv, tag = llm.embed(cfg, [query])
            if tag == meta.get("embed"):
                q = _norm(qv[0])
                for j, i in enumerate(idx):
                    base = i * dim
                    cos = sum(q[d] * vecs[base + d] for d in range(dim))
                    scores[j] = cos + scores[j]
        except llm.LLMError:
            pass
    order = sorted(range(len(idx)), key=lambda j: -scores[j])[:k]
    return [{"file": chunks[idx[j]]["file"], "page": chunks[idx[j]]["page"], "text": chunks[idx[j]]["text"],
             "score": round(scores[j], 3)} for j in order if scores[j] > 0]
