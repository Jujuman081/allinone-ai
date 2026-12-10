"""Live activity stream ("Watch"): every engine reports what it is doing here (plans/steps, tool calls and outputs, shell stdout,
files touched, hand-offs, streamed thinking, forex decisions, browser pages and frames). The launcher subscribes over SSE; each run is
also written to data/logs/activity/<run>.jsonl so a session can be replayed later (portable: it all lives in the data folder).
Controls: pause / resume / stop one run, or KILL (stop everything, close the browser, flatten forex positions)."""
import collections, json, os, threading, time
from . import config

_CV = threading.Condition()
_SEQ = [0]
_BUF = collections.deque(maxlen=3000)
RUNS = {}                      # run id -> info dict
_PROCS = set()                 # live subprocesses (shell tool) so Stop/KILL can end them
CUR = {"run": None}            # runs are serialized by the hub lock, so one "current" run is enough
LAST_FRAME = {"data": None, "t": 0}
WATCHERS = [0]
_LOGLOCK = threading.Lock()
MAXLINE = 4000


class Stopped(Exception):
    """Raised inside an engine when the user pressed Stop/KILL for the running task."""


def log_dir():
    d = os.path.join(config.root(), "data", "logs", "activity")
    os.makedirs(d, exist_ok=True)
    return d


def new_run(session, task, engine="auto"):
    rid = time.strftime("%Y%m%d-%H%M%S-") + os.urandom(2).hex()
    RUNS[rid] = {"id": rid, "session": session, "task": (task or "")[:200], "engine": engine, "state": "running", "t0": time.time(), "events": 0}
    CUR["run"] = rid
    emit("run_start", task=(task or "")[:300], session=session)
    for old in sorted(RUNS)[:-40]:
        RUNS.pop(old, None)
    return rid


def end_run(state="done", summary=""):
    rid = CUR["run"]
    if rid in RUNS:
        emit("run_end", state=state, summary=summary[:300], seconds=round(time.time() - RUNS[rid]["t0"], 1))
        RUNS[rid]["state"] = state
    CUR["run"] = None


def emit(kind, **data):
    """Publish one event. Safe to call from any thread; never raises."""
    try:
        rid = data.pop("run", None) or CUR["run"] or ("forex-agent-" + time.strftime("%Y%m%d") if kind == "forex" else None)
        now = time.time()
        if kind == "frame":
            LAST_FRAME.update(data=data.get("jpg"), t=now)
        with _CV:
            _SEQ[0] += 1
            ev = {"seq": _SEQ[0], "t": round(now, 3), "run": rid, "kind": kind, **data}
            _BUF.append(ev)
            _CV.notify_all()
        if rid in RUNS:
            RUNS[rid]["events"] += 1
        if kind != "frame" and rid:
            line = json.dumps(ev, default=str)[:MAXLINE * 3]
            with _LOGLOCK, open(os.path.join(log_dir(), rid + ".jsonl"), "a", encoding="utf-8") as f:
                f.write(config.redact(line) + "\n")
        return ev["seq"]
    except Exception:
        return 0


def since(seq, timeout=15.0):
    """Block up to `timeout` for events newer than seq; return the list (may be empty)."""
    with _CV:
        end = time.time() + timeout
        while True:
            new = [e for e in _BUF if e["seq"] > seq]
            if new:
                return new
            left = end - time.time()
            if left <= 0:
                return []
            _CV.wait(left)


def latest_seq():
    return _SEQ[0]


def trim(s, n=600):
    s = config.redact(str(s))
    return s if len(s) <= n else s[:n] + f"… (+{len(s) - n} chars)"


# ------------------------------------------------------------------ controls
def checkpoint():
    """Call between steps and while streaming: blocks while paused, raises Stopped after Stop/KILL."""
    rid = CUR["run"]
    r = RUNS.get(rid)
    if not r:
        return
    announced = False
    while r["state"] == "paused":
        if not announced:
            emit("control", action="paused")
            announced = True
        time.sleep(0.15)
    if announced and r["state"] == "running":
        emit("control", action="resumed")
    if r["state"] == "stopped":
        raise Stopped()


def control(action, run=None):
    rid = run or CUR["run"]
    r = RUNS.get(rid)
    if action == "kill":
        return kill()
    if not r or r["state"] not in ("running", "paused"):
        return {"ok": False, "error": "no such running task"}
    if action == "pause":
        r["state"] = "paused"
    elif action == "resume":
        r["state"] = "running"
    elif action == "stop":
        r["state"] = "stopped"
        kill_procs()
        emit("control", action="stopped", run=rid)
    else:
        return {"ok": False, "error": "unknown action"}
    emit("control", action=action, run=rid)
    return {"ok": True, "state": r["state"]}


def kill_procs():
    for p in list(_PROCS):
        try:
            p.kill()
        except Exception:
            pass


def kill():
    """KILL: stop every running task, end shell children, close the browser, flatten forex positions and disable live trading."""
    out = {"ok": True, "stopped": 0}
    for r in RUNS.values():
        if r["state"] in ("running", "paused"):
            r["state"] = "stopped"
            out["stopped"] += 1
    kill_procs()
    try:
        from . import browser
        browser.close()
        out["browser"] = "closed"
    except Exception:
        pass
    try:
        from . import trader
        out["forex"] = trader.kill(config.load_config(), "KILL pressed in Watch view")
    except Exception as e:
        out["forex_error"] = str(e)[:100]
    emit("control", action="KILL", detail=out)
    return out


# ------------------------------------------------------------------ replay logs
def list_logs(limit=30):
    d = log_dir()
    files = sorted((f for f in os.listdir(d) if f.endswith(".jsonl")), reverse=True)[:limit]
    out = []
    for f in files:
        rid = f[:-6]
        try:
            with open(os.path.join(d, f), encoding="utf-8") as fh:
                first = json.loads(fh.readline())
            out.append({"id": rid, "task": first.get("task", ""), "t": first.get("t")})
        except Exception:
            out.append({"id": rid, "task": "", "t": None})
    return out


def read_log(rid):
    if not rid or not all(c.isalnum() or c == "-" for c in rid):
        raise ValueError("bad id")
    p = os.path.join(log_dir(), rid + ".jsonl")
    ev = []
    with open(p, encoding="utf-8") as f:
        for line in f:
            try:
                ev.append(json.loads(line))
            except ValueError:
                pass
    return ev
