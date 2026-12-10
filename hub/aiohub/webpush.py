"""Web Push (BETA) for the phone app, standard library only: VAPID (RFC 8292, ES256) + aes128gcm payload encryption (RFC 8188 / 8291).
A pure-Python AES-GCM and the P-256 maths from pycert.py are used because the standard library has no AES. Verified against the RFC 8291
test vector (see tests), NOT against a real push service from here.
Browsers only register push when the page has a trusted HTTPS certificate: that is the case through a Tailscale / Cloudflare tunnel,
not on the self-signed LAN address. Without push the phone page still shows in-page notifications while it is open."""
import base64, hashlib, hmac, json, os, struct, threading, time, urllib.request
from urllib.parse import urlparse

from . import config, pycert

_LOCK = threading.Lock()


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def b64d(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# ---------------------------------------------------------------- AES-128 + GCM (pure Python)
def _sbox():
    p = q = 1
    sb = [0] * 256
    while True:
        p = p ^ ((p << 1) & 0xFF) ^ (0x1B if p & 0x80 else 0)
        q ^= q << 1
        q ^= q << 2
        q ^= q << 4
        q &= 0xFF
        if q & 0x80:
            q ^= 0x09
        x = q ^ ((q << 1) | (q >> 7)) & 0xFF ^ ((q << 2) | (q >> 6)) & 0xFF ^ ((q << 3) | (q >> 5)) & 0xFF ^ ((q << 4) | (q >> 4)) & 0xFF
        sb[p] = (x ^ 0x63) & 0xFF
        if p == 1:
            break
    sb[0] = 0x63
    return sb


SB = _sbox()


def _xt(a):
    return ((a << 1) ^ 0x1B) & 0xFF if a & 0x80 else a << 1


def _expand(key):
    w = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    rc = 1
    for i in range(4, 44):
        t = list(w[i - 1])
        if i % 4 == 0:
            t = t[1:] + t[:1]
            t = [SB[b] for b in t]
            t[0] ^= rc
            rc = _xt(rc)
        w.append([a ^ b for a, b in zip(w[i - 4], t)])
    return [sum(w[r * 4:r * 4 + 4], []) for r in range(11)]


def aes_block(rk, block):
    s = [b ^ k for b, k in zip(block, rk[0])]
    for r in range(1, 11):
        s = [SB[b] for b in s]
        s = [s[(i + 4 * (i % 4)) % 16] for i in range(16)]            # ShiftRows (column-major state)
        if r != 10:
            n = []
            for c in range(4):
                a = s[4 * c:4 * c + 4]
                t = a[0] ^ a[1] ^ a[2] ^ a[3]
                n += [a[0] ^ t ^ _xt(a[0] ^ a[1]), a[1] ^ t ^ _xt(a[1] ^ a[2]), a[2] ^ t ^ _xt(a[2] ^ a[3]), a[3] ^ t ^ _xt(a[3] ^ a[0])]
            s = n
        s = [b ^ k for b, k in zip(s, rk[r])]
    return bytes(s)


def _gmul(x, y):
    z, v = 0, y
    for i in range(127, -1, -1):
        if (x >> i) & 1:
            z ^= v
        v = (v >> 1) ^ (0xE1 << 120) if v & 1 else v >> 1
    return z


def _ghash(h, data):
    y = 0
    for i in range(0, len(data), 16):
        blk = data[i:i + 16].ljust(16, b"\0")
        y = _gmul(y ^ int.from_bytes(blk, "big"), h)
    return y


def aes_gcm_encrypt(key, iv12, plaintext, aad=b""):
    rk = _expand(key)
    h = int.from_bytes(aes_block(rk, [0] * 16), "big")
    j0 = iv12 + b"\0\0\0\1"
    out = bytearray()
    ctr = int.from_bytes(j0, "big")
    for i in range(0, len(plaintext), 16):
        ctr = (ctr & ~0xFFFFFFFF) | ((ctr + 1) & 0xFFFFFFFF)
        ks = aes_block(rk, list(ctr.to_bytes(16, "big")))
        out += bytes(a ^ b for a, b in zip(plaintext[i:i + 16], ks))
    pad = lambda b: b + b"\0" * (-len(b) % 16)
    lens = struct.pack(">QQ", len(aad) * 8, len(out) * 8)
    s = _ghash(h, pad(aad) + pad(bytes(out)) + lens)
    tag = (s ^ int.from_bytes(aes_block(rk, list(j0)), "big")).to_bytes(16, "big")
    return bytes(out) + tag


# ---------------------------------------------------------------- RFC 8291 encryption
def _hkdf(salt, ikm, info, n):
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    out, t = b"", b""
    i = 1
    while len(out) < n:
        t = hmac.new(prk, t + info + bytes([i]), hashlib.sha256).digest()
        out += t
        i += 1
    return out[:n]


def encrypt(payload, ua_public, auth_secret, as_priv=None, salt=None):
    """aes128gcm body for a push message. ua_public: 65-byte uncompressed P-256 key (p256dh), auth_secret: 16 bytes."""
    as_priv = as_priv or (int.from_bytes(os.urandom(32), "big") % (pycert.N - 1) + 1)
    salt = salt or os.urandom(16)
    ax, ay = pycert._mul(as_priv, pycert.G)
    as_pub = b"\x04" + ax.to_bytes(32, "big") + ay.to_bytes(32, "big")
    px, py = int.from_bytes(ua_public[1:33], "big"), int.from_bytes(ua_public[33:65], "big")
    sx = pycert._mul(as_priv, (px, py))[0].to_bytes(32, "big")
    ikm = _hkdf(auth_secret, sx, b"WebPush: info\0" + ua_public + as_pub, 32)
    cek = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\0", 16)
    nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\0", 12)
    body = aes_gcm_encrypt(cek, nonce, payload + b"\x02")             # 0x02 = last record delimiter
    return salt + struct.pack(">IB", 4096, len(as_pub)) + as_pub + body


# ---------------------------------------------------------------- VAPID
def _keys_path():
    return os.path.join(config.data_dir("config"), "vapid.json")


def _vapid():
    with _LOCK:
        try:
            with open(_keys_path()) as f:
                return json.load(f)
        except (OSError, ValueError):
            pass
        priv = int.from_bytes(os.urandom(32), "big") % (pycert.N - 1) + 1
        x, y = pycert._mul(priv, pycert.G)
        k = {"priv": priv.to_bytes(32, "big").hex(), "pub": b64u(b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big"))}
        with open(_keys_path(), "w") as f:
            json.dump(k, f)
        try:
            os.chmod(_keys_path(), 0o600)
        except OSError:
            pass
        return k


def public_key():
    return _vapid()["pub"]


def vapid_header(endpoint, subject="mailto:aio-hub@localhost", exp=None):
    u = urlparse(endpoint)
    head = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    claims = b64u(json.dumps({"aud": f"{u.scheme}://{u.netloc}", "exp": int(exp or time.time() + 12 * 3600), "sub": subject}, separators=(",", ":")).encode())
    k = _vapid()
    r, s = pycert.sign(int(k["priv"], 16), f"{head}.{claims}".encode())
    sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    return f"vapid t={head}.{claims}.{b64u(sig)}, k={k['pub']}"


# ---------------------------------------------------------------- subscriptions
def _subs_path():
    return os.path.join(config.data_dir("config"), "push-subs.json")


def _load():
    try:
        with open(_subs_path()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def subscribe(dev_id, sub):
    ep, keys = sub.get("endpoint", ""), sub.get("keys", {})
    if not ep.startswith("https://") or not keys.get("p256dh") or not keys.get("auth"):
        raise ValueError("invalid push subscription")
    d = _load()
    d[dev_id] = {"endpoint": ep, "keys": {"p256dh": keys["p256dh"], "auth": keys["auth"]}, "t": time.time()}
    with open(_subs_path(), "w") as f:
        json.dump(d, f)
    return {"ok": True}


def send(sub, title, body, data=None, ttl=3600, timeout=10):
    payload = json.dumps({"title": title, "body": body, "data": data or {}}).encode()
    msg = encrypt(payload, b64d(sub["keys"]["p256dh"]), b64d(sub["keys"]["auth"]))
    req = urllib.request.Request(sub["endpoint"], data=msg, method="POST", headers={
        "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", "TTL": str(ttl),
        "Authorization": vapid_header(sub["endpoint"])})
    return urllib.request.urlopen(req, timeout=timeout).status


def notify_all(title, body, data=None):
    """Best effort, in the background; dead subscriptions (404/410) are dropped."""
    subs = _load()
    if not subs:
        return

    def go():
        gone = []
        for dev, sub in subs.items():
            try:
                send(sub, title, body, data)
            except urllib.error.HTTPError as e:
                if e.code in (404, 410):
                    gone.append(dev)
            except Exception:
                pass
        if gone:
            d = _load()
            for g in gone:
                d.pop(g, None)
            with open(_subs_path(), "w") as f:
                json.dump(d, f)
    threading.Thread(target=go, daemon=True).start()
