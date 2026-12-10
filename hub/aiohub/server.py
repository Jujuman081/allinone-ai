"""Local web launcher + JSON API + OpenAI-compatible endpoint. Binds to 127.0.0.1 only; POST calls need the
per-install token (injected into the page it serves), and the Host header must be local (blocks DNS rebinding)."""
import json, os, secrets, threading, time, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from . import __version__, ENGINES, config, detect, engines, router, store

WEB = os.path.join(config.HUB_DIR, "web")
_LOCK = threading.Lock()   # one model job at a time keeps an 8B box responsive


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


def status_payload():
    cfg = config.load_config()
    api = config.api_settings()
    eng = []
    for e in ENGINES:
        ec = cfg["engines"][e]
        eng.append({"name": e, "help": router.ENGINE_HELP[e], "mode": ec.get("mode") or cfg["profile"],
                    "local_model": ec["local_model"], "api_model": ec.get("api_model") or
                    (api["reasoning_model"] if e == "reasoning" else api["model"]) if api["key"] else "",
                    "runtime": ("openclaw" if e == "brain" and engines.openclaw_available(cfg) else "direct")})
    return {"version": __version__, "root": config.root(), "profile": cfg["profile"], "engines": eng,
            "checks": detect.checks(cfg), "portable": os.environ.get("AIO_PORTABLE") == "1"}


class H(BaseHTTPRequestHandler):
    server_version = "AIOHub/" + __version__

    def log_message(self, fmt, *a):
        if os.environ.get("AIO_HUB_DEBUG"):
            super().log_message(fmt, *a)

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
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

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 2_000_000:
            raise ValueError("body too large")
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "bad host"})
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            with open(os.path.join(WEB, "index.html"), encoding="utf-8") as f:
                page = f.read().replace("__AIO_TOKEN__", self.server.token)
            return self._send(200, page.encode(), "text/html; charset=utf-8")
        if path == "/health":
            return self._send(200, {"ok": True, "version": __version__})
        if not self._auth():
            return self._send(401, {"error": "token required"})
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
        if path == "/v1/models":
            return self._send(200, {"object": "list", "data": [{"id": "aio-" + e, "object": "model"} for e in ("auto",) + ENGINES]})
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._host_ok():
            return self._send(403, {"error": "bad host"})
        if not self._auth():
            return self._send(401, {"error": "token required"})
        path = self.path.split("?")[0]
        try:
            b = self._body()
        except ValueError as e:
            return self._send(400, {"error": str(e)})
        if path == "/api/chat":
            msg = (b.get("message") or "").strip()
            if not msg:
                return self._send(400, {"error": "empty message"})
            with _LOCK:
                r = engines.ask(msg, b.get("session"), b.get("engine") or "auto", b.get("skill") or None)
            return self._send(200, r)
        if path == "/api/route":
            e, why = router.route(config.load_config(), b.get("message", ""), use_llm="never")
            return self._send(200, {"engine": e, "reason": why})
        if path == "/api/session/delete":
            return self._send(200, {"ok": store.delete_session(b.get("id", ""))})
        if path == "/api/memory":
            ok, msg = store.remember(b.get("text", ""))
            return self._send(200 if ok else 400, {"ok": ok, "message": msg})
        if path == "/v1/chat/completions":
            msgs = b.get("messages") or []
            user = next((m.get("content") for m in reversed(msgs) if m.get("role") == "user"), "")
            if isinstance(user, list):
                user = " ".join(p.get("text", "") for p in user if isinstance(p, dict))
            eng = (b.get("model") or "aio-auto").removeprefix("aio-")
            with _LOCK:
                r = engines.ask(user, b.get("user") if store.SAFE_ID.match(b.get("user") or "") else None,
                                eng if eng in ENGINES else "auto", save=bool(b.get("user")))
            return self._send(200, {"id": "aio-" + str(int(time.time() * 1000)), "object": "chat.completion",
                                    "created": int(time.time()), "model": "aio-" + str(r.get("engine")),
                                    "choices": [{"index": 0, "finish_reason": "stop",
                                                 "message": {"role": "assistant", "content": r["text"]}}]})
        return self._send(404, {"error": "not found"})


def serve(port=None, open_browser=False):
    port = int(port or os.environ.get("AIO_HUB_PORT", 8090))
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    srv.token = hub_token()
    url = f"http://127.0.0.1:{port}/"
    print(f"AIO Hub {__version__} on {url}  (root: {config.root()})", flush=True)
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
