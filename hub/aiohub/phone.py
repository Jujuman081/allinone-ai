"""Phone companion: use your hub from a phone on the same Wi-Fi (voice and chat), OFF by default.
It is a second, much smaller server (so the main launcher keeps listening on 127.0.0.1 only):
  * LAN only: requests from non-private addresses are refused; nothing is exposed to the internet and no cloud relay is used.
  * Pairing: Settings -> Phone companion shows a QR code with a one-time code (valid 5 minutes, single use). The phone swaps it for a
    long device token (stored hashed on the PC, shown once). Devices can be revoked any time. 5 wrong codes lock pairing for a minute.
  * Limited powers: the phone can chat, ask by voice, hear replies, see notifications and your schedule. It can NOT use the shell/tools,
    the browser, the screen helper, the image maker, Full PC access, live trading controls or settings. Scheduled/voice requests from the
    phone run with read-only agents.
  * HTTPS with a self-signed certificate (openssl when present, otherwise a built-in pure-Python generator; needed for the phone's microphone button)
    and the page uses the phone's own recorder app for voice (file capture), which works without HTTPS.
  * Every request is logged (device, path, IP - never message text) in data/logs/phone.log.
  * FULL CONTROL (second pairing level, off until you enable it and set a PIN): that phone can run any agent (tools, browser, forex, team),
    watch the live activity stream, use the live call mode, see the same chat history as the desktop and answer approve/deny prompts for
    destructive actions (and, if you turn it on, every live trade). It still cannot change settings, enable live trading or Full PC access.
  * REMOTE (off by default): requests that arrive through a tunnel you set up (Tailscale serve / Cloudflare Tunnel add X-Forwarded-For style headers)
    are accepted only when Remote access is on, only for Full-control phones, only after the PIN, rate limited. The main launcher API is never served here."""
import base64, collections, copy, hashlib, ipaddress, json, os, re, secrets, shutil, socket, ssl, subprocess, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from . import __version__, config

_LOCK = threading.RLock()
_SRV = {"srv": None, "thread": None, "scheme": "http", "port": None, "lock": None}
FAILS = {}                       # ip -> [count, locked_until]
PAIR_TTL = 300
LAN_NETS = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")]   # RFC 1918 + IPv6 unique-local only
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
SAFE_NAME = re.compile(r"^[A-Za-z0-9._\-]{1,120}$")


def _path():
    return os.path.join(config.data_dir("config"), "phone.json")


def _load():
    try:
        with open(_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"devices": [], "pair": None}


def _save(st):
    with open(_path(), "w", encoding="utf-8") as f:
        json.dump(st, f, indent=1)
    try:
        os.chmod(_path(), 0o600)
    except OSError:
        pass


def _h(token):
    return hashlib.sha256(token.encode()).hexdigest()


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def _log(device, method, path, ip, code):
    try:
        d = config.data_dir("logs")
        with open(os.path.join(d, "phone.log"), "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {ip} {device or '-'} {method} {path.split('?')[0]} {code}\n")
    except OSError:
        pass


# ------------------------------------------------------------------ devices and pairing
def devices():
    return [{**{k: d[k] for k in ("id", "name", "created", "last_seen", "ip")}, "level": d.get("level", "limited")} for d in _load()["devices"]]


PIN_FAILS = {}                   # key -> [count, locked_until]
RATE = collections.defaultdict(collections.deque)
PENDING_LIVE = {}                # approval id -> {"summary","exp","decision","ev"}  (live trades waiting for the phone)
JOBS = {}                        # async ask jobs
_PIN_ITER = 200_000


def begin_pairing(level="limited"):
    st = _load()
    code = "".join(secrets.choice(ALPHABET) for _ in range(8))
    st["pair"] = {"hash": _h(code), "exp": time.time() + PAIR_TTL, "level": "control" if level == "control" else "limited"}
    _save(st)
    return code


def _pin_hash(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), _PIN_ITER).hex()


def set_pin(pin):
    pin = str(pin or "").strip()
    if not re.fullmatch(r"\d{6,12}", pin):
        raise ValueError("The PIN must be 6 to 12 digits.")
    st = _load()
    salt = secrets.token_hex(16)
    st["pin"] = {"salt": salt, "hash": _pin_hash(pin, salt)}
    for d in st["devices"]:
        d.pop("unlocked_until", None)                   # changing the PIN locks every phone again
    _save(st)


def has_pin():
    return bool(_load().get("pin"))


def check_pin(pin, key):
    """True/False; False + lock-out after 5 wrong tries (5 minutes), per key (device id or address)."""
    now = time.time()
    f = PIN_FAILS.setdefault(key, [0, 0])
    if f[1] > now:
        return False
    st = _load()
    p = st.get("pin")
    ok = bool(p) and secrets.compare_digest(p["hash"], _pin_hash(str(pin or ""), p["salt"]))
    if ok:
        PIN_FAILS.pop(key, None)
        return True
    f[0] += 1
    if f[0] >= 5:
        f[0], f[1] = 0, now + 300
    return False


def pin_locked(key):
    f = PIN_FAILS.get(key)
    return bool(f and f[1] > time.time())


def complete_pairing(code, name, ip, pin=None, remote=False):
    now = time.time()
    f = FAILS.setdefault(ip, [0, 0])
    if f[1] > now:
        return None, "Too many wrong codes. Wait a minute and try again."
    st = _load()
    p = st.get("pair")
    code = re.sub(r"[^A-Z0-9]", "", (code or "").upper())
    if not p or p["exp"] < now or not secrets.compare_digest(p["hash"], _h(code)):
        f[0] += 1
        if f[0] >= 5:
            f[0], f[1] = 0, now + 60
        return None, "That code is wrong or has expired. Make a new QR code on the PC."
    level = p.get("level", "limited")
    if remote and level != "control":
        return None, "Only Full-control phones can pair remotely."
    if level == "control":
        if not config.load_config().get("phone", {}).get("control_enabled") or not st.get("pin"):
            return None, "Full control is not enabled on the PC."
        if not check_pin(pin, "pair:" + ip):
            return None, "Wrong PIN." if not pin_locked("pair:" + ip) else "Too many wrong PINs. Wait 5 minutes."
    token = secrets.token_urlsafe(32)
    dev = {"id": "p" + secrets.token_hex(3), "name": (name or "Phone")[:40], "hash": _h(token), "created": now, "last_seen": now, "ip": ip, "level": level}
    if level == "control":
        dev["unlocked_until"] = now + 3600 * float(config.load_config().get("phone", {}).get("unlock_hours", 12))
    st["devices"].append(dev)
    st["pair"] = None                                   # single use
    _save(st)
    FAILS.pop(ip, None)
    return {"token": token, "device": dev["id"], "name": dev["name"], "level": level}, ""


def unlock(dev, pin, hours):
    key = "dev:" + dev["id"]
    if pin_locked(key):
        return False, "Too many wrong PINs. Wait 5 minutes."
    if not check_pin(pin, key):
        return False, "Wrong PIN." if not pin_locked(key) else "Too many wrong PINs. Wait 5 minutes."
    st = _load()
    for d in st["devices"]:
        if d["id"] == dev["id"]:
            d["unlocked_until"] = time.time() + 3600 * hours
    _save(st)
    return True, ""


def is_control(dev):
    return bool(dev) and dev.get("level") == "control" and config.load_config().get("phone", {}).get("control_enabled", False)


def is_unlocked(dev):
    return is_control(dev) and dev.get("unlocked_until", 0) > time.time()


def revoke(dev_id):
    st = _load()
    n = len(st["devices"])
    st["devices"] = [d for d in st["devices"] if d["id"] != dev_id]
    _save(st)
    return n != len(st["devices"])


def revoke_all():
    st = _load()
    st["devices"], st["pair"] = [], None
    _save(st)


def auth(token):
    if not token:
        return None
    h = _h(token)
    st = _load()
    for d in st["devices"]:
        if secrets.compare_digest(d["hash"], h):
            if time.time() - d.get("last_seen", 0) > 60:
                d["last_seen"] = time.time()
                _save(st)
            return d
    return None


# ------------------------------------------------------------------ certificate / QR
def _openssl():
    for c in (shutil.which("openssl"), r"C:\Program Files\Git\usr\bin\openssl.exe", r"C:\Program Files (x86)\Git\usr\bin\openssl.exe"):
        if c and os.path.exists(c):
            return c


def cert_files():
    d = os.path.join(config.data_dir("config"), "phone-cert")
    return d, os.path.join(d, "cert.pem"), os.path.join(d, "key.pem")


def ensure_cert(ip):
    """Self-signed cert for the phone page: `openssl` when present, otherwise the pure-Python ECDSA generator (pycert.py).
    Regenerated when the PC's LAN address changed (the certificate names the address)."""
    d, crt, key = cert_files()
    meta = os.path.join(d, "ip.txt")
    if os.path.exists(crt) and os.path.exists(key):
        try:
            if open(meta).read().strip() == ip:
                return crt, key
        except OSError:
            pass
    os.makedirs(d, exist_ok=True)
    exe = _openssl()
    made = False
    if exe:
        san = f"subjectAltName=IP:{ip},IP:127.0.0.1,DNS:localhost"
        try:
            subprocess.run([exe, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", crt, "-days", "825",
                            "-subj", "/CN=AIO Hub (JUJUMAN)", "-addext", san], check=True, capture_output=True, timeout=60)
            made = True
        except Exception:
            made = False
    if not made:
        try:
            from . import pycert
            ips = tuple(dict.fromkeys([i for i in (ip, "127.0.0.1") if i]))
            c, k, _ = pycert.make_self_signed(ips=ips)
            with open(crt, "w") as f:
                f.write(c)
            with open(key, "w") as f:
                f.write(k)
            made = True
        except Exception:
            return None
    try:
        os.chmod(key, 0o600)
        with open(meta, "w") as f:
            f.write(ip or "")
    except OSError:
        pass
    return crt, key


def qr_svg(url):
    import sys
    sys.path.insert(0, os.path.join(config.HUB_DIR, "vendor"))
    import segno
    return segno.make(url, error="m").svg_inline(scale=5, border=2, dark="#0b0f1a", light="#ffffff")


# ------------------------------------------------------------------ status / lifecycle
def status(cfg=None):
    cfg = cfg or config.load_config()
    pc = cfg.get("phone", {})
    return {"enabled": bool(pc.get("enabled")), "running": bool(_SRV["srv"]), "port": _SRV["port"] or int(pc.get("port", 8091)),
            "scheme": _SRV["scheme"], "ip": lan_ip(), "devices": devices(), "https_possible": True,
            "allowed_engines": pc.get("allowed_engines", []), "control_enabled": bool(pc.get("control_enabled")), "has_pin": has_pin(),
            "confirm_live_trades": bool(pc.get("confirm_live_trades")), "remote": dict(pc.get("remote", {})),
            "pending_live": len([1 for v in PENDING_LIVE.values() if v["decision"] is None and v["exp"] > time.time()])}


def pairing_info(cfg=None, level="limited"):
    cfg = cfg or config.load_config()
    if not _SRV["srv"]:
        raise RuntimeError("The phone companion is off. Turn it on first.")
    if level == "control":
        if not cfg.get("phone", {}).get("control_enabled"):
            raise RuntimeError("Turn on Full control first (Settings → Phone companion).")
        if not has_pin():
            raise RuntimeError("Set a control PIN first (6-12 digits).")
    code = begin_pairing(level)
    host = lan_ip() if cfg.get("phone", {}).get("bind", "0.0.0.0") != "127.0.0.1" else "127.0.0.1"
    url = f"{_SRV['scheme']}://{host}:{_SRV['port']}/m/#pair={code}" + ("&level=control" if level == "control" else "")
    return {"url": url, "code": code, "expires_s": PAIR_TTL, "svg": qr_svg(url), "scheme": _SRV["scheme"], "host": host, "port": _SRV["port"], "level": level}


# ------------------------------------------------------------------ approvals that travel to the phone (live trades)
def request_live_approval(summary, timeout=None):
    """Block until a Full-control phone approves or denies (True/False). Timeout or no phone = False (the trade is skipped)."""
    cfg = config.load_config()
    timeout = float(timeout or cfg.get("phone", {}).get("approval_timeout_s", 120))
    if not _SRV["srv"] or not any(is_control(d) for d in _load()["devices"]):
        return False
    aid = "lt" + secrets.token_hex(4)
    ev = threading.Event()
    PENDING_LIVE[aid] = {"summary": summary[:400], "exp": time.time() + timeout, "decision": None, "ev": ev}
    from . import activity
    activity.emit("approval", id=aid, tool="live trade", summary=summary[:400], exp=time.time() + timeout)
    try:
        from . import webpush
        webpush.notify_all("Approve live trade?", summary[:120], {"approval": aid})
    except Exception:
        pass
    ev.wait(timeout)
    d = PENDING_LIVE.pop(aid, {}).get("decision")
    return bool(d)


def resolve_live(aid, approve):
    p = PENDING_LIVE.get(aid)
    if not p or p["exp"] < time.time() or p["decision"] is not None:
        return False
    p["decision"] = bool(approve)
    p["ev"].set()
    return True


def pending_list():
    from . import engines
    now = time.time()
    out = []
    for pid, p in list(engines.PENDING.items()):
        if p["exp"] > now:
            out.append({"id": pid, "tool": p["name"], "summary": config.redact(json.dumps(p["args"], default=str))[:400], "exp": p["exp"]})
    for aid, p in list(PENDING_LIVE.items()):
        if p["decision"] is None and p["exp"] > now:
            out.append({"id": aid, "tool": "live trade", "summary": p["summary"], "exp": p["exp"]})
    return out


def start(cfg, lock=None):
    pc = cfg.get("phone", {})
    if _SRV["srv"]:
        return status(cfg)
    bind, port = pc.get("bind", "0.0.0.0"), int(pc.get("port", 8091))
    srv = ThreadingHTTPServer((bind, port), Handler)
    srv.daemon_threads = True
    scheme = "http"
    if pc.get("https", "auto") in ("auto", True, "on", "true"):
        cf = ensure_cert(lan_ip())
        if cf:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(cf[0], cf[1])
            srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
            scheme = "https"
    _SRV.update(srv=srv, scheme=scheme, port=srv.server_address[1], lock=lock)
    t = threading.Thread(target=srv.serve_forever, daemon=True, name="aio-phone")
    t.start()
    _SRV["thread"] = t
    threading.Thread(target=_push_loop, daemon=True, name="aio-push").start()
    return status(cfg)


def _push_loop():
    """Web Push (beta) for progress: a note when a run finishes and (rate limited) as steps complete. Quiet when nobody subscribed."""
    from . import activity, webpush
    seq, last = activity.latest_seq(), 0.0
    while _SRV["srv"]:
        try:
            evs = activity.since(seq, timeout=5.0)
        except Exception:
            time.sleep(2)
            continue
        for e in evs:
            seq = max(seq, e["seq"])
            k = e.get("kind")
            try:
                if k == "run_end":
                    webpush.notify_all("Finished" if e.get("state") == "done" else "Stopped", str(e.get("summary", ""))[:140], {"tag": "run"})
                elif k == "step" and time.time() - last > 10:
                    last = time.time()
                    webpush.notify_all("Working…", f"{e.get('engine', '')} step {e.get('step', '')}: {e.get('tool', '')}"[:140], {"tag": "step"})
            except Exception:
                pass


def stop():
    s = _SRV["srv"]
    if s:
        s.shutdown()
        s.server_close()
    _SRV.update(srv=None, thread=None, port=None)


def phone_cfg(cfg):
    """Config used for phone requests: only the allowed read-only agents, never Full PC access."""
    c = copy.deepcopy(cfg)
    allow = set(c.get("phone", {}).get("allowed_engines", []))
    for e, v in c["engines"].items():
        if e not in allow:
            v["enabled"] = False
    c["engines"]["tools"]["full_access"] = False
    return c


# ------------------------------------------------------------------ HTTP handler
FWD_HEADERS = ("x-forwarded-for", "forwarded", "cf-connecting-ip", "tailscale-user-login", "x-real-ip", "x-forwarded-host")
PWA_FILES = {"/m/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"), "/m/sw.js": ("sw.js", "text/javascript"),
             "/m/icon-192.png": ("icon-192.png", "image/png"), "/m/icon-512.png": ("icon-512.png", "image/png"),
             "/m/icon-maskable.png": ("icon-maskable.png", "image/png")}
WATCH_KINDS = {"run_start", "run_end", "step", "tool_call", "tool_result", "handoff", "file", "control", "notice", "stdout", "plan", "route",
               "browser_page", "browser_action", "forex", "approval", "frame", "shot", "tool", "memory", "team_plan", "team_step"}


def _rate_ok(key, limit, window=60.0):
    now = time.time()
    dq = RATE[key]
    while dq and dq[0] < now - window:
        dq.popleft()
    if len(dq) >= limit:
        return False
    dq.append(now)
    if len(RATE) > 2000:                         # forget idle keys
        for k in [k for k, v in RATE.items() if not v][:500]:
            RATE.pop(k, None)
    return True


def watch_view(ev, frames):
    """Trim an activity event for the phone (small, no thinking tokens, frames only when asked)."""
    k = ev.get("kind")
    if k not in WATCH_KINDS or (k == "frame" and not frames):
        return None
    out = {"seq": ev["seq"], "t": ev["t"], "run": ev.get("run"), "kind": k}
    for key, val in ev.items():
        if key in ("seq", "t", "run", "kind"):
            continue
        if isinstance(val, str):
            val = val if key == "jpg" else val[:1200]
        elif isinstance(val, (dict, list)):
            val = json.dumps(val, default=str)[:600]
        out[key] = val
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "AIOPhone/" + __version__
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    def _ip(self):
        return self.client_address[0]

    def _lan_ok(self):
        try:
            ip = ipaddress.ip_address(self._ip().split("%")[0])
            if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
                ip = ip.ipv4_mapped
            return ip.is_loopback or ip.is_link_local or any(ip in n for n in LAN_NETS)
        except ValueError:
            return False

    def _is_remote(self):
        return any(self.headers.get(h) for h in FWD_HEADERS)

    def _client_key(self):
        xf = (self.headers.get("X-Forwarded-For") or self.headers.get("CF-Connecting-IP") or "").split(",")[0].strip()
        return xf or self._ip()

    def _send(self, code, body, ctype="application/json", extra=None):
        data = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src 'self' data: blob:; "
                         "media-src 'self' blob: data:; connect-src 'self' ws: wss:; worker-src 'self'; manifest-src 'self'; frame-ancestors 'none'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)
        _log(getattr(self, "_devid", None), self.command, urlparse(self.path).path, self._ip(), code)   # never log the query: it can carry the token (SSE / WebSocket)

    def _dev(self):
        tok = self.headers.get("X-Phone-Token", "") or (parse_qs(urlparse(self.path).query).get("t") or [""])[0]
        d = auth(tok)
        self._devid = d["id"] if d else None
        return d

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 30_000_000:
            raise ValueError("too large")
        return json.loads(self.rfile.read(n) or b"{}")

    def _guard(self, method):
        cfg = config.load_config()
        pc = cfg.get("phone", {})
        remote = self._is_remote()
        if not remote and not self._lan_ok():
            self._send(403, {"error": "LAN only"})
            return False
        if not pc.get("enabled"):
            self._send(503, {"error": "phone companion is off"})
            return False
        key = ("r:" if remote else "l:") + self._client_key()
        if not _rate_ok(key, 90 if remote else 900):
            self._send(429, {"error": "too many requests, slow down"}, extra={"Retry-After": "30"})
            return False
        if remote:
            rc = pc.get("remote", {})
            if not rc.get("enabled"):
                self._send(403, {"error": "remote access is off"})
                return False
            who = self.headers.get("Tailscale-User-Login", "")
            allow = [a.lower() for a in rc.get("allowed_logins", []) if a]
            if allow and who.lower() not in allow:
                self._send(403, {"error": "this Tailscale user is not allowed"})
                return False
        return True

    # ---- access levels
    def _remote_gate(self, dev, path):
        """Remote requests: Full-control phones only, and only unlocked with the PIN (except the unlock call itself)."""
        if not self._is_remote():
            return True
        if not is_control(dev):
            self._send(403, {"error": "Remote access is only for Full-control phones."})
            return False
        if path not in ("/m/api/unlock", "/m/api/status") and not is_unlocked(dev):
            self._send(401, {"error": "locked: enter your PIN", "locked": True})
            return False
        return True

    def _need_control(self, dev):
        if not is_control(dev):
            self._send(403, {"error": "That needs a Full-control phone."})
            return False
        if not is_unlocked(dev):
            self._send(401, {"error": "locked: enter your PIN", "locked": True})
            return False
        return True

    def _ask_cfg(self, cfg, dev):
        return cfg if (is_control(dev) and is_unlocked(dev)) else phone_cfg(cfg)

    # ---- GET
    def do_GET(self):
        u = urlparse(self.path)
        p, q = u.path, parse_qs(u.query)
        if not self._guard("GET"):
            return
        if p in ("/", ""):
            return self._send(302, b"", "text/plain", {"Location": "/m/"})
        if p in ("/m", "/m/"):
            with open(os.path.join(config.HUB_DIR, "web", "phone.html"), encoding="utf-8") as f:
                return self._send(200, f.read().encode(), "text/html; charset=utf-8")
        if p in PWA_FILES:
            fn, ct = PWA_FILES[p]
            fp = os.path.join(config.HUB_DIR, "web", "pwa", fn)
            if os.path.isfile(fp):
                with open(fp, "rb") as f:
                    return self._send(200, f.read(), ct, {"Service-Worker-Allowed": "/m/"} if fn == "sw.js" else None)
        if p == "/m/ws":
            return self._websocket(q)
        dev = self._dev()
        if not dev:
            return self._send(401, {"error": "pair this phone first"})
        if not self._remote_gate(dev, p):
            return
        cfg = config.load_config()
        from . import scheduler
        if p == "/m/api/status":
            c = self._ask_cfg(cfg, dev)
            from . import router
            return self._send(200, {"name": dev["name"], "version": __version__, "engines": router.enabled_engines(c),
                                    "wake_name": cfg.get("wake", {}).get("name", "Nova"), "https": _SRV["scheme"] == "https",
                                    "tts": self._tts_ok(cfg), "stt": self._stt_ok(cfg), "level": "control" if is_control(dev) else "limited",
                                    "unlocked": is_unlocked(dev), "remote": self._is_remote(), "push": self._push_key()})
        if p == "/m/api/inbox":
            return self._send(200, scheduler.inbox(float((q.get("since") or ["0"])[0] or 0)))
        if p == "/m/api/schedules":
            return self._send(200, [scheduler.job_view(j) for j in scheduler.load_jobs()])
        from . import activity, store
        if p == "/m/api/events":                               # long-poll fallback for the watch stream
            if not self._need_control(dev):
                return
            since = int((q.get("since") or ["0"])[0] or 0)
            frames = (q.get("frames") or ["0"])[0] == "1"
            evs = [watch_view(e, frames) for e in activity.since(since, timeout=20.0)]
            evs = [e for e in evs if e]
            return self._send(200, {"events": evs[-200:], "latest": activity.latest_seq()})
        if p == "/m/api/watch":
            if not self._need_control(dev):
                return
            return self._watch(q)
        if p == "/m/api/pending":
            if not self._need_control(dev):
                return
            return self._send(200, pending_list())
        if p == "/m/api/sessions":
            if not self._need_control(dev):
                return
            return self._send(200, store.list_sessions(60))
        m = re.match(r"^/m/api/session/([A-Za-z0-9_-]{1,80})$", p)
        if m:
            if not self._need_control(dev):
                return
            return self._send(200, store.load_session(m.group(1)))
        m = re.match(r"^/m/api/job/([a-f0-9]{8,32})$", p)
        if m:
            j = JOBS.get(m.group(1))
            if not j or j["dev"] != dev["id"]:
                return self._send(404, {"error": "no such job"})
            return self._send(200, {"state": j["state"], "result": j.get("result"), "error": j.get("error")})
        m = re.match(r"^/m/api/(audio|image)/([^/]+)$", p)
        if m and SAFE_NAME.match(m.group(2)):
            kind = "audio" if m.group(1) == "audio" else "images"
            fp = os.path.join(config.root(), "data", "outputs", kind, m.group(2))
            if os.path.isfile(fp):
                with open(fp, "rb") as f:
                    return self._send(200, f.read(), "audio/wav" if kind == "audio" else "image/png")
        return self._send(404, {"error": "not found"})

    def _push_key(self):
        try:
            from . import webpush
            return webpush.public_key()
        except Exception:
            return None

    def _watch(self, q):
        """Server-sent events: the live activity stream (steps, tool output, browser frames)."""
        from . import activity
        frames = (q.get("frames") or ["0"])[0] == "1"
        since = (q.get("since") or [""])[0]
        seq = int(since) if since.isdigit() else max(0, activity.latest_seq() - 40)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        _log(self._devid, "GET", "/m/api/watch", self._ip(), 200)
        t_end, last_frame = time.time() + 3600, 0.0
        try:
            self.wfile.write(b": open\n\n")
            self.wfile.flush()
            while time.time() < t_end and _SRV["srv"]:
                evs = activity.since(seq, timeout=10.0)
                if not evs:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                for e in evs:
                    seq = max(seq, e["seq"])
                    if e["kind"] == "frame":
                        if time.time() - last_frame < 1.0:
                            continue
                        last_frame = time.time()
                    v = watch_view(e, frames)
                    if v:
                        self.wfile.write(b"data: " + json.dumps(v, default=str).encode() + b"\n\n")
                self.wfile.flush()
        except (OSError, ValueError):
            pass

    # ---- WebSocket call mode
    def _websocket(self, q):
        from . import wsock, phonecall
        dev = self._dev()
        if not dev:
            return self._send(401, {"error": "pair this phone first"})
        if not self._remote_gate(dev, "/m/ws"):
            return
        key = self.headers.get("Sec-WebSocket-Key")
        if not key or "websocket" not in (self.headers.get("Upgrade") or "").lower():
            return self._send(400, {"error": "websocket upgrade required"})
        cfg = config.load_config()
        c = self._ask_cfg(cfg, dev)
        control = is_control(dev) and is_unlocked(dev)
        lock = _SRV["lock"]
        from . import engines, store, voice
        self.wfile.write(wsock.handshake_response(key))
        self.wfile.flush()
        _log(dev["id"], "GET", "/m/ws", self._ip(), 101)
        self.close_connection = True
        conn = wsock.Conn(self.request)
        sid0 = (q.get("session") or [""])[0]
        sid0 = sid0 if store.SAFE_ID.match(sid0 or "") else (store.new_session_id() if control else "phone-" + dev["id"])

        def ask_fn(text, session):
            cc = config.load_config()
            cc = cc if control else phone_cfg(cc)
            if lock:
                lock.acquire()
            try:
                return engines.ask(text, session_id=session or sid0, engine="auto", cfg=cc, save=True, mode="light", source="phone-call" if not control else "phone-control")
            finally:
                if lock:
                    lock.release()
        call = phonecall.Call(conn, c, ask_fn, lambda t: voice.synthesize(config.load_config(), t), lambda wav: voice.transcribe(config.load_config(), wav), session=sid0)
        CALLS.add(call)
        call.send(type="ready", session=sid0, control=control, tts=self._tts_ok(cfg), stt=self._stt_ok(cfg))
        try:
            while call.alive:
                kind, data = conn.recv()
                if kind == "binary":
                    call.feed_audio(data)
                else:
                    try:
                        m = json.loads(data)
                    except ValueError:
                        continue
                    t = m.get("type")
                    if t == "barge":
                        call.barge()
                    elif t == "ping":
                        call.send(type="pong")
                    elif t == "hangup":
                        break
        except (wsock.Closed, OSError):
            pass
        finally:
            call.hangup()
            CALLS.discard(call)
            try:
                conn.close()
            except Exception:
                pass

    @staticmethod
    def _tts_ok(cfg):
        try:
            from . import voice
            return config.addon_enabled(cfg, "voice") and voice.tts_available(cfg)
        except Exception:
            return False

    @staticmethod
    def _stt_ok(cfg):
        try:
            from . import voice
            return config.addon_enabled(cfg, "voice") and voice.stt_available(cfg)
        except Exception:
            return False

    # ---- POST
    def do_POST(self):
        if not self._guard("POST"):
            return
        p = urlparse(self.path).path
        try:
            b = self._body()
        except Exception:
            return self._send(400, {"error": "bad request"})
        if p == "/m/api/pair":
            res, err = complete_pairing(b.get("code"), b.get("name"), self._client_key(), b.get("pin"), remote=self._is_remote())
            return self._send(200, res) if res else self._send(403, {"error": err})
        dev = self._dev()
        if not dev:
            if _rate_ok("badtoken:" + self._client_key(), 20):
                return self._send(401, {"error": "pair this phone first"})
            return self._send(429, {"error": "too many attempts"})
        if not self._remote_gate(dev, p):
            return
        cfg = config.load_config()
        if p == "/m/api/unpair":
            revoke(dev["id"])
            return self._send(200, {"ok": True})
        if p == "/m/api/unlock":
            if not is_control(dev):
                return self._send(403, {"error": "That needs a Full-control phone."})
            rc = cfg.get("phone", {}).get("remote", {})
            hours = float(rc.get("unlock_hours", 2)) if self._is_remote() else float(cfg.get("phone", {}).get("unlock_hours", 12))
            ok, err = unlock(dev, b.get("pin"), hours)
            return self._send(200, {"ok": True}) if ok else self._send(403, {"error": err})
        if p == "/m/api/lock":
            st = _load()
            for d in st["devices"]:
                if d["id"] == dev["id"]:
                    d.pop("unlocked_until", None)
            _save(st)
            return self._send(200, {"ok": True})
        if p == "/m/api/ask":
            return self._ask(cfg, dev, b)
        if p == "/m/api/confirm":
            if not self._need_control(dev):
                return
            return self._confirm(b)
        if p == "/m/api/control":
            if not self._need_control(dev):
                return
            from . import activity
            act = b.get("action")
            if act not in ("pause", "resume", "stop", "kill"):
                return self._send(400, {"error": "unknown action"})
            return self._send(200, activity.control(act))
        if p == "/m/api/push/subscribe":
            try:
                from . import webpush
                return self._send(200, webpush.subscribe(dev["id"], b.get("subscription") or {}))
            except Exception as e:
                return self._send(400, {"error": str(e)[:160]})
        if p == "/m/api/tts":
            from . import voice
            try:
                wav = voice.synthesize(cfg, str(b.get("text", ""))[:1200])
            except Exception as e:
                return self._send(400, {"error": str(e)[:200]})
            return self._send(200, wav, "audio/wav")
        return self._send(404, {"error": "not found"})

    def _confirm(self, b):
        from . import engines
        cid, approve = str(b.get("id", "")), bool(b.get("approve"))
        if cid.startswith("lt"):
            return self._send(200, {"ok": resolve_live(cid, approve), "text": "Trade approved." if approve else "Trade denied."})
        r = engines.execute_pending(cid, approve)
        return self._send(200, {"ok": bool(r.get("ok")), "text": config.redact(str(r.get("text", "")))[:2000]})

    def _ask(self, cfg, dev, b):
        from . import engines, voice, store
        control = is_control(dev) and is_unlocked(dev)
        pc = self._ask_cfg(cfg, dev)
        eng = b.get("engine") or "auto"
        if eng != "auto" and not config.addon_enabled(pc, eng):
            return self._send(403, {"error": f"The {eng} agent isn't available from the phone."})
        msg, audio = str(b.get("message") or "")[:8000], b.get("audio")
        sid = b.get("session") if (control and store.SAFE_ID.match(str(b.get("session") or ""))) else ("phone-" + dev["id"] if not control else None)
        source = "voice" if audio else ("phone-control" if control else "phone")
        lock = _SRV["lock"]

        def work():
            if lock:
                lock.acquire()
            try:
                r = engines.ask(msg, session_id=sid, engine=eng, cfg=pc, save=True, mode=b.get("mode") or "auto", audio=audio, source=source)
            finally:
                if lock:
                    lock.release()
            return self._shape(cfg, r, b, audio)
        if b.get("async") and control:
            jid = secrets.token_hex(6)
            job = JOBS[jid] = {"state": "running", "dev": dev["id"], "t": time.time()}
            for old in [k for k, v in JOBS.items() if time.time() - v["t"] > 3600][:50]:
                JOBS.pop(old, None)

            def runner():
                try:
                    job["result"] = work()
                    job["state"] = "done"
                except Exception as e:
                    job["error"], job["state"] = config.redact(f"{type(e).__name__}: {e}")[:200], "error"
            threading.Thread(target=runner, daemon=True, name="aio-phone-job").start()
            return self._send(200, {"job": jid})
        try:
            out = work()
        except Exception as e:
            return self._send(500, {"error": config.redact(f"{type(e).__name__}: {e}")[:200]})
        return self._send(200, out)

    def _shape(self, cfg, r, b, audio):
        from . import voice
        out = {"text": r.get("text", ""), "engine": r.get("engine"), "route": r.get("route"), "mode": r.get("mode"), "session": r.get("session"),
               "transcript": r.get("transcript"), "chain": r.get("chain", []), "sources": r.get("sources", [])[:5],
               "images": r.get("images_out", []), "audio": r.get("audio_out"), "confirm": r.get("confirm")}
        if (b.get("speak") or audio) and not out["audio"] and out["text"] and self._tts_ok(cfg) and r.get("via") not in ("error", "guard"):
            try:
                wav = voice.synthesize(cfg, out["text"][:900])
                name = time.strftime("phone-%Y%m%d-%H%M%S.wav")
                d = os.path.join(config.root(), "data", "outputs", "audio")
                os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, name), "wb") as f:
                    f.write(wav)
                out["audio"] = name
            except Exception:
                pass
        return out


CALLS = set()
