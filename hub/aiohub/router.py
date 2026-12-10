"""Pick an engine for a task. Fast keyword scoring first; when the result is ambiguous the brain model is asked
to classify (router.llm = ambiguous), so the brain stays the router while simple cases cost no model call."""
import re
from . import llm

RULES = {
    "research": [r"https?://", r"\b(search|look ?up|google|research|find (out|info|sources)|latest|news|today'?s?|"
                 r"this week|current(ly)?|price of|exchange rate|who (is|was|won)|what happened|sources?|cite|"
                 r"summari[sz]e (this|the) (page|article|link|site|url)|compare (prices|reviews)|reviews? of|"
                 r"release date|weather)\b"],
    "tools": [r"\b(run|execute|shell|terminal|command line|bash|powershell|cmd)\b", r"\b(file|files|folder|directory|"
              r"dir|path|csv|json|txt|pdf|zip)\b", r"\b(write|create|make|save|edit|rename|delete|list|read|open)\b.{0,30}"
              r"\b(file|folder|script|program|directory)\b", r"\b(python|javascript|node|script|code|debug|compile|"
              r"pip|npm|install)\b", r"```"],
    "reasoning": [r"\b(prove|proof|solve|equation|calculate|compute|math|logic|puzzle|riddle|step[- ]by[- ]step|"
                  r"reason (it )?out|think (hard|carefully)|probability|optimi[sz]e|derive|algorithm complexity|"
                  r"how many|which is (bigger|larger|better)|pros and cons|trade-?offs?|plan (a|my|the)|strategy)\b",
                  r"\d+\s*[\+\-\*/\^x×÷]\s*\d+", r"\b(if|then).{0,40}\b(then|must|therefore)\b"],
}
_C = {e: [re.compile(r, re.I) for r in rs] for e, rs in RULES.items()}
ENGINE_HELP = {
    "brain": "general chat, writing, planning, memory, anything conversational",
    "research": "needs fresh facts from the web: search, read pages, news, prices, citations",
    "tools": "needs to touch files, run shell commands or code on this computer",
    "reasoning": "hard maths, logic, proofs, multi-step analysis, careful decisions",
}


def score(text):
    return {e: sum(1 for rx in rxs if rx.search(text or "")) for e, rxs in _C.items()}


def classify_llm(cfg, text):
    prompt = ("You are a router. Pick ONE engine for the user's task and answer with just its name.\n" +
              "\n".join(f"- {e}: {h}" for e, h in ENGINE_HELP.items()) + f"\n\nTask: {text[:1500]}\nEngine:")
    r = llm.complete(cfg, "brain", [{"role": "user", "content": prompt}], max_tokens=8)
    m = re.search(r"\b(brain|research|tools|reasoning)\b", r["text"].lower())
    return m.group(1) if m else "brain"


def route(cfg, text, use_llm=None):
    """Return (engine, reason)."""
    s = score(text)
    best = max(s, key=s.get)
    top = s[best]
    tied = [e for e, v in s.items() if v == top]
    mode = use_llm if use_llm is not None else cfg.get("router", {}).get("llm", "ambiguous")
    if mode == "always" or (mode == "ambiguous" and top > 0 and len(tied) > 1):
        try:
            return classify_llm(cfg, text), "brain-router (model)"
        except llm.LLMError:
            pass
    if top == 0:
        return "brain", "default"
    if len(tied) > 1:  # deterministic tie-break: tools > research > reasoning
        for e in ("tools", "research", "reasoning"):
            if e in tied:
                return e, f"rules tie {tied}"
    return best, f"rules {s}"
