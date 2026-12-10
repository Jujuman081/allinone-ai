#!/usr/bin/env python3
"""Manage an Ollama model store folder without the Ollama downloader (works on any OS, stdlib only).
  ollama_store.py has    STORE name:tag
  ollama_store.py import SRC_STORE DST_STORE name:tag [...]   # hard-link (or copy) models you already have
  ollama_store.py pull   STORE name:tag                       # direct download from registry.ollama.ai (resumable)
A store is the folder Ollama uses for OLLAMA_MODELS (contains blobs/ and manifests/)."""
import json, os, shutil, sys, urllib.request

REG = os.environ.get("AIO_OLLAMA_REGISTRY", "https://registry.ollama.ai/v2/library")   # override for mirrors / tests


class Cancelled(Exception):
    """Raised by a cancel() callback to stop a pull; the .part file is kept so the pull can resume."""


def _split(ref):
    name, _, tag = ref.partition(":")
    return name, tag or "latest"


def _manifest_path(store, ref):
    name, tag = _split(ref)
    return os.path.join(store, "manifests", "registry.ollama.ai", "library", name, tag)


def _digests(man):
    return [man["config"]["digest"]] + [l["digest"] for l in man["layers"]]


def has(store, ref):
    mp = _manifest_path(store, ref)
    if not os.path.exists(mp):
        return False
    with open(mp) as f:
        man = json.load(f)
    return all(os.path.exists(os.path.join(store, "blobs", d.replace(":", "-"))) for d in _digests(man))


def import_model(src, dst, ref):
    mp = _manifest_path(src, ref)
    if not os.path.exists(mp):
        print(f"  {ref}: not in {src}")
        return False
    with open(mp) as f:
        man = json.load(f)
    os.makedirs(os.path.join(dst, "blobs"), exist_ok=True)
    for d in _digests(man):
        s = os.path.join(src, "blobs", d.replace(":", "-"))
        t = os.path.join(dst, "blobs", d.replace(":", "-"))
        if os.path.exists(t) and os.path.getsize(t) == os.path.getsize(s):
            continue
        try:
            os.link(s, t)
        except OSError:
            shutil.copyfile(s, t)
    os.makedirs(os.path.dirname(_manifest_path(dst, ref)), exist_ok=True)
    shutil.copyfile(mp, _manifest_path(dst, ref))
    print(f"  {ref}: imported")
    return True


def _download(url, path, size=None, progress=None, cancel=None):
    part = path + ".part"
    have = os.path.getsize(part) if os.path.exists(part) else 0
    for attempt in range(30):
        req = urllib.request.Request(url, headers={"Range": f"bytes={have}-"} if have else {})
        try:
            with urllib.request.urlopen(req, timeout=60) as r, open(part, "ab" if have else "wb") as f:
                if have and r.status != 206:
                    f.truncate(0)
                    have = 0
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    have += len(chunk)
                    if progress:
                        progress(have)
                    if cancel and cancel():
                        raise Cancelled()
                    if size and size > (64 << 20) and have % (256 << 20) < (1 << 20):
                        print(f"    {have >> 20} / {size >> 20} MiB", flush=True)
            break
        except Cancelled:
            raise
        except Exception as e:
            print(f"    retry {attempt + 1}: {type(e).__name__}", flush=True)
            have = os.path.getsize(part) if os.path.exists(part) else 0
    else:
        raise SystemExit(f"download failed: {url}")
    os.replace(part, path)


def pull(store, ref, progress=None, cancel=None):
    """progress(done_bytes, total_bytes) is called while downloading; cancel() -> True stops (raises Cancelled, resumable)."""
    name, tag = _split(ref)
    req = urllib.request.Request(f"{REG}/{name}/manifests/{tag}",
                                 headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
    man = json.loads(raw)
    os.makedirs(os.path.join(store, "blobs"), exist_ok=True)
    sizes = {man["config"]["digest"]: man["config"].get("size")}
    sizes.update({l["digest"]: l.get("size") for l in man["layers"]})
    total = sum(v or 0 for v in sizes.values())
    base = 0
    for d in _digests(man):
        t = os.path.join(store, "blobs", d.replace(":", "-"))
        if os.path.exists(t) and (not sizes.get(d) or os.path.getsize(t) == sizes[d]):
            base += sizes.get(d) or 0
            continue
        print(f"  fetch {d[:19]}… ({(sizes.get(d) or 0) >> 20} MiB)", flush=True)
        _download(f"{REG}/{name}/blobs/{d}", t, sizes.get(d),
                  (lambda have, b=base: progress(b + have, total)) if progress else None, cancel)
        base += sizes.get(d) or 0
    if progress:
        progress(total, total)
    os.makedirs(os.path.dirname(_manifest_path(store, ref)), exist_ok=True)
    with open(_manifest_path(store, ref), "wb") as f:
        f.write(raw)
    print(f"  {ref}: downloaded")


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) >= 3 and a[0] == "has":
        sys.exit(0 if has(a[1], a[2]) else 1)
    if len(a) >= 4 and a[0] == "import":
        ok = [import_model(a[1], a[2], r) for r in a[3:]]
        sys.exit(0 if all(ok) else 1)
    if len(a) >= 3 and a[0] == "pull":
        for r in a[2:]:
            pull(a[1], r)
        sys.exit(0)
    print(__doc__)
    sys.exit(2)
