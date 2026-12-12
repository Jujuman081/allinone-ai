"""Team mode: the planner. In Auto, a request that clearly needs several agents ("research EURUSD news, analyse the chart and
tell me the summary by voice") is split into ordered steps; engines.run_team executes them, passing each step's result to the
next, then a reviewer pass writes the final answer. The planner is deterministic (instant, no model call); an explicit Team
request that the rules can't split falls back to a model-written plan.
Stages: gather (research, browser, documents, vision) -> process (coding, tools, forex, reasoning) -> render (image, video) -> edit (editor) -> voice.
Files made by one step (images, videos, audio, edits) are handed to the steps that depend on it (engines.step_files)."""
import json, os, re
from . import llm, router

STAGE = {"email": 0, "meeting": 0, "scan": 0, "crypto": 0, "data": 1, "budget": 1, "social": 2.6, "music": 2, "research": 0, "browser": 0, "documents": 0, "vision": 0, "screen": 0, "translator": 1, "coding": 1, "tools": 1, "forex": 1, "reasoning": 1, "brain": 1, "image": 2, "video": 2, "editor": 2.5, "voice": 3}
SEQ_CUE = re.compile(r"\b(then|and then|after that|afterwards|next|finally|once (you|that)'?s? done)\b|"
                     r"(,|;|\band\b)\s*(then\s+)?(also\s+)?(analy[sz]e|tell|show|give|read|speak|say|send|summari[sz]e|write|draft|save|translate|"
                     r"explain|compare|plot|chart|email|check|make|create|find|search|look|open|run|fix|report|brief)\b", re.I)
VOICE_OUT = re.compile(r"\b(by|in|with|using|via) (a )?(voice|speech|audio)\b|\bout ?loud\b|\baloud\b|"
                       r"\b(speak|say|read) (it|them|that|this|the (summary|result|answer|report|news|findings))( to me)?\b|\bvoice (summary|reply|answer|note|message)\b", re.I)
TEAM_WORDS = re.compile(r"\b(team mode|use (the )?team|break (this|it) (down|into)|plan (and|then) (do|execute|run)|multi[- ]step job|end[- ]to[- ]end)\b", re.I)
CLAUSE_SPLIT = re.compile(r"\s*(?:[,;]|\band then\b|\bthen\b|\bafter that\b|\bfinally\b|\band\b)\s*", re.I)


def _clauses(task):
    parts = [p.strip() for p in CLAUSE_SPLIT.split(task or "") if p and p.strip()]
    return parts or [task]


def plan(cfg, task, allowed, has_image=False):
    """Deterministic plan: list of {"engine", "task"} or [] when one engine is enough."""
    t = task or ""
    voice_out = bool(VOICE_OUT.search(t))
    if has_image or len(t) < 25:
        return []
    clauses = _clauses(t)
    hits = {}                                         # engine -> list of clause indexes (first = earliest)
    for i, c in enumerate(clauses):
        sc = router.score(c)
        for e, v in sc.items():
            if v > 0 and e in allowed and e not in ("voice", "scheduler"):
                hits.setdefault(e, []).append(i)
    # drop weak generic matches when a clause is clearly about one thing: keep engines with a rule score >= 1
    engines = sorted(hits, key=lambda e: (STAGE.get(e, 1), hits[e][0]))
    if "reasoning" in engines and len(engines) > 1:    # "analyse/compare" words alone must not drag in the reasoning engine
        engines.remove("reasoning")
    if "tools" in engines and len(engines) > 1 and "file" not in t.lower() and not re.search(r"\b(run|execute|shell|command)\b", t, re.I):
        engines.remove("tools")
    if "vision" in engines and len(engines) > 1 and not re.search(r"\b(image|picture|photo|screenshot|screen|diagram|receipt)\b", t, re.I):
        engines.remove("vision")
    if "translator" in engines and len(engines) > 1 and (re.search(r"[\"“”]", t) or re.search(r"\btranslate\b[^:]{0,60}:", t, re.I)):
        engines = ["translator"]                        # the quoted/colon text is the thing to translate, not a job to run
    n = len(engines) + (1 if voice_out and "voice" in allowed else 0)
    cue = bool(SEQ_CUE.search(t)) or voice_out
    if n < 2 or not cue:
        return []
    owned, steps = set(), []
    for e in engines:                                  # a clause already used by an earlier stage is not repeated by a later one
        mine = [i for i in hits[e] if i not in owned] or hits[e]
        if STAGE.get(e, 1) == 0:
            owned.update(mine)
        task_e = " ".join(dict.fromkeys(clauses[i] for i in mine))
        if e == "translator" and (re.search(r"[\"“”]", t) or ":" in t):
            task_e = t                                 # the text to translate may sit in another clause
        steps.append({"engine": e, "task": task_e})
    if voice_out and "voice" in allowed:
        steps.append({"engine": "voice", "task": ""})   # speaks the reviewer's final summary
    return steps


def should_plan(cfg, task, allowed, has_image=False):
    if not cfg.get("team", {}).get("auto", True) or "team" not in allowed:
        return []
    return plan(cfg, task, [e for e in allowed if e != "team"], has_image)


HEAVY = {"vision", "image", "voice", "music", "scan"}                  # big models: never two at once
MAX_STEPS = 6
WANTS_PLAN_MIN = 90


def ram_free_gb():
    """Free RAM in GB, or None when unknown."""
    try:
        if os.name == "nt":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("tot", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                            ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong), ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("ae", ctypes.c_ulonglong)]
            m = MS()
            m.l = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.avail / 2**30
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable"):
                    return int(line.split()[1]) / 2**20
    except Exception:
        return None
    return None


def effective_cap(cfg, cap, free_gb="probe"):
    """Parallel steps allowed right now: the configured cap, cut to 1 when free RAM is low (each local model needs ~5 GB)."""
    if cap <= 1:
        return 1
    free = ram_free_gb() if free_gb == "probe" else free_gb
    if free is not None and free < 6.0 and cfg.get("profile") != "api":
        return 1
    return cap


def ensure_deps(steps):
    """Give every step an id and an 'after' list. Plans without dependencies (rule planner) depend on all earlier-stage steps."""
    for k, st in enumerate(steps):
        st.setdefault("id", f"s{k + 1}")
    if all("after" in st for st in steps):
        have = {st["id"] for st in steps}
        for st in steps:
            st["after"] = [a for a in st["after"] if a in have and a != st["id"]]       # e.g. a step that waited for the (separate) voice step
        return steps
    for st in steps:
        stage = STAGE.get(st["engine"], 1)
        st["after"] = [o["id"] for o in steps if o is not st and STAGE.get(o["engine"], 1) < stage]
    return steps


def normalize(raw, allowed, task=""):
    """Validate a model-written plan into [{id, engine, task, after}] (max 6, known agents, real dependencies, no cycles)."""
    out, ids = [], set()
    for k, d in enumerate(raw if isinstance(raw, list) else []):
        if not isinstance(d, dict) or d.get("engine") not in allowed or d.get("engine") in ("team", "scheduler"):
            continue
        sid = re.sub(r"[^A-Za-z0-9_]", "", str(d.get("id") or f"s{k + 1}"))[:12] or f"s{k + 1}"
        if sid in ids:
            sid = f"s{k + 1}x"
        ids.add(sid)
        after = d.get("after")
        out.append({"id": sid, "engine": d["engine"], "task": str(d.get("task") or task)[:600], "after": after if isinstance(after, list) else None})
        if len(out) >= MAX_STEPS:
            break
    if not out:
        return []
    for st in out:
        if st["after"] is not None:
            st["after"] = [a for a in dict.fromkeys(str(x) for x in st["after"]) if a in ids and a != st["id"]]
    # cycle check (Kahn); a cyclic plan falls back to stage order
    deps = {st["id"]: set(st["after"] or []) for st in out}
    left = dict(deps)
    while left:
        free = [k for k, v in left.items() if not (v & set(left))]
        if not free:
            for st in out:
                st["after"] = None
            break
        for k in free:
            left.pop(k)
    if any(st["after"] is None for st in out):
        for st in out:
            st.pop("after")
        ensure_deps(out)
    return out


def wants_model_plan(cfg, task, allowed):
    """Auto mode: spend one model call on planning only for long, clearly multi-part requests the rules couldn't split."""
    mode = cfg.get("team", {}).get("planner", "auto")
    if mode == "rules" or "team" not in allowed or not cfg.get("team", {}).get("auto", True):
        return False
    if mode == "model":
        return len(task or "") >= 40
    t = task or ""
    return len(t) >= WANTS_PLAN_MIN and bool(SEQ_CUE.search(t)) and len(_clauses(t)) >= 3


LLM_PLAN_PROMPT = ("You are the planner of a multi-agent assistant. Split the user's job into 2-%d steps and say which steps must finish first. Available agents:\n%s\n"
                   "Reply with only JSON: [{\"id\":\"a\",\"engine\":\"research\",\"task\":\"...\",\"after\":[]}, {\"id\":\"b\",\"engine\":\"forex\",\"task\":\"...\",\"after\":[]}, "
                   "{\"id\":\"c\",\"engine\":\"coding\",\"task\":\"...\",\"after\":[\"a\",\"b\"]}]. Each task must be self-contained. 'after' lists the ids whose results this step needs; "
                   "steps that don't need each other have empty 'after' and run in parallel. Put gathering first (research/browser/documents), processing next, speaking/drawing last.\n\nJob: %s")


def llm_plan(cfg, task, allowed):
    allowed = [e for e in allowed if e not in ("team", "scheduler")]
    help_ = "\n".join(f"- {e}: {router.ENGINE_HELP[e]}" for e in allowed)
    try:
        r = llm.complete(cfg, "brain", [{"role": "user", "content": LLM_PLAN_PROMPT % (MAX_STEPS, help_, task[:1500])}], max_tokens=600, mode="light")
        m = re.search(r"\[.*\]", r["text"], re.S)
        return normalize(json.loads(m.group(0)) if m else [], allowed, task)
    except (llm.LLMError, ValueError, KeyError, TypeError):
        return []
