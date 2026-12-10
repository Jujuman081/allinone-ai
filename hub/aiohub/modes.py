"""Thinking modes. light = quick (small fast model or the main model with thinking off, short, streamed);
deep = careful (thinking on / reasoning model / API model when hybrid + key). `auto` picks per task."""
import re

DEEP_TRIGGER = re.compile(r"\b(think (deeply|hard|carefully|it through|about this carefully)|deep(ly)? (think|mode|dive|analysis)|"
                          r"take your time|in[- ]depth|thoroughly|reason (it )?out|be thorough)\b", re.I)
LIGHT_TRIGGER = re.compile(r"\b(quick(ly)?|briefly|short answer|in one (line|sentence)|tl;?dr|just tell me|one word)\b", re.I)
HARD = re.compile(r"\b(prove|proof|derive|step[- ]by[- ]step|calculate|solve|optimi[sz]e|algorithm|complexity|debug|traceback|stack ?trace|"
                  r"refactor|architecture|design (a|an|the)|compare|analy[sz]e|analysis|trade-?offs?|why (does|is|do|would)|explain why|"
                  r"detailed|comprehensive|research|essay|report|strategy|plan (a|my|the)|evaluate|critique|review (this|my|the)|"
                  r"implement|write a (program|class|function|script|module)|probability|equation|theorem|logic puzzle)\b", re.I)
# engines that are always deep / always light
ALWAYS_DEEP = {"reasoning"}
ALWAYS_LIGHT = {"voice", "image"}
BROWSE_LIGHT = True        # browsing loops use the small fast model unless the user picks Deep


def complexity(task):
    """0 = trivial chat ... 3+ = clearly hard."""
    t = task or ""
    words = len(t.split())
    s = len(HARD.findall(t))
    s += 1 if words > 40 else 0
    s += 1 if words > 90 else 0
    s += 1 if "```" in t else 0
    s += 1 if t.count("?") > 1 else 0
    return s


def resolve(cfg, engine, task, requested=None, source="text"):
    """Return (mode, reason). requested: light | deep | auto | None (config default)."""
    th = cfg.get("thinking", {})
    req = (requested or th.get("default", "auto") or "auto").lower()
    if engine in ("scheduler", "screen"):
        return "light", f"{engine} is quick"
    if engine == "translator":
        return ("light", "chosen by user") if req == "light" else ("deep", "translation uses the full model (no thinking mode)")
    if engine in ALWAYS_LIGHT:
        return "light", f"{engine} is always light"
    if req in ("light", "deep"):
        return req, "chosen by user"
    if DEEP_TRIGGER.search(task or ""):
        return "deep", "asked to think deeply"
    if engine in ALWAYS_DEEP:
        return "deep", "reasoning engine"
    c = complexity(task)
    if LIGHT_TRIGGER.search(task or "") and c < 3:
        return "light", "asked for a quick answer"
    if source == "voice" and th.get("voice_default", "light") == "light":
        return ("deep", f"hard question by voice (score {c})") if c >= 3 else ("light", "voice defaults to light")
    if engine == "browser":
        return "light", "browser steps use the fast model (pick Deep for the 8B model)"
    if engine == "coding":
        return ("deep", f"coding task (score {c})") if c >= 1 or len((task or "").split()) > 25 or re.search(r"\b(fix|bug|error|fail\w*|exception|crash\w*|wrong)\b", task or "", re.I) else ("light", "simple coding question")
    if engine == "research":
        return ("deep", f"complex research (score {c})") if c >= 2 or len((task or "").split()) > 25 else ("light", "simple lookup")
    return ("deep", f"complex task (score {c})") if c >= 2 else ("light", f"simple task (score {c})")
