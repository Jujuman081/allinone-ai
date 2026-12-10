"""Self-learning skills. After a successful multi-step task the hub offers to save the steps as a reusable skill
(a Markdown file in data/skills/, loaded by the same skills library as the built-in ones). The router reuses a saved
skill when a later request is close enough to the one it was learned from. Only the *shape* of the steps is stored:
tool names and arguments with secrets removed, never their outputs."""
import json, os, re
from . import config, store

STOP = set("the and for you your with that this from please can could would will just now then also into onto about what when where which "
           "how have has had its are was were been being not but all any one get got use using make made want need let lets".split())


def _words(t):
    return {w for w in re.findall(r"[a-z0-9]{3,}", (t or "").lower()) if w not in STOP}


def slug(text):
    w = [x for x in re.findall(r"[a-z0-9]+", (text or "").lower()) if x not in STOP][:4]
    return "-".join(w) or "learned-skill"


def _arg(v, n=160):
    s = config.redact(str(v)).replace("\n", " ")
    return s if len(s) <= n else s[:n] + "…"


def offer(cfg, task, result):
    """Return a skill offer dict for a successful multi-step result, else None."""
    if not (cfg.get("skills", {}).get("learn", True)):
        return None
    if result.get("via") in ("error", "guard") or result.get("confirm"):
        return None
    steps = result.get("steps") or []
    chain = result.get("chain") or []
    if len(steps) < 2 and len(chain) < 2:
        return None
    if any(str(s.get("result", "")).startswith(("ERROR", "refused", "Error")) for s in steps[-1:]):
        return None
    lines = []
    for n, s in enumerate(steps, 1):
        a = s.get("args") or {}
        lines.append(f"{n}. {s.get('tool')}(" + ", ".join(f"{k}={_arg(v, 100)!r}" for k, v in a.items() if k != "content") + ")")
    for n, c in enumerate(chain, len(lines) + 1):
        lines.append(f"{n}. {c['engine']}: {_arg(c['task'], 140)}")
    eng = result.get("engine") if result.get("engine") not in (None, "guard") else "auto"
    if chain:
        eng = "auto"
    body = (f"This worked before for: \"{_arg(task, 200)}\".\nRepeat the same approach, adapting paths, names and values to the new request:\n" +
            "\n".join(lines) + "\nCheck each step's result before moving on. Ask before anything destructive.")
    return {"name": slug(task), "description": f"Learned from: {_arg(task, 90)}", "engine": eng, "triggers": " ".join(sorted(_words(task))[:14]),
            "body": body, "steps": len(lines)}


def _dir():
    return config.data_dir("skills")


def save(name, description, engine, body, triggers=""):
    name = slug(name) if not re.fullmatch(r"[a-z0-9][a-z0-9\-]{0,40}", name or "") else name
    desc = re.sub(r"\s+", " ", description or "")[:160]
    path = os.path.join(_dir(), name + ".md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"---\nname: {name}\ndescription: {desc}\nengine: {engine or 'auto'}\ntriggers: {triggers}\nlearned: true\n---\n{config.redact(body)}\n")
    return name


def delete(name):
    if not re.fullmatch(r"[a-z0-9][a-z0-9\-]{0,40}", name or ""):
        return False
    try:
        os.remove(os.path.join(_dir(), name + ".md"))
        return True
    except OSError:
        return False


def match(cfg, task, min_shared=3, min_ratio=0.45):
    """The learned skill whose trigger words best overlap the request, or None. Built-in skills are never auto-applied."""
    if not cfg.get("skills", {}).get("reuse", True):
        return None
    tw = _words(task)
    best, best_s = None, 0.0
    for s in store.list_skills():
        if not s.get("user"):
            continue
        trig = s.get("triggers") or ""
        sw = set(trig.split())
        if not sw:
            continue
        shared = len(tw & sw)
        ratio = shared / max(1, min(len(sw), len(tw)))
        if shared >= min_shared and ratio >= min_ratio and ratio > best_s:
            best, best_s = s, ratio
    return best
