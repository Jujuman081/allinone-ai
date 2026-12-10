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
  * Every request is logged (device, path, IP - never message text) in data/logs/phone.log."""
import base64, copy, hashlib, ipaddress, json, os, re, secrets, shutil, socket, ssl, subprocess, threading, time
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
    return [{k: d[k] for k in ("id", "name", "created", "last_seen", "ip")} for d in _load()["devices"]]


def begin_pairing():
    st = _load()
    code = "".join(secrets.choice(ALPHABET) for _ in range(8))
    st["pair"] = {"hash": _h(code), "exp": time.time() + PAIR_TTL}
    _save(st)
    return code


def complete_pairing(code, name, ip):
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
    token = secrets.token_urlsafe(32)
    dev = {"id": "p" + secrets.token_hex(3), "name": (name or "Phone")[:40], "hash": _h(token), "created": now, "last_seen": now, "ip": ip}
    st["devices"].append(dev)
    st["pair"] = None                                   # single use
    _save(st)
    FAILS.pop(ip, None)
    return {"token": token, "device": dev["id"], "name": dev["name"]}, ""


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
            "allowed_engines": pc.get("allowed_engines", [])}


def pairing_info(cfg=None):
    cfg = cfg or config.load_config()
    if not _SRV["srv"]:
        raise RuntimeError("The phone companion is off. Turn it on first.")
    code = begin_pairing()
    host = lan_ip() if cfg.get("phone", {}).get("bind", "0.0.0.0") != "127.0.0.1" else "127.0.0.1"
    url = f"{_SRV['scheme']}://{host}:{_SRV['port']}/m#pair={code}"
    return {"url": url, "code": code, "expires_s": PAIR_TTL, "svg": qr_svg(url), "scheme": _SRV["scheme"], "host": host, "port": _SRV["port"]}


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
    return status(cfg)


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

    def _send(self, code, body, ctype="application/json", extra=None):
        data = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob: data:; connect-src 'self'; frame-ancestors 'none'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)
        _log(getattr(self, "_devid", None), self.command, self.path, self._ip(), code)

    def _dev(self):
        d = auth(self.headers.get("X-Phone-Token", ""))
        self._devid = d["id"] if d else None
        return d

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 30_000_000:
            raise ValueError("too large")
        return json.loads(self.rfile.read(n) or b"{}")

    def _guard(self, method):
        if not self._lan_ok():
            self._send(403, {"error": "LAN only"})
            return False
        if not config.load_config().get("phone", {}).get("enabled"):
            self._send(503, {"error": "phone companion is off"})
            return False
        return True

    def do_GET(self):
        if not self._guard("GET"):
            return
        u = urlparse(self.path)
        p, q = u.path, parse_qs(u.query)
        if p in ("/", ""):
            return self._send(302, b"", "text/plain", {"Location": "/m"})
        if p == "/m":
            with open(os.path.join(config.HUB_DIR, "web", "phone.html"), encoding="utf-8") as f:
                return self._send(200, f.read().encode(), "text/html; charset=utf-8")
        dev = self._dev()
        if not dev:
            return self._send(401, {"error": "pair this phone first"})
        cfg = config.load_config()
        from . import scheduler
        if p == "/m/api/status":
            c = phone_cfg(cfg)
            from . import router
            return self._send(200, {"name": dev["name"], "version": __version__, "engines": router.enabled_engines(c),
                                    "wake_name": cfg.get("wake", {}).get("name", "Nova"), "https": _SRV["scheme"] == "https",
                                    "tts": self._tts_ok(cfg), "stt": self._stt_ok(cfg)})
        if p == "/m/api/inbox":
            return self._send(200, scheduler.inbox(float((q.get("since") or ["0"])[0] or 0)))
        if p == "/m/api/schedules":
            return self._send(200, [scheduler.job_view(j) for j in scheduler.load_jobs()])
        m = re.match(r"^/m/api/(audio|image)/([^/]+)$", p)
        if m and SAFE_NAME.match(m.group(2)):
            kind = "audio" if m.group(1) == "audio" else "images"
            fp = os.path.join(config.root(), "data", "outputs", kind, m.group(2))
            if os.path.isfile(fp):
                with open(fp, "rb") as f:
                    return self._send(200, f.read(), "audio/wav" if kind == "audio" else "image/png")
        return self._send(404, {"error": "not found"})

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

    def do_POST(self):
        if not self._guard("POST"):
            return
        p = urlparse(self.path).path
        try:
            b = self._body()
        except Exception:
            return self._send(400, {"error": "bad request"})
        if p == "/m/api/pair":
            res, err = complete_pairing(b.get("code"), b.get("name"), self._ip())
            return self._send(200, res) if res else self._send(403, {"error": err})
        dev = self._dev()
        if not dev:
            return self._send(401, {"error": "pair this phone first"})
        cfg = config.load_config()
        if p == "/m/api/unpair":
            revoke(dev["id"])
            return self._send(200, {"ok": True})
        if p == "/m/api/ask":
            return self._ask(cfg, dev, b)
        if p == "/m/api/tts":
            from . import voice
            try:
                wav = voice.synthesize(cfg, str(b.get("text", ""))[:1200])
            except Exception as e:
                return self._send(400, {"error": str(e)[:200]})
            return self._send(200, wav, "audio/wav")
        return self._send(404, {"error": "not found"})

    def _ask(self, cfg, dev, b):
        from . import engines, voice
        pc = phone_cfg(cfg)
        eng = b.get("engine") or "auto"
        if eng != "auto" and not config.addon_enabled(pc, eng):
            return self._send(403, {"error": f"The {eng} agent isn't available from the phone."})
        msg, audio = str(b.get("message") or "")[:8000], b.get("audio")
        lock = _SRV["lock"]
        try:
            if lock:
                lock.acquire()
            try:
                r = engines.ask(msg, session_id="phone-" + dev["id"], engine=eng, cfg=pc, save=True, mode=b.get("mode") or "auto",
                                audio=audio, source="voice" if audio else "phone")
            finally:
                if lock:
                    lock.release()
        except Exception as e:
            return self._send(500, {"error": config.redact(f"{type(e).__name__}: {e}")[:200]})
        out = {"text": r.get("text", ""), "engine": r.get("engine"), "route": r.get("route"), "mode": r.get("mode"),
               "transcript": r.get("transcript"), "chain": r.get("chain", []), "sources": r.get("sources", [])[:5],
               "images": r.get("images_out", []), "audio": r.get("audio_out")}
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
        return self._send(200, out)
