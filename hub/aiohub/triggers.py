"""Scheduler event triggers: "tell me when EURUSD goes above 1.10", "alert me if GBPUSD RSI falls below 30",
"let me know if USDJPY moves more than 0.8% in an hour", "watch https://shop.example/item and tell me when it says in stock".
A trigger is a scheduler job of kind "watch": it is polled every few minutes (no language model, no RAM cost), and when the condition
is true you get the usual notification (+ voice if asked, + the phone). By default it fires once, then switches itself off; "keep
watching" / "every time" makes it repeat with a cooldown. Market data is the same free (slightly delayed) feed the forex agent uses.
Alerts only NOTIFY. They never trade."""
import json, os, re, time, urllib.request

from . import config, guard

INTENT = re.compile(r"\b(?:alert|notify|tell|warn|ping|let|message|inform)\s+me(?:\s+know)?\s*,?\s*(?:when|if|once|as soon as|the moment)\b|"
                    r"\bwatch\b.{0,120}\b(?:and|then)\s+(?:alert|notify|tell|ping|let)\s+me\b|\b(?:price|rsi|rate)\s+alert\b|"
                    r"\bset\s+(?:up\s+)?an?\s+alert\b|\bkeep an eye on\b.{0,80}\b(?:tell|alert|notify|let)\s+me\b", re.I)
UP = r"(?:goes?|gets?|rises?|rise|climbs?|moves?|trades?|rallies|rallied|breaks?|crosses?|is|reaches?|hits?|touch(?:es)?|closes?)?\s*(?:up\s*)?(?:to\s*)?(?:above|over|higher than|greater than|more than|at or above|>=|>)"
DOWN = r"(?:goes?|gets?|falls?|drops?|dips?|slips?|sinks?|moves?|trades?|breaks?|crosses?|is|reaches?|hits?|touch(?:es)?|closes?)?\s*(?:down\s*)?(?:to\s*)?(?:below|under|lower than|less than|at or below|<=|<)"
NUM = r"(\d+(?:[.,]\d+)?)"
POLL_DEFAULT = {"price": 300, "rsi": 900, "move": 300, "web": 900}
MIN_POLL = 60


class TriggerError(ValueError):
    pass


def is_trigger(text):
    return bool(INTENT.search(text or ""))


def _num(s):
    return float(s.replace(",", "."))


def parse(text):
    """-> {"cond", "poll_s", "repeat", "cooldown_s", "deliver", "name"} or raise TriggerError."""
    from . import forex
    t = re.sub(r"\s+", " ", text.strip())
    low = t.lower()
    bad = guard.screen(t)
    if bad:
        raise TriggerError(guard.refusal(bad))
    deliver = ["notify"] + (["voice"] if re.search(r"\b(by voice|out loud|aloud|speak|say it|voice)\b", low) else [])
    repeat = bool(re.search(r"\b(every time|each time|keep (watching|alerting|telling)|always|whenever|repeatedly|again and again)\b", low))
    poll = None
    m = re.search(r"\b(?:check|poll|look)(?:ing)?\s+every\s+(\d+)\s*(second|sec|minute|min|hour|hr)s?\b|\bevery\s+(\d+)\s*(minute|min|hour|hr)s?\b", low)
    if m:
        n, u = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        poll = int(n) * (3600 if u.startswith(("hour", "hr")) else 60 if u.startswith("min") else 1)
    cond = None
    url = re.search(r"https?://[^\s\"'<>)]+", t)
    pair = forex.find_pair(t)
    rsi_m = re.search(r"\brsi\b", low)
    if url and not pair:
        txt = re.search(r"(?:says?|contains?|mentions?|shows?|has|include[sd]?|reads?)\s+[\"“'‘]([^\"”'’]{2,80})[\"”'’]", t, re.I) or \
              re.search(r"(?:says?|contains?|mentions?|shows?)\s+([A-Za-z0-9 \-]{2,40}?)(?:\s+(?:and|then|,)|[.!?]|$)", t, re.I)
        if txt:
            cond = {"kind": "web", "url": url.group(0).rstrip(".,;"), "contains": txt.group(1).strip()}
        elif re.search(r"\b(chang(?:es|ed)|update[sd]?|new)\b", low):
            cond = {"kind": "web", "url": url.group(0).rstrip(".,;"), "changes": True}
        else:
            raise TriggerError("What should I look for on that page? e.g. \"watch https://… and tell me when it says 'in stock'\", or \"…when it changes\".")
    elif pair and rsi_m:
        mm = re.search(r"\b(below|under|lower than|less than|falls? to|drops? to|<)\s*" + NUM, low)
        mu = re.search(r"\b(above|over|higher than|greater than|rises? to|climbs? to|>)\s*" + NUM, low)
        tf = "1h"
        if re.search(r"\b(15m|15[- ]?min\w*)\b", low):
            tf = "15m"
        elif re.search(r"\b(daily|1d|1[- ]?day)\b", low):
            tf = "1d"
        mm = re.search(r"\b(below|under|lower than|less than|falls? to|drops? to|<)\s*" + NUM, low)
        mu = re.search(r"\b(above|over|higher than|greater than|rises? to|climbs? to|>)\s*" + NUM, low)
        if mm and not (mu and mu.start() < mm.start()):
            cond = {"kind": "rsi", "pair": pair, "tf": tf, "op": "<=", "value": _num(mm.group(2))}
        elif mu:
            cond = {"kind": "rsi", "pair": pair, "tf": tf, "op": ">=", "value": _num(mu.group(2))}
        else:
            raise TriggerError("Which RSI level? e.g. \"alert me when EURUSD RSI falls below 30\".")
        if not 0 < cond["value"] < 100:
            raise TriggerError("RSI is between 0 and 100.")
    elif pair and re.search(r"\b(move|moves|moved|swing|swings|change|changes|jump|jumps|drop|drops|fall|falls|spike|spikes)\b.{0,30}\b(?:more than|by|over|at least|beyond)\b.{0,10}" + NUM + r"\s*(%|percent|pips?)", low):
        mm = re.search(NUM + r"\s*(%|percent|pips?)", low)
        win = 3600
        mw = re.search(r"\bin\s+(?:an?|(\d+))\s*(hour|hr|minute|min|day)s?\b|\b(today|this hour)\b", low)
        if mw:
            if mw.group(3) == "today":
                win = 86400
            elif mw.group(2):
                n = int(mw.group(1) or 1)
                win = n * {"hour": 3600, "hr": 3600, "minute": 60, "min": 60, "day": 86400}[mw.group(2)]
        unit = "pct" if mm.group(2) in ("%", "percent") else "pips"
        cond = {"kind": "move", "pair": pair, "amount": _num(mm.group(1)), "unit": unit, "window_s": max(900, min(win, 86400))}
    elif pair:
        up = re.search(r"(?:" + UP + r")\s*" + NUM, low)
        down = re.search(r"(?:" + DOWN + r")\s*" + NUM, low)
        touch = re.search(r"\b(?:reach(?:es)?|hits?|touch(?:es)?|cross(?:es)?|at)\s*" + NUM, low)
        if up and (not down or up.start() < down.start()):
            cond = {"kind": "price", "pair": pair, "op": ">=", "value": _num(up.group(1))}
        elif down:
            cond = {"kind": "price", "pair": pair, "op": "<=", "value": _num(down.group(1))}
        elif touch:
            cond = {"kind": "price", "pair": pair, "op": "cross", "value": _num(touch.group(1))}
        else:
            raise TriggerError("At what price? e.g. \"tell me when EURUSD goes above 1.0950\" or \"…when GBPUSD drops below 1.25\".")
        v = cond["value"]
        if not (0.001 < v < 100000):
            raise TriggerError("That price doesn't look right.")
    if not cond:
        raise TriggerError("I can watch a forex price (\"tell me when EURUSD goes above 1.10\"), an RSI level, a big move, or a web page "
                           "(\"watch https://… and tell me when it says 'in stock'\").")
    kind = cond["kind"]
    poll = max(MIN_POLL, poll or POLL_DEFAULT[kind])
    return {"cond": cond, "poll_s": poll, "repeat": repeat, "cooldown_s": 3600 if repeat else 0, "deliver": deliver, "name": describe_cond(cond)[:48]}


def describe_cond(c):
    k = c["kind"]
    if k == "price":
        return f"{c['pair']} price {'crosses' if c['op'] == 'cross' else '≥' if c['op'] == '>=' else '≤'} {c['value']:g}"
    if k == "rsi":
        return f"{c['pair']} RSI({c['tf']}) {'≥' if c['op'] == '>=' else '≤'} {c['value']:g}"
    if k == "move":
        return f"{c['pair']} moves ≥ {c['amount']:g}{'%' if c['unit'] == 'pct' else ' pips'} within {c['window_s'] // 3600 or c['window_s'] // 60}{'h' if c['window_s'] >= 3600 else 'min'}"
    if k == "web":
        return f"page {re.sub(r'^https?://', '', c['url'])[:40]} " + (f"says “{c['contains']}”" if c.get("contains") else "changes")
    return k


# ------------------------------------------------------------------ evaluation
def _fetch(pair, interval, bars):
    from . import forex
    return forex.candles(pair, interval, bars)[0]


FETCH = _fetch                                    # tests replace these two


def _http_text(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 AIO-Hub-watch"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read(600_000).decode("utf-8", "replace")


HTTP = _http_text


def evaluate(cond, state):
    """-> (fired, message, reading, new_state). Raises on data problems."""
    from . import forex
    k = cond["kind"]
    state = dict(state or {})
    if k in ("price", "rsi", "move"):
        pair = cond["pair"]
        if k == "price":
            cs = FETCH(pair, "1h", 30)
            px = cs[-1]["c"]
            v, op = cond["value"], cond["op"]
            if op == "cross":
                side = px >= v
                prev = state.get("side")
                state["side"] = side
                fired = prev is not None and prev != side
            else:
                fired = px >= v if op == ">=" else px <= v
            return fired, f"{pair} is {forex.fmt(pair, px)} ({'crossed' if op == 'cross' else 'above' if op == '>=' else 'below'} your level {v:g}).", f"{forex.fmt(pair, px)}", state
        if k == "rsi":
            cs = FETCH(pair, cond["tf"], 120)
            r = [x for x in forex.rsi([c["c"] for c in cs], 14) if x is not None][-1]
            fired = r >= cond["value"] if cond["op"] == ">=" else r <= cond["value"]
            return fired, f"{pair} RSI({cond['tf']}) is {r:.1f} ({'above' if cond['op'] == '>=' else 'below'} {cond['value']:g}).", f"RSI {r:.1f}", state
        cs = FETCH(pair, "1h", 120 if cond["window_s"] > 86400 else 60)
        n = max(1, cond["window_s"] // 3600)
        win = cs[-(n + 1):]
        hi, lo, last, first = max(c["h"] for c in win), min(c["l"] for c in win), win[-1]["c"], win[0]["o"]
        span = hi - lo
        if cond["unit"] == "pct":
            amt = span / first * 100
        else:
            amt = span / forex.pip_size(pair)
        fired = amt >= cond["amount"]
        return fired, f"{pair} moved {amt:.2f}{'%' if cond['unit'] == 'pct' else ' pips'} in the last {n}h (range {forex.fmt(pair, lo)} – {forex.fmt(pair, hi)}).", f"{amt:.2f}", state
    if k == "web":
        html = HTTP(cond["url"])
        text = re.sub(r"(?s)<(script|style)[^>]*>.*?</\1>", " ", html)
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"\s+", " ", text)
        if cond.get("contains"):
            fired = cond["contains"].lower() in text.lower()
            return fired, f"The page now contains “{cond['contains']}”: {cond['url']}", "found" if fired else "not yet", state
        import hashlib
        h = hashlib.sha256(text.encode()).hexdigest()
        prev = state.get("hash")
        state["hash"] = h
        return (prev is not None and prev != h), f"The page changed: {cond['url']}", "changed" if prev and prev != h else "same", state
    raise TriggerError("unknown trigger")


def check(cfg, job, now_ts=None):
    """Poll one watch job. Returns (text_to_deliver_or_None, status, reading, new_state, disable)."""
    spec = job["spec"]
    now_ts = now_ts or time.time()
    st = job.get("state") or {}
    try:
        fired, msg, reading, st2 = evaluate(spec["cond"], st)
    except Exception as e:
        errs = int(st.get("errors", 0)) + 1
        st2 = {**st, "errors": errs}
        note = None
        if errs == 12:
            note = f"I can't read the data for “{job['name']}” (last error: {config.redact(str(e))[:120]}). I'll keep trying quietly."
        return note, "error: " + config.redact(str(e))[:100], "", st2, False
    st2["errors"] = 0
    if fired and spec.get("cooldown_s") and now_ts - float(st.get("last_fired", 0)) < spec["cooldown_s"]:
        return None, "watching (cooling down)", reading, st2, False
    if fired:
        st2["last_fired"] = now_ts
        return msg, "fired", reading, st2, not spec.get("repeat")
    return None, "watching", reading, st2, False
