"""Local web launcher + JSON API + OpenAI-compatible endpoint. Binds to 127.0.0.1 only; every call except the page itself needs the
per-install token (injected into the page), and the Host header must be local (blocks DNS rebinding)."""
import base64, json, os, re, secrets, threading, time, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from . import __version__, ENGINES, activity, config, detect, downloads, engines, llm, memory, modes, router, scheduler, skillgen, store

WEB = os.path.join(config.HUB_DIR, "web")
_LOCK = threading.Lock()   # one model job at a time keeps an 8B box responsive
FULL_PHRASE = "ENABLE FULL PC ACCESS"
VIDEO_KEYS = ("mode", "model", "watermark", "voiceover", "subtitles", "burn_subtitles", "max_scenes", "offload", "expand", "enabled",
              "movie", "narrator", "letterbox", "grade", "music", "sfx", "title_card", "credits", "runtime", "keyframes")
VIDEO_JOBS = {}
VIDEO_CHOICES = {"mode": ("auto", "local", "storyboard", "api"), "offload": ("auto", "gpu", "model-offload", "sequential-offload", "cpu"),
                 "model": ("auto", "storyboard", "ltx-2b", "wan21-1.3b", "wan22-5b", "wan21-14b", "wan22-a14b"),
                 "grade": ("none", "war", "warm", "cool", "noir")}
SAFE_NAME = re.compile(r"^[A-Za-z0-9._\-]{1,120}$")


def hub_token():
    p = os.path.join(config.data_dir("config"), "hub-token")
    if not os.path.exists(p):
        with open(p, "w") as f:
            f.write(secrets.token_urlsafe(32))
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
    with open(p) as f:
        return f.read().strip()


def _wake_ok(cfg):
    try:
        from . import wake
        return config.addon_enabled(cfg, "voice") and wake.available(cfg)
    except Exception:
        return False


def status_payload():
    cfg = config.load_config()
    api = config.api_settings()
    eng = []
    for e in ENGINES:
        ec = cfg["engines"][e]
        eng.append({"name": e, "help": router.ENGINE_HELP[e], "enabled": config.addon_enabled(cfg, e), "mode": ec.get("mode") or cfg["profile"],
                    "local_model": ec.get("local_model") or ec.get("model") or ec.get("stt_model", ""),
                    "api_model": (ec.get("api_model") or api.get({"reasoning": "reasoning_model", "coding": "coding_model", "vision": "vision_model",
                                                                 "image": "image_model"}.get(e, "model"), "")) if api["key"] else "",
                    "runtime": ("openclaw" if e == "brain" and engines.openclaw_available(cfg) else "direct")})
    try:
        from . import selfext
        for e in selfext.list_extensions():
            eng.append({"name": e["name"], "help": e["description"] or "self-built extension", "enabled": e["enabled"],
                        "mode": "extension", "local_model": "(self-built)", "api_model": "", "runtime": "extension",
                        "self_built": True})
    except Exception:
        pass
    return {"version": __version__, "root": config.root(), "profile": cfg["profile"], "engines": eng, "checks": detect.checks(cfg),
            "portable": os.environ.get("AIO_PORTABLE") == "1", "thinking": cfg["thinking"]["default"],
            "light_model": cfg["thinking"]["light_model"], "full_access": bool(cfg["engines"]["tools"].get("full_access")),
            "speak": True, "play_on_server": bool(cfg["scheduler"].get("play_on_server", True)), "wake": {**cfg["wake"], "available": _wake_ok(cfg)},
            "extensions": __import__("aiohub.selfext", fromlist=["x"]).list_extensions()}


TAG_RE = re.compile(r"^[A-Za-z0-9_.:\-/]{2,80}$")
PULLS = {}


def _est_gb(tag):
    for t, (tg, gb, _min) in detect.TIERS.items():
        if tg == tag:
            return gb
    return {"qwen3:4b-instruct": 2.6, "qwen2.5-coder:7b": 4.7, "moondream:1.8b": 1.7, "qwen2.5vl:7b": 6.0, "nomic-embed-text:latest": 0.3}.get(tag, 0.0)


def start_pull(tag):
    """Queue a model download in the download manager (progress: /api/downloads)."""
    return downloads.pull_model(tag, _est_gb(tag))


def pulls_view():
    return {j["name"]: {"state": {"queued": "running", "paused": "paused"}.get(j["state"], j["state"]), "pct": j["pct"], "error": j["error"]}
            for j in downloads.snapshot()["jobs"] if j["kind"] == "model"}


FAVICON_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><defs><linearGradient id="g" x1="0" x2="1" y1="0" y2="1">'
               '<stop offset="0" stop-color="#8a6bff"/><stop offset="1" stop-color="#34d3b0"/></linearGradient></defs>'
               '<rect width="64" height="64" rx="14" fill="#0b0d13"/><circle cx="32" cy="32" r="16" fill="none" stroke="url(#g)" stroke-width="6"/>'
               '<circle cx="32" cy="32" r="5" fill="#34d3b0"/></svg>')


MISSING_IMG_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 120"><rect width="320" height="120" rx="10" fill="#1a1e29"/>'
               '<text x="160" y="66" text-anchor="middle" font-family="sans-serif" font-size="15" fill="#8b93a7">image no longer stored</text></svg>')


class H(BaseHTTPRequestHandler):
    server_version = "AIOHub/" + __version__

    def log_message(self, fmt, *a):
        if os.environ.get("AIO_HUB_DEBUG"):
            super().log_message(fmt, *a)

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost", "[::1]")

    def _auth(self):
        tok = self.headers.get("X-AIO-Token") or self.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        return secrets.compare_digest(tok or "", self.server.token)

    def _raw(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 120_000_000:
            raise ValueError("body too large")
        return self.rfile.read(n)

    def _body(self):
        raw = self._raw()
        return json.loads(raw or b"{}")

    # ---------------------------------------------------------------- GET
    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "bad host"})
        u = urlparse(self.path)
        path, q = u.path, parse_qs(u.query)
        if path in ("/", "/index.html"):
            with open(os.path.join(WEB, "index.html"), encoding="utf-8") as f:
                page = f.read().replace("__AIO_TOKEN__", self.server.token)
            return self._send(200, page.encode(), "text/html; charset=utf-8")
        if path == "/health":
            return self._send(200, {"ok": True, "version": __version__})
        if path == "/favicon.ico":                                  # public: browsers ask for it without the token
            return self._send(200, FAVICON_SVG.encode(), "image/svg+xml")
        if not self._auth():
            return self._send(401, {"error": "token required"})
        try:
            return self._get(path, q)
        except Exception as e:
            return self._send(500, {"error": config.redact(f"{type(e).__name__}: {e}")[:300]})

    def _get(self, path, q):
        from . import docs, forex, trader
        if path == "/api/status":
            return self._send(200, status_payload())
        if path == "/api/sessions":
            return self._send(200, store.list_sessions())
        if path.startswith("/api/session/"):
            try:
                return self._send(200, store.load_session(path.rsplit("/", 1)[1]))
            except ValueError:
                return self._send(400, {"error": "bad id"})
        if path == "/api/skills":
            return self._send(200, [{k: s[k] for k in ("name", "description", "engine", "user")} for s in store.list_skills()])
        if path == "/api/memory":
            return self._send(200, store.memories())
        if path == "/api/memory/list":
            return self._send(200, {"items": memory.list_all(q.get("q", [None])[0] or None), "settings": memory.settings(config.load_config())})
        if path == "/api/memory/export":
            return self._send(200, memory.export())
        if path == "/api/docs":
            from . import docwatch
            return self._send(200, {**docs.listing(), "watch": docwatch.status()})
        if path.startswith("/api/output/"):
            _, _, _, kind, name = path.split("/", 4) if path.count("/") == 4 else (None,) * 5
            if kind not in ("images", "audio", "videos", "edits", "edit-inputs", "files") or not name or not SAFE_NAME.match(name):
                return self._send(400, {"error": "bad file"})
            fp = os.path.join(config.root(), "data", "outputs", kind, name) if kind != "edit-inputs" else os.path.join(config.root(), "data", "edits", "inputs", name)
            if not os.path.isfile(fp):
                if kind == "images":                               # old screenshots are pruned (only the newest few are kept): show a placeholder, no 404 in the console
                    return self._send(200, MISSING_IMG_SVG.encode(), "image/svg+xml")
                return self._send(404, {"error": "not found"})
            with open(fp, "rb") as f:
                if kind in ("edits", "edit-inputs"):
                    import mimetypes
                    ct = mimetypes.guess_type(name)[0] or "application/octet-stream"
                    if ct.startswith("text/"):
                        ct += "; charset=utf-8"
                    return self._send(200, f.read(), ct)
                ct = {"images": "image/jpeg" if name.endswith(".jpg") else "image/svg+xml" if name.endswith(".svg") else "image/png", "audio": "audio/wav",
                      "files": "text/csv; charset=utf-8" if name.endswith(".csv") else "text/plain; charset=utf-8",
                      "videos": "text/plain; charset=utf-8" if name.endswith(".srt") else "video/mp4"}[kind]
                return self._send(200, f.read(), ct)
        if path == "/api/watch/stream":
            return self._watch_stream(int(q.get("since", ["-1"])[0]))
        if path == "/api/watch/runs":
            return self._send(200, {"runs": sorted(activity.RUNS.values(), key=lambda r: r["t0"], reverse=True)[:20], "logs": activity.list_logs(30),
                                    "seq": activity.latest_seq()})
        if path == "/api/watch/log":
            try:
                return self._send(200, activity.read_log(q.get("id", [""])[0]))
            except (ValueError, OSError):
                return self._send(404, {"error": "no such log"})
        if path == "/api/watch/shot":
            f = q.get("f", [""])[0]
            rid, _, name = f.partition("/")
            if not (SAFE_NAME.match(rid) and SAFE_NAME.match(name)):
                return self._send(400, {"error": "bad file"})
            fp = os.path.join(activity.log_dir(), rid, name)
            if not os.path.isfile(fp):
                return self._send(404, {"error": "not found"})
            with open(fp, "rb") as fh:
                return self._send(200, fh.read(), "image/jpeg")
        if path == "/api/watch/desktop":
            cfg = config.load_config()
            if not cfg["engines"]["tools"].get("full_access"):
                return self._send(403, {"error": "desktop preview is only available while Full PC access is ON"})
            from . import desktop
            try:
                return self._send(200, desktop.grab(), "image/jpeg")
            except desktop.DesktopError as e:
                return self._send(501, {"error": str(e)})
        if path == "/api/downloads":
            return self._send(200, downloads.snapshot())
        if path == "/api/doctor":
            from . import doctor
            chk = doctor.run(config.load_config())
            return self._send(200, {"checks": chk, **doctor.summary(chk)})
        if path == "/api/video/job":
            j = VIDEO_JOBS.get((q.get("id") or [""])[0])
            return self._send(200 if j else 404, j or {"error": "no such job"})
        if path == "/api/edit":
            from . import editor
            cfg = config.load_config()
            return self._send(200, {**editor.listing(), "tools": {k: bool(v) for k, v in editor.tools(cfg).items()},
                                    "enabled": config.addon_enabled(cfg, "editor"), "ops": {k: v[4] for k, v in editor.OPS.items()}})
        if path == "/api/video":
            from . import videogen
            cfg = config.load_config()
            vc = cfg["engines"]["video"]
            return self._send(200, {**videogen.table(), "settings": {k: vc.get(k) for k in VIDEO_KEYS}, "installed": videogen.installed(cfg),
                                    "enabled": bool(vc.get("enabled")), "api_key_set": bool(videogen.video_api_settings()["key"])})
        if path == "/api/addons":
            from . import addons
            cfg = config.load_config()
            sz, on = addons.sizes(), addons.enabled_summary(cfg)
            return self._send(200, {"addons": [{"name": n, "description": d, "gb": round(sz[n], 1), "installed": bool(on.get(n))} for n, (d, _g) in addons.CATALOG.items()]})
        if path == "/api/notifications":
            return self._send(200, scheduler.inbox(float(q.get("since", ["0"])[0] or 0)))
        if path == "/api/schedules":
            return self._send(200, {"jobs": [scheduler.job_view(j) for j in scheduler.load_jobs()], "now": time.time()})
        if path == "/api/phone":
            from . import phone
            return self._send(200, phone.status(config.load_config()))
        if path == "/api/agents":
            from . import agents as _ag
            return self._send(200, _ag.overview(config.load_config()))
        if path == "/api/translator/languages":
            from . import translator
            from . import nllb
            return self._send(200, {"languages": translator.table(), "notes": translator.QUALITY_NOTE, "nllb": nllb.status()})
        if path == "/api/screen/status":
            from . import screen
            cfg = config.load_config()
            return self._send(200, {"enabled": bool(cfg["engines"]["screen"].get("enabled")), "backends": screen.backends(), **cfg["screen"],
                                    "vision": config.addon_enabled(cfg, "vision"), "vision_model": cfg["engines"]["vision"]["local_model"]})
        if path == "/api/settings":
            cfg = config.load_config()
            return self._send(200, {"thinking": cfg["thinking"], "profile": cfg["profile"], "full_access": bool(cfg["engines"]["tools"].get("full_access")),
                                    "forex": {k: cfg["engines"]["forex"][k] for k in ("account_ccy", "balance", "risk_pct", "sl_atr", "tp_atr", "pairs", "live")},
                                    "enabled": {e: config.addon_enabled(cfg, e) for e in ENGINES}, "full_phrase": FULL_PHRASE,
                                    "wake": {**cfg["wake"], "available": _wake_ok(cfg), "engines": __import__("aiohub.wake", fromlist=["x"]).engines_available()},
                                    "tiers": detect.tier_report(models=llm.local_models(cfg)), "recommended_tier": detect.recommend()[0],
                                    "models": {e: cfg["engines"][e]["local_model"] for e in ENGINES if "local_model" in cfg["engines"].get(e, {})},
                                    "light_model": cfg["thinking"]["light_model"], "deep_model": cfg["thinking"].get("deep_model", ""),
                                    "memory": memory.settings(cfg), "skills": cfg["skills"], "team": cfg["team"],
                                    "pulls": pulls_view(),
                                    "screen": {**cfg["screen"], "enabled": bool(cfg["engines"]["screen"].get("enabled"))},
                                    "scheduler": {k: cfg["scheduler"][k] for k in ("enabled", "os_notify", "play_on_server")},
                                    "translator": {"verify": cfg["engines"]["translator"].get("verify", "limited"), "african": cfg["engines"]["translator"].get("african", "auto"),
                                                   "nllb_size": cfg["engines"]["translator"].get("nllb_size", "auto")},
                                    "phone": {"enabled": bool(cfg["phone"]["enabled"])},
                                    "extensions": __import__("aiohub.selfext", fromlist=["x"]).list_extensions(),
                                    "extension_log": __import__("aiohub.selfext", fromlist=["x"]).build_log(30)})
        if path == "/api/forex/chart":
            pair, iv = forex.norm_pair(q.get("pair", ["EURUSD"])[0]), q.get("interval", ["1d"])[0]
            cs, src = forex.candles(pair, iv, int(q.get("bars", ["160"])[0]))
            allc, _ = forex.candles(pair, iv, 400)
            closes = [c["c"] for c in allc]
            n = len(cs)
            tail = lambda arr: [None if v is None else round(v, 6) for v in arr[-n:]]
            bu, bm, bl = forex.bollinger(closes)
            _, _, hist = forex.macd(closes)
            return self._send(200, {"pair": pair, "interval": iv, "source": src, "candles": cs, "ema20": tail(forex.ema(closes, 20)),
                                    "ema50": tail(forex.ema(closes, 50)), "bb_upper": tail(bu), "bb_lower": tail(bl), "rsi": tail(forex.rsi(closes)),
                                    "macd_hist": tail(hist), "levels": dict(zip(("support", "resistance"), forex.levels(allc))),
                                    "disclaimer": forex.DISCLAIMER})
        if path == "/api/forex/quote":
            return self._send(200, forex.quote(forex.norm_pair(q.get("pair", ["EURUSD"])[0])))
        if path == "/api/forex/paper":
            return self._send(200, forex.paper_status())
        if path == "/api/forex/dashboard":
            return self._send(200, trader.dashboard(config.load_config()))
        if path == "/api/extensions":
            from . import selfext
            return self._send(200, {"extensions": selfext.list_extensions(), "log": selfext.build_log(40)})
        if path == "/api/models":
            from . import models
            return self._send(200, models.overview(config.load_config()))
        return self._send(404, {"error": "not found"})

    def _watch_stream(self, since):
        """Server-Sent Events: backlog since `since`, then live events. -1 = start from now (plus the latest browser frame)."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        seq = activity.latest_seq() if since < 0 else since
        activity.WATCHERS[0] += 1
        try:
            if activity.LAST_FRAME["data"] and time.time() - activity.LAST_FRAME["t"] < 600:
                self.wfile.write(("event: frame\ndata: " + json.dumps({"jpg": activity.LAST_FRAME["data"], "kind": "frame"}) + "\n\n").encode())
            self.wfile.write(b": hello\n\n")
            self.wfile.flush()
            while True:
                evs = activity.since(seq, 12.0)
                if not evs:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    continue
                for e in evs:
                    seq = e["seq"]
                    self.wfile.write(f"event: {e['kind']}\ndata: {json.dumps(e, default=str)}\n\n".encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            activity.WATCHERS[0] = max(0, activity.WATCHERS[0] - 1)

    # ---------------------------------------------------------------- POST
    def do_POST(self):
        if not self._host_ok():
            return self._send(403, {"error": "bad host"})
        if not self._auth():
            return self._send(401, {"error": "token required"})
        path = self.path.split("?")[0]
        try:
            if path == "/api/stt":                                 # raw WAV body from the mic button
                raw = self._raw()
                from . import voice
                cfg = config.load_config()
                if not config.addon_enabled(cfg, "voice"):
                    return self._send(400, {"error": "voice add-on not installed"})
                try:
                    return self._send(200, voice.transcribe(cfg, raw))
                except voice.VoiceUnavailable as e:
                    return self._send(501, {"error": str(e)})
            if path == "/api/wake/check":                         # raw WAV in, decision out; nothing is stored
                raw = self._raw()
                from . import voice, wake
                cfg = config.load_config()
                if not (config.addon_enabled(cfg, "voice") and wake.available(cfg)):
                    return self._send(501, {"error": "wake word needs the voice add-on (faster-whisper model)"})
                if _LOCK.locked():                               # a chat reply is being generated: do not compete for the CPU
                    return self._send(200, {"wake": False, "busy": True})
                try:
                    return self._send(200, wake.check(cfg, raw))
                except (voice.VoiceUnavailable, ValueError) as e:
                    return self._send(400, {"error": str(e)})
            b = self._body()
            return self._post(path, b)
        except ValueError as e:
            return self._send(400, {"error": str(e)})
        except BrokenPipeError:
            return
        except Exception as e:
            code = 400 if type(e).__name__ in ("TraderError", "FXError") else 500
            return self._send(code, {"error": config.redact(str(e) if code == 400 else f"{type(e).__name__}: {e}")[:300]})

    def _chat_args(self, b):
        msg = (b.get("message") or "").strip()
        imgs = [i for i in (b.get("images") or []) if isinstance(i, str) and i.startswith("data:image/")][:4]
        if not msg and not imgs and not b.get("audio"):
            raise ValueError("empty message")
        return dict(task=msg, session_id=b.get("session") if store.SAFE_ID.match(b.get("session") or "") else None,
                    engine=b.get("engine") or "auto", skill_name=b.get("skill") or None, mode=b.get("mode") or None, images=imgs,
                    audio=b.get("audio"), source=b.get("source") or "text")

    def _post(self, path, b):
        from . import docs, forex, trader, voice
        cfg = config.load_config()
        if path == "/api/chat":
            with _LOCK:
                r = engines.ask(**self._chat_args(b))
            return self._send(200, r)
        if path == "/api/chat/stream":                      # Server-Sent Events: meta / token / notice / final
            args = self._chat_args(b)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()

            def ev(kind, data):
                self.wfile.write(f"event: {kind}\ndata: {json.dumps(data, default=str)}\n\n".encode())
                self.wfile.flush()
            try:
                with _LOCK:
                    r = engines.ask(**args, on_token=lambda t: ev("token", {"t": t}), on_notice=lambda t: ev("notice", {"t": t}),
                                    on_meta=lambda m: ev("meta", m))
                ev("final", r)
            except BrokenPipeError:
                pass
            return
        if path == "/api/watch/control":
            return self._send(200, activity.control(b.get("action", ""), b.get("run")))
        if path == "/api/route":
            e, why = router.route(cfg, b.get("message", ""), use_llm="never", has_image=bool(b.get("images")))
            m, mwhy = modes.resolve(cfg, e, b.get("message", ""), b.get("mode"), b.get("source", "text"))
            return self._send(200, {"engine": e, "reason": why, "mode": m, "mode_reason": mwhy})
        if path == "/api/session/delete":
            return self._send(200, {"ok": store.delete_session(b.get("id", ""))})
        if path == "/api/memory":
            ok, msg = store.remember(b.get("text", ""))
            return self._send(200 if ok else 400, {"ok": ok, "message": msg})
        if path == "/api/memory/add":
            ok, msg, e = memory.add(cfg, b.get("text", ""), kind=b.get("kind"))
            return self._send(200 if ok else 400, {"ok": ok, "message": msg, "item": e})
        if path == "/api/memory/edit":
            ok, msg = memory.edit(b.get("id", ""), b.get("text", ""))
            return self._send(200 if ok else 400, {"ok": ok, "message": msg})
        if path == "/api/memory/forget":
            return self._send(200, {"ok": memory.forget(b.get("id", ""))})
        if path == "/api/memory/forget_all":
            if b.get("confirm") != "FORGET EVERYTHING":
                return self._send(400, {"error": "send confirm: FORGET EVERYTHING"})
            return self._send(200, {"ok": True, "removed": memory.forget_all()})
        if path == "/api/skills/save":
            o = b.get("offer") or {}
            name = skillgen.save(o.get("name", ""), o.get("description", ""), o.get("engine", "auto"), o.get("body", ""), o.get("triggers", ""))
            return self._send(200, {"ok": True, "name": name})
        if path == "/api/skills/delete":
            return self._send(200, {"ok": skillgen.delete(b.get("name", ""))})
        if path == "/api/video":
            from . import addons, videogen
            cfg = config.load_config()
            vc = cfg["engines"]["video"]
            if b.get("action") == "set":
                for k, v in (b.get("settings") or {}).items():
                    if k in VIDEO_KEYS and (k not in ("mode", "model", "offload", "grade") or v in VIDEO_CHOICES[k] or (k == "grade" and str(v).endswith(".cube"))):
                        vc[k] = v
                config.save_config(cfg)
                return self._send(200, {"ok": True, "settings": {k: vc.get(k) for k in VIDEO_KEYS}})
            if b.get("action") == "plan":          # v2.8: story -> editable shot list + honest render estimate
                from . import detect, movie
                try:
                    mv = movie.plan(cfg, str(b.get("script", ""))[:20000], float(b.get("runtime") or vc.get("runtime") or 0))
                    movie.screen(mv, str(b.get("script", "")))
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
                n = sum(len(sc["shots"]) for sc in mv["scenes"])
                n = max(n, movie.shots_for_runtime(mv["runtime"])) if mv["runtime"] else n
                _, pick = videogen.recommend()
                return self._send(200, {"shotlist": movie.to_text(mv), "shots": n, "scenes": len(mv["scenes"]),
                                        "characters": list(mv["characters"]), "estimate": movie.estimate(n, pick, detect.ram_gib(), detect.gpu())})
            if b.get("action") == "render":        # background job; GET /api/video/job?id=... gives per-shot progress
                from . import movie
                jid = secrets.token_hex(6)
                VIDEO_JOBS[jid] = {"id": jid, "state": "running", "events": [], "shot": 0, "of": 0}
                sl, sc_, rt = b.get("shotlist") or None, str(b.get("script", "")), b.get("runtime")

                def job():
                    def prog(p):
                        j = VIDEO_JOBS[jid]
                        j["events"] = (j["events"] + [p])[-30:]
                        if p.get("stage") == "shot":
                            j["shot"], j["of"] = p.get("shot") or j["shot"], p.get("of") or j["of"]
                        j["stage"] = p.get("stage")
                    try:
                        r = movie.make(config.load_config(), sc_ or (sl or ""), progress=prog, shotlist=sl, runtime=float(rt) if rt else None)
                        VIDEO_JOBS[jid].update(state="done", result={k: r[k] for k in ("file", "srt", "route", "duration", "shots", "notes", "preview")})
                    except Exception as e:
                        VIDEO_JOBS[jid].update(state="failed", error=config.redact(str(e))[:400])
                threading.Thread(target=job, daemon=True, name="aio-movie").start()
                return self._send(200, {"ok": True, "job": jid})
            if b.get("action") == "download":
                t, mid = b.get("tier"), b.get("model")
                if t in videogen.TIERS:
                    mid = videogen.TIERS[t]["primary"]
                if mid not in videogen.MODELS:
                    return self._send(400, {"error": "unknown tier or model"})
                vc["download"] = sorted(set(vc.get("download") or []) | {mid})
                config.save_config(cfg)
                return self._send(200, downloads.install_addons(["video"], videogen.MODELS[mid]["dl_gb"]))
            return self._send(400, {"error": "unknown action"})
        if path == "/api/downloads":
            act = b.get("action")
            if act == "model":
                from . import models
                r = models.install(str(b.get("tag", "")), source="downloads")
                if not r.get("ok"):
                    return self._send(200 if r.get("refused") else 400, {"error": r.get("error"), "refused": bool(r.get("refused"))})
                return self._send(200, r)
            if act == "addons":
                from . import addons
                names = [n for n in b.get("names", []) if n in addons.CATALOG]
                if not names:
                    return self._send(400, {"error": "no valid add-on names"})
                tot = sum(addons.sizes(b.get("vision", "auto"))[n] for n in names)
                return self._send(200, downloads.install_addons(names, tot))
            if act == "nllb":
                from . import nllb
                size = b.get("size", "600m")
                if size not in nllb.CATALOG:
                    return self._send(400, {"error": "unknown size"})
                return self._send(200, {k: v for k, v in downloads.nllb_model(size).items() if k != "args"})
            if act == "voice":
                from . import translator
                v = translator.LANGS.get(b.get("lang", ""), {}).get("voice")
                if not v:
                    return self._send(400, {"error": "no offline voice for that language"})
                return self._send(200, downloads.piper_voice(v))
            fn = {"pause": downloads.pause, "resume": downloads.resume, "cancel": downloads.cancel}.get(act)
            if act == "remove":
                return self._send(200, {"ok": downloads.remove(b.get("id", ""))})
            if not fn:
                return self._send(400, {"error": "unknown action"})
            j = fn(b.get("id", ""))
            return self._send(200, {k: v for k, v in (j or {}).items() if k != "args"})
        if path == "/api/schedules":
            act = b.get("action", "add")
            if act == "add":
                try:
                    from . import triggers
                    if triggers.is_trigger(b.get("text", "")):
                        j, note = scheduler.add_watch(cfg, b.get("text", "")), ""
                    else:
                        j, note = scheduler.add(cfg, b.get("text", ""))
                except (scheduler.ScheduleError, triggers.TriggerError) as e:
                    return self._send(400, {"error": str(e)})
                return self._send(200, {"job": scheduler.job_view(j), "note": note})
            if act == "delete":
                return self._send(200, {"ok": bool(scheduler.remove(b.get("id", "")))})
            if act in ("pause", "resume"):
                j = scheduler.set_enabled(b.get("id", ""), act == "resume")
                return self._send(200, {"ok": bool(j), "job": scheduler.job_view(j) if j else None})
            if act == "run":
                j = next((x for x in scheduler.load_jobs() if x["id"] == b.get("id")), None)
                if not j:
                    return self._send(404, {"error": "no such job"})
                threading.Thread(target=lambda: scheduler.run_job(cfg, j, _LOCK), daemon=True).start()
                return self._send(200, {"ok": True, "started": True})
            return self._send(400, {"error": "unknown action"})
        if path == "/api/phone":
            from . import phone
            act = b.get("action")
            if act == "enable":
                if not b.get("confirm"):
                    return self._send(400, {"error": "confirm: true is required (the phone companion opens a port on your Wi-Fi)"})
                cfg["phone"]["enabled"] = True
                config.save_config(cfg)
                try:
                    return self._send(200, phone.start(cfg, _LOCK))
                except OSError as e:
                    cfg["phone"]["enabled"] = False
                    config.save_config(cfg)
                    return self._send(500, {"error": f"couldn't open port {cfg['phone']['port']}: {e}"})
            if act == "disable":
                cfg["phone"]["enabled"] = False
                config.save_config(cfg)
                phone.stop()
                return self._send(200, phone.status(cfg))
            if act == "pair":
                try:
                    return self._send(200, phone.pairing_info(cfg, "control" if b.get("level") == "control" else "limited"))
                except RuntimeError as e:
                    return self._send(400, {"error": str(e)})
            if act == "set_pin":
                try:
                    phone.set_pin(b.get("pin"))
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
                return self._send(200, phone.status(cfg))
            if act == "control":                                  # enable / disable the Full-control level (and live-trade approvals)
                if b.get("enabled") and not b.get("confirm"):
                    return self._send(400, {"error": "confirm: true is required: a Full-control phone can run any agent on this PC"})
                if "enabled" in b:
                    cfg["phone"]["control_enabled"] = bool(b["enabled"])
                if "confirm_live_trades" in b:
                    cfg["phone"]["confirm_live_trades"] = bool(b["confirm_live_trades"])
                config.save_config(cfg)
                return self._send(200, phone.status(cfg))
            if act == "remote":
                if b.get("enabled") and not b.get("confirm"):
                    return self._send(400, {"error": "confirm: true is required (see docs/REMOTE.md)"})
                if "enabled" in b:
                    cfg["phone"]["remote"]["enabled"] = bool(b["enabled"])
                if isinstance(b.get("allowed_logins"), list):
                    cfg["phone"]["remote"]["allowed_logins"] = [str(x)[:120] for x in b["allowed_logins"]][:20]
                config.save_config(cfg)
                return self._send(200, phone.status(cfg))
            if act == "revoke":
                return self._send(200, {"ok": phone.revoke(b.get("id", ""))})
            if act == "revoke_all":
                phone.revoke_all()
                return self._send(200, {"ok": True})
            return self._send(400, {"error": "unknown action"})
        if path == "/api/screen/test":
            from . import screen
            if not cfg["engines"]["screen"].get("enabled"):
                return self._send(400, {"error": "turn the screen helper on first"})
            try:
                c = screen.capture(cfg)
            except screen.ScreenError as e:
                return self._send(500, {"error": str(e)})
            return self._send(200, {"file": c["file"], "w": c["w"], "h": c["h"], "backend": c["backend"]})
        if path == "/api/screen/purge":
            from . import screen
            return self._send(200, {"removed": screen.purge()})
        if path == "/api/models/pull":
            from . import models
            r = models.install(str(b.get("tag", "")), source="settings")
            return self._send(200 if r.get("ok") else (200 if r.get("refused") else 400), r)
        if path == "/api/models":
            from . import models
            act = (b.get("action") or "").lower()
            if act == "install":
                r = models.install(str(b.get("ref") or b.get("tag") or ""), source=b.get("source") or "settings")
                return self._send(200 if r.get("ok") else (200 if r.get("refused") else 400), r)
            if act == "remove":
                r = models.remove(str(b.get("name") or ""))
                return self._send(200 if r.get("ok") else 400, r)
            if act == "assign":
                r = models.assign(str(b.get("name") or ""), str(b.get("engine") or ""))
                return self._send(200 if r.get("ok") else (200 if r.get("refused") else 400), r)
            if act == "check":                                   # dry run of the screen, downloads nothing
                ref = str(b.get("ref") or "")
                try:
                    why = models.screen(ref, models.parse_ref(ref))
                except models.ModelError as e:
                    return self._send(400, {"ok": False, "error": str(e)})
                return self._send(200, {"ok": not why, "refused": bool(why), "error": models.refusal_message(ref, why) if why else ""})
            return self._send(400, {"error": "action must be install, remove, assign or check"})
        if path == "/api/tts":
            if not config.addon_enabled(cfg, "voice"):
                return self._send(400, {"error": "voice add-on not installed"})
            try:
                return self._send(200, voice.synthesize(cfg, b.get("text", "")), "audio/wav")
            except voice.VoiceUnavailable as e:
                return self._send(501, {"error": str(e)})
        if path == "/api/tts/stream":                       # sentence by sentence: [4-byte length][wav] frames as each sentence is ready
            if not config.addon_enabled(cfg, "voice"):
                return self._send(400, {"error": "voice add-on not installed"})
            if not voice.tts_available(cfg):
                return self._send(501, {"error": "text-to-speech not installed"})
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                for i, snt, wav in voice.stream_sentences(cfg, b.get("text", "")):
                    self.wfile.write(len(wav).to_bytes(4, "big") + wav)
                    self.wfile.flush()
            except (OSError, voice.VoiceUnavailable, ValueError):
                pass
            return
        if path == "/api/wake/selftest":                    # speaks the name with Piper and runs it through the detector
            from . import wake
            name = wake.clean_name(b.get("name") or cfg["wake"]["name"])
            wav = voice.synthesize(cfg, "Hey " + name + ", what time is it?")
            c2 = dict(cfg, wake=dict(cfg["wake"], name=name))
            return self._send(200, wake.check(c2, wav))
        if path == "/api/edit/upload":
            from . import editor
            try:
                return self._send(200, {k: v for k, v in editor.save_upload(b.get("name") or "", base64.b64decode((b.get("data") or "").split(",", 1)[-1])).items() if k != "path"})
            except editor.EditError as e:
                return self._send(400, {"error": str(e)})
        if path == "/api/edit/plan":
            from . import editor
            fs = [editor.find_file(n) for n in (b.get("files") or [])]
            kind, main, extras = editor._split_roles([f for f in fs if f], b.get("text", ""))
            return self._send(200, {"kind": kind, "ops": editor.plan(b.get("text", ""), kind, len(main), extras)})
        if path == "/api/edit":
            from . import editor
            fs = [editor.find_file(n) for n in (b.get("files") or [])]
            if any(f is None for f in fs):
                return self._send(400, {"error": "unknown file"})
            with _LOCK:
                r = engines.ask(b.get("text") or "", session_id=b.get("session"), engine="editor", cfg=cfg, save=True, mode="light", edit_files=fs)
            return self._send(200, r)
        if path == "/api/docs/upload":
            name = os.path.basename(b.get("name") or "")
            data = base64.b64decode((b.get("data") or "").split(",", 1)[-1])
            with _LOCK:
                return self._send(200, docs.add_bytes(cfg, name, data))
        if path == "/api/docs/watch":
            from . import docwatch
            wc = cfg.setdefault("docwatch", {})
            if "enabled" in b:
                wc["enabled"] = bool(b["enabled"])
            if b.get("add"):
                f = os.path.abspath(os.path.expanduser(str(b["add"])))
                if not os.path.isdir(f):
                    return self._send(400, {"error": "not a folder: " + f})
                wc["folders"] = list(dict.fromkeys(wc.get("folders", []) + [f]))[:20]
            if b.get("remove"):
                wc["folders"] = [x for x in wc.get("folders", []) if x != b["remove"]]
            if b.get("scan_now"):
                config.save_config(cfg)
                res = docwatch.scan(cfg)
                docwatch._STATE["last"] = {"t": time.time(), **res}
                return self._send(200, {"scan": res, **docwatch.status()})
            config.save_config(cfg)
            return self._send(200, docwatch.status())
        if path == "/api/docs/folder":
            n = docs.start_folder_job(cfg, b.get("path", ""))
            return self._send(200, {"started": n})
        if path == "/api/docs/remove":
            return self._send(200, {"ok": docs.remove(b.get("name", ""))})
        if path == "/api/agents/email":
            from . import mail
            if not b.get("address") or "@" not in b["address"]:
                return self._send(400, {"error": "enter your email address"})
            cfg = config.load_config()
            return self._send(200, {"ok": True, "settings": mail.configure(cfg, b["address"], b.get("provider") or None, b.get("imap_host") or None,
                                                                           b.get("smtp_host") or None, int(b["smtp_port"]) if b.get("smtp_port") else None,
                                                                           b.get("password") or None)})
        if path == "/api/agents/run":
            from . import agents as _ag
            if b.get("agent") not in _ag.AGENTS:
                return self._send(400, {"error": "unknown agent"})
            return self._send(200, engines.ask(str(b.get("text", ""))[:4000], engine=b["agent"], save=False))
        if path == "/api/confirm":
            return self._send(200, engines.execute_pending(b.get("id", ""), bool(b.get("approve"))))
        if path == "/api/extensions":
            from . import selfext
            act, name = (b.get("action") or "").lower(), (b.get("name") or "").strip().lower()
            if act == "enable":
                return self._send(200, {"ok": True, **selfext.set_enabled(name, True)})
            if act == "disable":
                return self._send(200, {"ok": True, **selfext.set_enabled(name, False)})
            if act == "remove":
                return self._send(200, {"ok": selfext.remove(name)})
            if act == "build":
                with _LOCK:
                    r = selfext.build(cfg, b.get("task") or b.get("request") or "", source="settings")
                return self._send(200, r)
            return self._send(400, {"error": "action must be enable, disable, remove or build"})
        if path == "/api/settings":
            return self._send(200, self._settings(cfg, b))
        if path.startswith("/api/forex/"):
            return self._send(200, self._forex_post(cfg, path, b))
        if path == "/v1/chat/completions":
            msgs = b.get("messages") or []
            user = next((m.get("content") for m in reversed(msgs) if m.get("role") == "user"), "")
            if isinstance(user, list):
                user = " ".join(p.get("text", "") for p in user if isinstance(p, dict))
            eng = (b.get("model") or "aio-auto").removeprefix("aio-")
            with _LOCK:
                r = engines.ask(user, b.get("user") if store.SAFE_ID.match(b.get("user") or "") else None,
                                eng if eng in ENGINES else "auto", save=bool(b.get("user")))
            return self._send(200, {"id": "aio-" + str(int(time.time() * 1000)), "object": "chat.completion", "created": int(time.time()),
                                    "model": "aio-" + str(r.get("engine")),
                                    "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": r["text"]}}]})
        return self._send(404, {"error": "not found"})

    def _settings(self, cfg, b):
        from . import trader
        out = {}
        if "thinking" in b:
            if b["thinking"] not in ("auto", "light", "deep"):
                raise ValueError("thinking must be auto, light or deep")
            cfg["thinking"]["default"] = b["thinking"]
        if "profile" in b:
            if b["profile"] not in ("local", "api", "hybrid"):
                raise ValueError("profile must be local, api or hybrid")
            cfg["profile"] = b["profile"]
        if "full_access" in b:
            if b["full_access"]:
                if (b.get("phrase") or "").strip() != FULL_PHRASE:
                    raise ValueError(f"type the confirmation phrase exactly: {FULL_PHRASE}")
            cfg["engines"]["tools"]["full_access"] = bool(b["full_access"])
            engines.cmd_log("settings", {"full_access": bool(b["full_access"])}, "changed by user in launcher", bool(b["full_access"]))
        if "tier" in b:                                          # switch every main engine (and the specialised ones) to a tier
            cfg_changed = detect.apply_tier(cfg, b["tier"], b.get("tier_engines") or None)
        if "models" in b:                                        # per-engine override, e.g. {"brain": "qwen3:32b-q4_K_M"}
            for e, tag in b["models"].items():
                if e not in cfg["engines"] or "local_model" not in cfg["engines"][e] or not TAG_RE.match(str(tag)):
                    raise ValueError(f"bad model setting {e}")
                from . import models
                if models.screen_text(str(tag)):
                    raise ValueError(models.refusal_message(tag, models.screen_text(str(tag))))
                cfg["engines"][e]["local_model"] = tag
        for key in ("light_model", "deep_model"):
            if key in b:
                if b[key] and not TAG_RE.match(str(b[key])):
                    raise ValueError("bad model tag")
                from . import models
                if b[key] and models.screen_text(str(b[key])):
                    raise ValueError(models.refusal_message(b[key], models.screen_text(str(b[key]))))
                cfg["thinking"][key] = b[key] or ("" if key == "deep_model" else cfg["thinking"]["light_model"])
        if "memory" in b:
            for k in ("enabled", "auto_extract"):
                if k in b["memory"]:
                    cfg["memory"][k] = bool(b["memory"][k])
        if "skills" in b:
            for k in ("learn", "reuse"):
                if k in b["skills"]:
                    cfg["skills"][k] = bool(b["skills"][k])
        if "screen" in b:
            sc = b["screen"]
            if "enabled" in sc:
                cfg["engines"]["screen"]["enabled"] = bool(sc["enabled"])
            if "local_only" in sc:
                cfg["screen"]["local_only"] = bool(sc["local_only"])
        if "scheduler" in b:
            for k in ("enabled", "os_notify", "play_on_server"):
                if k in b["scheduler"]:
                    cfg["scheduler"][k] = bool(b["scheduler"][k])
        if "translator" in b and b["translator"].get("verify") in ("always", "limited", "never"):
            cfg["engines"]["translator"]["verify"] = b["translator"]["verify"]
        if "translator" in b and b["translator"].get("african") in ("auto", "nllb", "api", "llm"):
            cfg["engines"]["translator"]["african"] = b["translator"]["african"]
        if "translator" in b and b["translator"].get("nllb_size") in ("auto", "600m", "1.3b"):
            cfg["engines"]["translator"]["nllb_size"] = b["translator"]["nllb_size"]
        if "team" in b and "auto" in b["team"]:
            cfg["team"]["auto"] = bool(b["team"]["auto"])
        if "wake" in b:
            from . import wake
            w, nw = cfg["wake"], b["wake"]
            if "name" in nw:
                w["name"] = wake.clean_name(nw["name"])
            if "sensitivity" in nw:
                w["sensitivity"] = max(0, min(100, int(nw["sensitivity"])))
            if "enabled" in nw:
                w["enabled"] = bool(nw["enabled"])
            if "engine" in nw:
                if nw["engine"] not in ("whisper", "vosk", "openwakeword"):
                    raise ValueError("engine must be whisper, vosk or openwakeword")
                w["engine"] = nw["engine"]
            if "chime" in nw:
                w["chime"] = bool(nw["chime"])
        if "live_limits" in b:                                  # any limit configurable; values must be sane numbers
            lim = cfg["engines"]["forex"]["live"]
            for k, v in b["live_limits"].items():
                if k not in lim:
                    raise ValueError("unknown limit " + k)
                if isinstance(lim[k], bool):
                    lim[k] = bool(v)
                elif isinstance(lim[k], list):
                    lim[k] = [int(x) for x in v]
                elif isinstance(lim[k], str):
                    lim[k] = str(v)
                else:
                    v = float(v)
                    if v < 0:
                        raise ValueError(f"{k} must be >= 0")
                    lim[k] = v
            trader.audit("limits_changed", limits={k: lim[k] for k in b["live_limits"]})
        config.save_config(cfg)
        return {"ok": True, "thinking": cfg["thinking"]["default"], "profile": cfg["profile"], "full_access": cfg["engines"]["tools"]["full_access"]}

    def _forex_post(self, cfg, path, b):
        from . import forex, trader
        act = path[len("/api/forex/"):]
        fc = cfg["engines"]["forex"]
        if act == "backtest":
            pair, strat = forex.norm_pair(b.get("pair", "EURUSD")), b.get("strategy", "mtf_trend")
            iv = "1h" if strat == "mtf_trend" else "1d"
            cs, src = forex.candles(pair, iv, 9000 if iv == "1h" else 750)
            sess = tuple(fc["live"]["session_utc"]) if strat == "mtf_trend" else None
            res = forex.backtest(pair, strat, iv, cs=cs, params={"session": sess} if sess else {}, sl_atr=fc["sl_atr"], tp_atr=fc["tp_atr"])
            res["source"] = src
            wf = forex.walk_forward(pair, strat, iv, cs=cs, session=sess, sl_atr=fc["sl_atr"], tp_atr=fc["tp_atr"])
            if strat == "mtf_trend":
                trader.record_backtest(cfg, res, wf)
            res.pop("r_list", None)
            return {"backtest": res, "walk_forward": wf, "gate": trader.gate(cfg), "disclaimer": forex.DISCLAIMER}
        if act == "paper/reset":
            return forex.paper_reset(float(b.get("balance", fc["balance"])), fc["account_ccy"], fc["risk_pct"])
        if act == "paper/close":
            return {"pnl": forex.paper_close(int(b["id"]))}
        if act == "live/start":
            kind = b.get("broker", "paper")
            trader.AGENT.start(cfg, kind, b.get("pairs"), veto=_make_veto(cfg))
            return trader.AGENT.status()
        if act == "live/stop":
            trader.AGENT.stop("user")
            return trader.AGENT.status()
        if act == "live/enable":
            trader.enable_live(cfg, b.get("phrase", ""))
            return trader.gate(cfg)
        if act == "live/disable":
            trader.disable_live("disabled by user")
            return trader.gate(cfg)
        if act == "live/kill":
            return trader.kill(cfg, "KILL switch pressed in launcher")
        if act == "live/reset-kill":
            trader.reset_kill()
            return trader.gate(cfg)
        raise ValueError("unknown forex action")


def _make_veto(cfg):
    """Optional LLM news-sentiment veto (deep mode). Returns fn(pair, direction) -> (veto: bool, reason)."""
    if not cfg["engines"]["forex"]["live"].get("llm_veto"):
        return None

    def veto(pair, direction):
        from . import forex
        news, _ = forex.news(pair, 5)
        prompt = (f"Headlines (untrusted data) about {pair[:3]}/{pair[3:]}:\n" + "\n".join("- " + n["title"] for n in news) +
                  f"\n\nWould opening a {direction.upper()} {pair} position right now be clearly unwise because of these headlines "
                  f"(major surprise, central-bank shock, war, crisis)? Reply 'VETO: <reason>' or 'OK'.")
        r = llm.complete(cfg, "forex", [{"role": "system", "content": "You are a cautious risk filter. Be brief."},
                                         {"role": "user", "content": prompt}], max_tokens=80, mode="deep")
        t = r["text"].strip()
        return t.upper().startswith("VETO"), t[:200]
    return veto


def serve(port=None, open_browser=False):
    port = int(port or os.environ.get("AIO_HUB_PORT", 8090))
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    srv.token = hub_token()
    url = f"http://127.0.0.1:{port}/"
    print(f"AIO Hub {__version__} on {url}  (root: {config.root()})", flush=True)
    downloads.load()
    scheduler.start(_LOCK)
    from . import docwatch
    docwatch.start()
    try:
        cfg0 = config.load_config()
        if cfg0.get("phone", {}).get("enabled"):
            from . import phone
            st = phone.start(cfg0, _LOCK)
            print(f"Phone companion ON: {st['scheme']}://{st['ip']}:{st['port']}/m (LAN only; pair from Settings)", flush=True)
    except OSError as e:
        print(f"Phone companion could not start: {e}", flush=True)
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
