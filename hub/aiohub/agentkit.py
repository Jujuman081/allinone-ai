"""Shared helpers for the v2.9 agents: output folders, finding the user's files in a request, approval cards, SVG charts."""
import html, os, re, secrets, time
from . import config

FILE_RE = re.compile(r"([\w\\/:.\-~ ]*?[\w\-~]+\.(csv|tsv|xlsx|json|txt|md|srt|vtt|wav|mp3|m4a|ogg|opus|webm|mp4|png|jpe?g|webp|bmp|tiff?|pdf))\b", re.I)


def out_dir(kind="files"):
    d = os.path.join(config.root(), "data", "outputs", kind)
    os.makedirs(d, exist_ok=True)
    return d


def stamp(prefix, ext):
    return f"{prefix}-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}.{ext}"


def search_dirs():
    from . import engines
    return [engines.workspace(), config.data_dir("docs"), config.data_dir("inbox"), os.path.join(config.root(), "data", "outputs", "files"),
            os.path.expanduser("~"), os.path.join(os.path.expanduser("~"), "Downloads"), os.path.join(os.path.expanduser("~"), "Documents")]


def find_files(text, exts=None):
    """Existing files named in the request (absolute, ~, or relative to the workspace / docs / Downloads / Documents)."""
    out = []
    for m in FILE_RE.finditer(text or ""):
        cand, ext = m.group(1).strip().strip("'\""), m.group(2).lower()
        if exts and ext not in exts:
            continue
        tries = [os.path.expanduser(cand)] if os.path.isabs(os.path.expanduser(cand)) else []
        words = cand.split()
        for k in range(len(words)):                      # "analyse my sales.csv" -> try "sales.csv" too
            tail = " ".join(words[k:])
            tries += [os.path.join(d, tail) for d in search_dirs()]
        for p in tries:
            if os.path.isfile(p):
                out.append(os.path.realpath(p))
                break
    return list(dict.fromkeys(out))


def confirm_card(name, args, summary, reason):
    """Register an approval card (launcher / phone Approve-Deny). Nothing runs until the user approves."""
    from . import engines
    pid = secrets.token_hex(6)
    engines.PENDING[pid] = {"name": name, "args": args, "exp": time.time() + 900}
    return {"id": pid, "tool": name, "summary": summary[:600], "reason": reason}


def svg_chart(title, labels, values, kind="bar", path=None, unit=""):
    """Small self-contained SVG bar/line chart (no matplotlib needed). Returns the file name in outputs/images."""
    labels = [str(x)[:18] for x in labels][:40]
    values = [float(v) for v in values][:40]
    W, H, L, B, T = 760, 380, 70, 70, 40
    vmax = max([abs(v) for v in values] + [1e-9])
    n = max(1, len(values))
    pw, ph = W - L - 20, H - B - T
    e = html.escape
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" font-family="Segoe UI,Arial,sans-serif">',
             f'<rect width="{W}" height="{H}" fill="#0f1420"/><text x="{L}" y="26" fill="#e6e9f2" font-size="17" font-weight="600">{e(title[:80])}</text>',
             f'<line x1="{L}" y1="{T + ph}" x2="{L + pw}" y2="{T + ph}" stroke="#56607a"/><line x1="{L}" y1="{T}" x2="{L}" y2="{T + ph}" stroke="#56607a"/>']
    for i in range(5):
        v = vmax * i / 4
        y = T + ph - ph * i / 4
        parts.append(f'<text x="{L - 6}" y="{y + 4:.0f}" fill="#9aa3b8" font-size="11" text-anchor="end">{_fmt(v)}{e(unit)}</text>')
    step = pw / n
    pts = []
    for i, (lab, v) in enumerate(zip(labels, values)):
        x = L + step * i + step / 2
        h = ph * max(v, 0) / vmax
        if kind == "bar":
            parts.append(f'<rect x="{x - step * 0.35:.1f}" y="{T + ph - h:.1f}" width="{step * 0.7:.1f}" height="{h:.1f}" rx="3" fill="#2ec4a6"/>')
        pts.append(f"{x:.1f},{T + ph - h:.1f}")
        if n <= 16 or i % max(1, n // 12) == 0:
            parts.append(f'<text x="{x:.1f}" y="{T + ph + 16}" fill="#c0c6d6" font-size="10" text-anchor="end" transform="rotate(-30 {x:.1f} {T + ph + 16})">{e(lab)}</text>')
    if kind == "line":
        parts.append(f'<polyline fill="none" stroke="#8a6bff" stroke-width="2.5" points="{" ".join(pts)}"/>')
    parts.append(f'<text x="{W - 10}" y="{H - 8}" fill="#56607a" font-size="10" text-anchor="end">AIO Hub · JUJUMAN</text></svg>')
    name = os.path.basename(path) if path else stamp("chart", "svg")
    with open(os.path.join(out_dir("images"), name), "w", encoding="utf-8") as f:
        f.write("".join(parts))
    return name


def _fmt(v):
    a = abs(v)
    return f"{v / 1e6:.1f}M" if a >= 1e6 else f"{v / 1e3:.1f}k" if a >= 1e4 else f"{v:.0f}" if a >= 10 else f"{v:.2f}"


def save_text(prefix, ext, text):
    name = stamp(prefix, ext)
    with open(os.path.join(out_dir("files"), name), "w", encoding="utf-8") as f:
        f.write(text)
    return name
