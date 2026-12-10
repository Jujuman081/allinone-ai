"""Team mode: the planner. In Auto, a request that clearly needs several agents ("research EURUSD news, analyse the chart and
tell me the summary by voice") is split into ordered steps; engines.run_team executes them, passing each step's result to the
next, then a reviewer pass writes the final answer. The planner is deterministic (instant, no model call); an explicit Team
request that the rules can't split falls back to a model-written plan.
Stages: gather (research, browser, documents, vision) -> process (coding, tools, forex, reasoning) -> render (image, voice)."""
import json, re
from . import llm, router

STAGE = {"research": 0, "browser": 0, "documents": 0, "vision": 0, "screen": 0, "translator": 1, "coding": 1, "tools": 1, "forex": 1, "reasoning": 1, "brain": 1, "image": 2, "voice": 3}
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


LLM_PLAN_PROMPT = ("You are the planner of a multi-agent assistant. Split the user's job into 2-5 ordered steps. Available agents:\n%s\n"
                   "Reply with only JSON: [{\"engine\":\"research\",\"task\":\"...\"}, ...]. Each task must be self-contained. "
                   "Put gathering first (research/browser/documents), processing next, speaking/drawing last.\n\nJob: %s")


def llm_plan(cfg, task, allowed):
    allowed = [e for e in allowed if e not in ("team",)]
    help_ = "\n".join(f"- {e}: {router.ENGINE_HELP[e]}" for e in allowed)
    try:
        r = llm.complete(cfg, "brain", [{"role": "user", "content": LLM_PLAN_PROMPT % (help_, task[:1500])}], max_tokens=500, mode="light")
        m = re.search(r"\[.*\]", r["text"], re.S)
        steps = [{"engine": d["engine"], "task": str(d.get("task", task))[:600]} for d in (json.loads(m.group(0)) if m else [])
                 if isinstance(d, dict) and d.get("engine") in allowed][:5]
        return steps
    except (llm.LLMError, ValueError, KeyError, TypeError):
        return []
