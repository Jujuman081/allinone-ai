"""Scheduler / automations in plain English. "Remind me to stretch every hour", "every morning at 7 research Lagos news and read it by voice",
"tomorrow at 6pm check EURUSD and tell me", "in 20 minutes tell me to call mum". Jobs live in data/schedules/jobs.json and run while
the hub is running (the launcher can be closed). Delivery: a notification (launcher bell + toast, OS notification, phone companion)
and/or voice (Piper reads it; it also plays on this PC's speakers when play_on_server is on).
Safety: a scheduled job runs unattended, so it may only use read-only agents (scheduler.allowed_engines: no shell/tools, no browser,
no screen, no image maker) and never has Full PC access. Times are the PC's local time. The LLM is never needed to parse a schedule."""
import copy, datetime as dt, json, os, re, shutil, subprocess, sys, threading, time
from . import config, guard

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DAY_RE = r"(mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)"
PERIOD = {"morning": (8, 0), "afternoon": (14, 0), "evening": (18, 0), "night": (21, 0), "noon": (12, 0), "midday": (12, 0), "midnight": (0, 0)}
UNIT_S = {"second": 1, "sec": 1, "minute": 60, "min": 60, "hour": 3600, "hr": 3600, "day": 86400, "week": 604800}
_LOCK = threading.RLock()
_STATE = {"thread": None, "stop": threading.Event(), "run_lock": None}


class ScheduleError(ValueError):
    pass


def _dir():
    return config.data_dir("schedules")


def _jobs_path():
    return os.path.join(_dir(), "jobs.json")


def _inbox_path():
    return os.path.join(_dir(), "inbox.jsonl")


def load_jobs():
    try:
        with open(_jobs_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def save_jobs(jobs):
    tmp = _jobs_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(jobs, f, indent=1)
    os.replace(tmp, _jobs_path())


def _day_index(word):
    w = word.lower()[:3]
    return next(i for i, d in enumerate(DAYS) if d.startswith(w))


def _hm(m_h, m_m, ap):
    h, mi = int(m_h), int(m_m or 0)
    ap = (ap or "").lower().replace(".", "")
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        raise ScheduleError(f"{m_h}:{m_m or '00'} is not a valid time")
    return h, mi


# ------------------------------------------------------------------ natural-language parser
def parse(text, now=None):
    """Return {"spec", "deliver", "task", "kind", "name", "unsupported"} or raise ScheduleError."""
    now = now or dt.datetime.now()
    t = " " + re.sub(r"\s+", " ", text.strip()) + " "
    low = t.lower()
    cut = []                                              # spans that belong to the schedule/delivery (removed from the task)

    def take(rx, flags=re.I):
        m = re.search(rx, t, flags)
        if m:
            cut.append(m.span())
        return m

    # ---- time of day
    hm, tod_word = None, None
    m = take(r"\b(?:at|@)\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?(?:\s+in the\s+(morning|afternoon|evening|night))?(?![\d:])")
    if m:
        ap = m.group(3) or {"morning": "am", "afternoon": "pm", "evening": "pm", "night": "pm"}.get((m.group(4) or "").lower())
        hm = _hm(m.group(1), m.group(2), ap)
    if not hm:
        m = take(r"\b(\d{1,2}):(\d{2})\s*(am|pm|a\.m\.|p\.m\.)?(?![\d:])") or take(r"\b(\d{1,2})\s*()(am|pm|a\.m\.|p\.m\.)(?![\w])")
        if m:
            hm = _hm(m.group(1), m.group(2), m.group(3))
    if not hm:
        m = take(r"\bat\s+(noon|midday|midnight)\b")
        if m:
            hm = PERIOD[m.group(1).lower()]
    # ---- relative: in 10 minutes
    rel = None
    m = take(r"\bin\s+(\d+|an?|half an?)\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?)\b")
    if m:
        n = m.group(1).lower()
        n = 0.5 if n.startswith("half") else 1 if n in ("a", "an") else int(n)
        rel = int(n * UNIT_S[re.sub(r"s$", "", m.group(2).lower())])
    # ---- recurrence
    spec = None
    m = take(r"\bevery\s+(\d+|other)?\s*(minutes?|mins?|hours?|hrs?)\b") or take(r"\b(hourly)\b")
    if m:
        if m.group(0).strip().lower() == "hourly":
            every = 3600
        else:
            n = 2 if (m.group(1) or "").lower() == "other" else int(m.group(1) or 1)
            every = n * UNIT_S[re.sub(r"s$", "", m.group(2).lower())]
        if every < 60:
            raise ScheduleError("The shortest repeat is every minute.")
        spec = {"type": "interval", "every_s": every, "anchor": now.replace(microsecond=0).isoformat()}
    if not spec:
        m = take(r"\bevery\s+(weekday|weekdays|weekend|weekends)\b") or take(r"\b(on weekdays|on weekends|monday to friday|mon-fri)\b")
        if m:
            g = m.group(1).lower()
            spec = {"type": "weekly", "days": [5, 6] if "weekend" in g else [0, 1, 2, 3, 4], "time": None}
    if not spec:
        m = take(r"\bevery\s+" + DAY_RE + r"(?:\s*(?:,|and|&)\s*" + DAY_RE + r")*\b") or take(r"\bon\s+" + DAY_RE + r"s\b(?=.*?\b(every|each|weekly)\b)|\bweekly on\s+" + DAY_RE + r"\b")
        if m:
            days = sorted({_day_index(d) for d in re.findall(DAY_RE, m.group(0), re.I)})
            spec = {"type": "weekly", "days": days, "time": None}
    if not spec:
        m = take(r"\bevery\s+month\s+on\s+the\s+(\d{1,2})(?:st|nd|rd|th)?\b") or take(r"\bmonthly\s+on\s+the\s+(\d{1,2})(?:st|nd|rd|th)?\b")
        if m:
            spec = {"type": "monthly", "day": min(28, int(m.group(1))), "time": None}
    if not spec:
        m = take(r"\b(?:every|each)\s+(day|morning|afternoon|evening|night)\b") or take(r"\b(daily)\b")
        if m:
            w = m.group(1).lower()
            if w in PERIOD and not hm:
                tod_word = w
            spec = {"type": "daily", "time": None}
    # ---- one-off dates
    day_off = None
    if not spec and rel is None:
        m = take(r"\b(tomorrow|today|tonight|this)\s+(morning|afternoon|evening|night)\b") or take(r"\b(tomorrow|today|tonight)\b")
        if m:
            w = m.group(1).lower()
            day_off = 1 if w == "tomorrow" else 0
            per = (m.group(2) if m.lastindex and m.lastindex >= 2 else None) or ("night" if w == "tonight" else None)
            if per and not hm:
                hm = PERIOD[per.lower()]
        m2 = take(r"\b(?:next|on|this)\s+" + DAY_RE + r"\b")
        if m2 and day_off is None:
            wd = _day_index(re.search(DAY_RE, m2.group(0), re.I).group(0))
            day_off = (wd - now.weekday()) % 7 or 7
        m3 = take(r"\bon\s+(\d{4})-(\d{2})-(\d{2})\b")
        m4 = take(r"\bon\s+(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b") or \
            take(r"\bon\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(\d{1,2})(?:st|nd|rd|th)?\b")
        date = None
        if m3:
            date = dt.date(int(m3.group(1)), int(m3.group(2)), int(m3.group(3)))
        elif m4:
            a, b = m4.group(1), m4.group(2)
            day, mon = (int(a), b) if a.isdigit() else (int(b), a)
            mo = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"].index(mon.lower()[:3]) + 1
            date = dt.date(now.year, mo, day)
            if date < now.date():
                date = dt.date(now.year + 1, mo, day)
        if date is not None:
            day_off = (date - now.date()).days
    # ---- default times
    if spec:
        if spec["type"] in ("daily", "weekly", "monthly"):
            h, mi = hm or (PERIOD.get(tod_word) if tod_word else None) or (9, 0)
            spec["time"] = f"{h:02d}:{mi:02d}"
    elif rel is not None:
        spec = {"type": "once", "at": (now + dt.timedelta(seconds=rel)).replace(microsecond=0).isoformat()}
    elif day_off is not None or hm:
        base = now.date() + dt.timedelta(days=day_off or 0)
        h, mi = hm or (9, 0)
        at = dt.datetime.combine(base, dt.time(h, mi))
        if at <= now and day_off is None:
            at += dt.timedelta(days=1)                      # "at 6pm" said after 6pm means tomorrow
        spec = {"type": "once", "at": at.isoformat()}
    else:
        raise ScheduleError("I couldn't find when. Try e.g. \"every day at 8am\", \"in 20 minutes\", \"tomorrow at 6pm\" or \"every Monday at 9\".")
    # ---- delivery
    deliver = ["notify"]
    unsupported = ""
    if take(r"\b(?:by|with|via|using|in)\s+(?:a\s+)?voice\b|\bout\s*loud\b|\baloud\b|\b(?:speak|say)\s+(?:it|them|that|the\s+\w+)(?:\s+(?:out\s*loud|aloud))?\b|\bread\s+(?:it|them|that)\s+(?:out|to me|aloud)\b|\bvoice\s+(?:note|message|reminder|alert)\b"):
        deliver.append("voice")
    if re.search(r"\b(e-?mail|whatsapp|sms|text me|telegram|call me)\b", low):
        unsupported = "I can't send email, SMS or WhatsApp yet, so this will notify you in the launcher (and by voice if you asked) instead."
        m = take(r"\b(?:and\s+)?(?:e-?mail|whatsapp|sms|text|telegram)\s+(?:it\s+)?(?:to\s+)?me\b|\bcall me\b")
    # ---- the task text
    kind = "task"
    body = t
    for a, b in sorted(cut, reverse=True):
        body = body[:a] + " " + body[b:]
    body = re.sub(r"\s+", " ", body).strip(" ,.;:-")
    if re.match(r"(?i)^(?:please\s+|can you\s+|could you\s+)*(?:set (?:a |up a )?reminder|remind me|reminder|(?:tell|ping|alert|notify) me (?:to|that|about))", body):
        kind = "reminder"
        body = re.sub(r"(?i)^((?:please\s+|can you\s+|could you\s+)*)(?:tell|ping|alert|notify) me (?=to|that|about)", r"\1remind me ", body)
    mm = re.match(r"(?i)^(?:please\s+|can you\s+|could you\s+|i want you to\s+|i'd like you to\s+|hey\s+)*(?:set (?:a |up a )?(?:reminder|schedule|alarm|automation)(?: for me)?(?: to| that| about| for)?|schedule(?: a task)?(?: to)?|automate|remind me(?: to| that| about| of)?|reminder(?: to| that| about)?|"
                  r"(?:and )?(?:then )?)\s*", body)
    if mm:
        body = body[mm.end():]
    body = re.sub(r"(?i)^(?:to|that|about|and|then|,)\s+", "", body).strip(" ,.;:-")
    if "voice" in deliver:
        body = re.sub(r"(?i)\s*(?:,|and|then)?\s*\b(?:read|say|speak)\s+(?:it|them|that|the \w+)(?:\s+(?:out|aloud|to me))?\s*$", "", body).strip(" ,.;:-")
    body = re.sub(r"(?i)(?:\s+(?:and|then))+$", "", body).strip(" ,.;:-")
    if not body:
        raise ScheduleError("What should I " + ("remind you about" if kind == "reminder" else "do then") + "? e.g. \"remind me to drink water every 2 hours\".")
    bad = guard.screen(body)
    if bad:
        raise ScheduleError(guard.refusal(bad))
    if kind == "reminder":
        body = re.sub(r"(?i)\bmy\b", "your", re.sub(r"(?i)\bme\b", "you", body)) if re.search(r"(?i)\bremind me (to|about)", t) is None and False else body
    name = (body[:48] + "…") if len(body) > 48 else body
    return {"spec": spec, "deliver": deliver, "task": body, "kind": kind, "name": name, "unsupported": unsupported}


# ------------------------------------------------------------------ next run
def next_run(spec, after=None):
    after = after or dt.datetime.now()
    ty = spec["type"]
    if ty == "watch":
        return after + dt.timedelta(seconds=int(spec.get("poll_s", 300)))
    if ty == "once":
        at = dt.datetime.fromisoformat(spec["at"])
        return at if at > after else None
    if ty == "interval":
        anchor = dt.datetime.fromisoformat(spec["anchor"])
        every = spec["every_s"]
        if after < anchor:
            return anchor
        k = int((after - anchor).total_seconds() // every) + 1
        return anchor + dt.timedelta(seconds=k * every)
    h, mi = map(int, spec["time"].split(":"))
    for i in range(0, 400):
        d = after.date() + dt.timedelta(days=i)
        at = dt.datetime.combine(d, dt.time(h, mi))
        if at <= after:
            continue
        if ty == "daily" or (ty == "weekly" and d.weekday() in spec["days"]) or (ty == "monthly" and d.day == spec["day"]):
            return at
    return None


def describe(spec):
    ty = spec["type"]
    if ty == "watch":
        from . import triggers
        p = spec.get("poll_s", 300)
        return "watching: " + triggers.describe_cond(spec["cond"]) + f" (checks every {p // 60} min" + (", keeps alerting" if spec.get("repeat") else ", then switches off") + ")"
    if ty == "once":
        return "once, " + dt.datetime.fromisoformat(spec["at"]).strftime("%a %d %b %H:%M")
    if ty == "interval":
        s = spec["every_s"]
        return "every " + (f"{s // 3600} hour(s)" if s % 3600 == 0 else f"{s // 60} minute(s)")
    if ty == "daily":
        return "every day at " + spec["time"]
    if ty == "weekly":
        d = spec["days"]
        names = "weekdays" if d == [0, 1, 2, 3, 4] else "weekends" if d == [5, 6] else ", ".join(DAYS[i].title() for i in d)
        return f"every {names} at {spec['time']}"
    return f"monthly on day {spec['day']} at {spec['time']}"


# ------------------------------------------------------------------ jobs
def add_watch(cfg, text, source="text"):
    from . import triggers
    p = triggers.parse(text)
    jobs = load_jobs()
    if len([j for j in jobs if j.get("enabled")]) >= int(cfg.get("scheduler", {}).get("max_jobs", 50)):
        raise ScheduleError("Too many scheduled jobs; delete some first.")
    if len([j for j in jobs if j.get("enabled") and j["kind"] == "watch"]) >= int(cfg.get("scheduler", {}).get("max_watches", 20)):
        raise ScheduleError("That's a lot of watches already; delete a few first.")
    spec = {"type": "watch", "cond": p["cond"], "poll_s": p["poll_s"], "repeat": p["repeat"], "cooldown_s": p["cooldown_s"]}
    j = {"id": "j" + str(int(time.time() * 1000))[-9:], "name": p["name"], "task": text[:300], "kind": "watch", "spec": spec, "deliver": p["deliver"],
         "enabled": True, "created": time.time(), "next_run": time.time() + 5, "last_run": None, "last_status": "", "last_text": "", "runs": 0, "source": source, "state": {}}
    with _LOCK:
        jobs.append(j)
        save_jobs(jobs)
    return j


def add(cfg, text, now=None, source="text"):
    p = parse(text, now)
    nxt = next_run(p["spec"], now)
    if nxt is None:
        raise ScheduleError("That time has already passed.")
    jobs = load_jobs()
    if len([j for j in jobs if j.get("enabled")]) >= int(cfg.get("scheduler", {}).get("max_jobs", 50)):
        raise ScheduleError("Too many scheduled jobs; delete some first.")
    j = {"id": "j" + str(int(time.time() * 1000))[-9:], "name": p["name"], "task": p["task"], "kind": p["kind"], "spec": p["spec"],
         "deliver": p["deliver"], "enabled": True, "created": time.time(), "next_run": nxt.timestamp(), "last_run": None, "last_status": "",
         "last_text": "", "runs": 0, "source": source}
    with _LOCK:
        jobs.append(j)
        save_jobs(jobs)
    return j, p["unsupported"]


def _find(jobs, ref):
    ref = (ref or "").strip().lower()
    m = re.search(r"#?(\d+)\b", ref)
    if m and 1 <= int(m.group(1)) <= len(jobs) and not re.search(r"[a-z]{4,}", re.sub(r"(?i)(?:job|reminder|schedule|number|no)", "", ref)):
        return jobs[int(m.group(1)) - 1]
    for j in jobs:
        if j["id"].lower() == ref:
            return j
    words = [w for w in re.findall(r"[a-z0-9']{4,}", ref) if w not in ("reminder", "reminders", "schedule", "schedules", "scheduled", "automation", "cancel", "delete", "remove", "pause", "resume", "that", "this", "about", "called", "named")]
    best = [j for j in jobs if words and all(w in (j["name"] + " " + j["task"]).lower() for w in words)]
    return best[0] if len(best) == 1 else None


def remove(ref):
    with _LOCK:
        jobs = load_jobs()
        j = _find(jobs, ref)
        if not j:
            return None
        save_jobs([x for x in jobs if x["id"] != j["id"]])
        return j


def set_enabled(ref, on):
    with _LOCK:
        jobs = load_jobs()
        j = _find(jobs, ref)
        if not j:
            return None
        j["enabled"] = bool(on)
        if on:
            n = next_run(j["spec"])
            j["next_run"] = n.timestamp() if n else None
            if n is None:
                j["enabled"] = False
        save_jobs(jobs)
        return j


def job_view(j):
    return {**j, "when": describe(j["spec"]), "next": (dt.datetime.fromtimestamp(j["next_run"]).strftime("%a %d %b %H:%M") if j.get("next_run") else "")}


def list_text(jobs=None):
    jobs = load_jobs() if jobs is None else jobs
    if not jobs:
        return "You have nothing scheduled. Try: \"every morning at 7 research Lagos news and read it by voice\" or \"remind me to stretch every hour\"."
    out = ["Your scheduled jobs:"]
    for i, j in enumerate(jobs, 1):
        v = job_view(j)
        out.append(f"{i}. {'⏸ ' if not j['enabled'] else ''}{'🔔' if j['kind'] == 'reminder' else '👁' if j['kind'] == 'watch' else '⚙'} {j['name']}: {v['when']}"
                   + (f" (next {v['next']})" if j["enabled"] and v["next"] else "") + (" +voice" if "voice" in j["deliver"] else ""))
    return "\n".join(out)


MANAGE = re.compile(r"\b(list|show|what(?:'s| are| is)|view|see)\b.{0,30}\b(reminders?|schedules?|scheduled|automations?|jobs|alarms?)\b|"
                    r"\b(reminders?|schedules?|automations?)\s+(list|i have|do i have)\b|\bwhat.{0,20}\bscheduled\b", re.I)
CANCEL = re.compile(r"\b(cancel|delete|remove|stop|clear)\b.{0,40}\b(reminders?|schedules?|scheduled|automations?|jobs?|alarms?)\b", re.I)
PAUSE = re.compile(r"\b(pause|disable|turn off|snooze)\b.{0,40}\b(reminders?|schedules?|scheduled|automations?|jobs?|alarms?)\b", re.I)
RESUME = re.compile(r"\b(resume|enable|turn on|unpause)\b.{0,40}\b(reminders?|schedules?|scheduled|automations?|jobs?|alarms?)\b", re.I)


def handle_chat(cfg, text, source="text"):
    """Chat entry point (engine "scheduler"). Returns the reply text."""
    if CANCEL.search(text):
        if re.search(r"\ball\b", text, re.I):
            n = len(load_jobs())
            save_jobs([])
            return f"Cancelled all {n} scheduled job(s)."
        j = remove(re.sub(r"(?i)^.*?\b(cancel|delete|remove|stop|clear)\b", "", text))
        return f"Cancelled \"{j['name']}\"." if j else "Which one? " + list_text()
    for rx, on, word in ((PAUSE, False, "Paused"), (RESUME, True, "Resumed")):
        if rx.search(text):
            j = set_enabled(re.sub(r"(?i)^.*?\b(pause|disable|turn off|snooze|resume|enable|turn on|unpause)\b", "", text), on)
            return f"{word} \"{j['name']}\"." if j else "Which one? " + list_text()
    if MANAGE.search(text) and not re.search(r"\b(every|at \d|in \d+|tomorrow|remind me to)\b", text, re.I):
        return list_text()
    from . import triggers
    if triggers.is_trigger(text):
        try:
            j = add_watch(cfg, text, source)
        except (ScheduleError, triggers.TriggerError) as e:
            return str(e)
        v = job_view(j)
        return (f"Watching: {j['name']}. I check every {j['spec']['poll_s'] // 60} min and notify you" + (" (with voice)" if "voice" in j["deliver"] else "") +
                (" every time it happens (at most once an hour)." if j["spec"]["repeat"] else " the first time it happens, then switch off.") +
                "\nIt only alerts you, it never trades. Say \"list my reminders\" to see it or \"cancel the " + j["name"].split()[0] + " watch\" to remove it.")
    try:
        j, note = add(cfg, text, source=source)
    except ScheduleError as e:
        return str(e)
    v = job_view(j)
    how = "I'll remind you" if j["kind"] == "reminder" else "I'll run it"
    r = f"Scheduled \"{j['name']}\": {v['when']}. Next: {v['next']}. {how} with a notification" + (" and voice" if "voice" in j["deliver"] else "") + "."
    if j["kind"] == "task":
        r += " It runs unattended with read-only agents (no shell, browser or screen)."
    if note:
        r += "\n" + note
    return r + "\nSay \"list my reminders\" or \"cancel the <name> reminder\" to manage it."


# ------------------------------------------------------------------ running and delivering
def restricted_cfg(cfg):
    c = copy.deepcopy(cfg)
    allow = set(c.get("scheduler", {}).get("allowed_engines", []))
    for e, v in c["engines"].items():
        if e not in allow:
            v["enabled"] = False
    c["engines"]["tools"]["full_access"] = False
    return c


def os_notify(title, text):
    if os.environ.get("AIO_NO_OS_NOTIFY"):
        return False
    try:
        if sys.platform.startswith("linux") and shutil.which("notify-send"):
            subprocess.run(["notify-send", "-a", "AIO Hub", title, text[:240]], timeout=5, check=False)
        elif sys.platform == "darwin":
            subprocess.run(["osascript", "-e", 'display notification "%s" with title "%s"' % (text[:200].replace('\\', '').replace('"', "'"), title.replace('\\', '').replace('"', "'"))], timeout=5, check=False)
        elif os.name == "nt":
            from . import winps
            winps.spawn(winps.NOTIFY, title=title, text=text[:200].replace("\n", " "))
        else:
            return False
        return True
    except Exception:
        return False


def play_wav(path):
    """Play a WAV on this PC's speakers (best effort, returns the player used or None)."""
    if os.environ.get("AIO_NO_PLAY"):
        return None
    try:
        if os.name == "nt":
            from . import winps
            winps.spawn(winps.PLAY, path=path)
            return "powershell"
        for p in (["afplay"], ["paplay"], ["aplay", "-q"], ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet"]):
            if shutil.which(p[0]):
                subprocess.Popen(p + [path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return p[0]
    except Exception:
        pass
    return None


def push_inbox(title, text, audio=None, job=None, kind="schedule"):
    row = {"id": str(int(time.time() * 1000)), "t": time.time(), "title": title, "text": text[:2000], "audio": audio, "job": job, "kind": kind}
    with _LOCK:
        with open(_inbox_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        rows = _read_inbox()
        if len(rows) > 200:
            with open(_inbox_path(), "w", encoding="utf-8") as f:
                f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows[-100:]))
    return row


def _read_inbox():
    try:
        with open(_inbox_path(), encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]
    except (OSError, ValueError):
        return []


def inbox(since=0.0, limit=50):
    return [r for r in _read_inbox() if r["t"] > since][-limit:]


def _speech_text(text):
    s = re.sub(r"\s+", " ", re.sub(r"[*_#>`]+", "", text)).strip()
    parts = re.split(r"(?<=[.!?])\s+", s)
    return " ".join(parts[:5])[:700]


def deliver(cfg, job, text):
    sc = cfg.get("scheduler", {})
    audio, notes = None, []
    if "voice" in job["deliver"]:
        try:
            from . import voice
            wav = voice.synthesize(cfg, _speech_text(("Reminder. " + text) if job["kind"] == "reminder" else text))
            d = os.path.join(config.root(), "data", "outputs", "audio")
            os.makedirs(d, exist_ok=True)
            audio = time.strftime("sched-%Y%m%d-%H%M%S.wav")
            with open(os.path.join(d, audio), "wb") as f:
                f.write(wav)
            if sc.get("play_on_server", True):
                notes.append("played on this PC via " + str(play_wav(os.path.join(d, audio))))
        except Exception as e:
            notes.append(f"voice unavailable ({type(e).__name__}); notification only")
    title = ("🔔 " if job["kind"] == "reminder" else "👁 " if job["kind"] == "watch" else "⏰ ") + job["name"]
    row = push_inbox(title, text, audio, job["id"])
    if sc.get("os_notify", True):
        os_notify(title, text)
    row["notes"] = notes
    return row


def run_job(cfg, job, lock=None, now=None):
    """Execute one job now and deliver the result. Returns the inbox row."""
    from . import engines
    if job["kind"] == "watch":
        return _run_watch(cfg, job, now)
    if job["kind"] == "reminder":
        text, status = job["task"], "ok"
    else:
        c = restricted_cfg(cfg)
        try:
            if lock:
                lock.acquire()
            try:
                r = engines.ask(job["task"], session_id="sched-" + job["id"], engine="auto", cfg=c, source="schedule", mode="light")
            finally:
                if lock:
                    lock.release()
            text, status = r.get("text", "(no result)"), "ok" if r.get("via") not in ("error", "guard") else "error"
        except Exception as e:
            text, status = f"The scheduled job failed: {type(e).__name__}: {config.redact(str(e))[:200]}", "error"
    row = deliver(cfg, job, text)
    with _LOCK:
        jobs = load_jobs()
        for j in jobs:
            if j["id"] == job["id"]:
                j.update(last_run=time.time(), last_status=status, last_text=text[:300], runs=j.get("runs", 0) + 1)
                n = next_run(j["spec"], now)
                j["next_run"] = n.timestamp() if n else None
                if n is None:
                    j["enabled"] = False
        save_jobs(jobs)
    return row


def _run_watch(cfg, job, now=None):
    from . import triggers
    text, status, reading, state, disable = triggers.check(cfg, job)
    row = None
    if text:
        row = deliver(cfg, job, text)
        try:
            from . import webpush
            webpush.notify_all("👁 " + job["name"], text[:140], {"tag": "watch"})
        except Exception:
            pass
    with _LOCK:
        jobs = load_jobs()
        for j in jobs:
            if j["id"] == job["id"]:
                j.update(last_run=time.time(), last_status=status, last_text=(text or reading or "")[:300], state=state, runs=j.get("runs", 0) + (1 if text else 0))
                n = next_run(j["spec"], now)
                j["next_run"] = n.timestamp() if n else None
                if disable:
                    j["enabled"] = False
        save_jobs(jobs)
    return row


def tick(cfg, lock=None, now=None):
    """Run what is due. Missed runs (the hub was off) are skipped, not replayed in bulk; a one-off that was missed is announced."""
    now_ts = (now or dt.datetime.now()).timestamp()
    grace = int(cfg.get("scheduler", {}).get("grace_s", 300))
    fired = []
    for j in load_jobs():
        if not j.get("enabled") or not j.get("next_run") or j["next_run"] > now_ts:
            continue
        if now_ts - j["next_run"] > grace and j["kind"] != "watch":
            with _LOCK:
                jobs = load_jobs()
                for x in jobs:
                    if x["id"] == j["id"]:
                        n = next_run(x["spec"], dt.datetime.fromtimestamp(now_ts))
                        x["next_run"] = n.timestamp() if n else None
                        x["last_status"] = "missed"
                        if n is None:
                            x["enabled"] = False
                save_jobs(jobs)
            push_inbox("⌛ Missed: " + j["name"], "This was due at " + dt.datetime.fromtimestamp(j["next_run"]).strftime("%a %d %b %H:%M") +
                       " but the hub wasn't running.", None, j["id"])
            continue
        fired.append(run_job(cfg, j, lock, now))
    return fired


def start(lock=None):
    _STATE["run_lock"] = lock
    if _STATE["thread"] and _STATE["thread"].is_alive():
        return

    def loop():
        while not _STATE["stop"].wait(10):
            try:
                cfg = config.load_config()
                if cfg.get("scheduler", {}).get("enabled", True):
                    tick(cfg, _STATE["run_lock"])
            except Exception:
                pass
    _STATE["stop"].clear()
    t = threading.Thread(target=loop, daemon=True, name="aio-scheduler")
    _STATE["thread"] = t
    t.start()


def stop():
    _STATE["stop"].set()
