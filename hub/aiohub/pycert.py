"""Self-signed TLS certificate in pure Python (ECDSA P-256 + SHA-256): the fallback for PCs that have no `openssl` command.

Only used for the phone companion's HTTPS page (browsers allow the microphone only on secure pages). The key never leaves the PC; the
certificate is self-signed, so the phone warns once and you tap Advanced -> Continue. Writes PEM files that Python's `ssl` loads directly."""
import base64, datetime as dt, hashlib, ipaddress, secrets

P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
A = P - 3
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
     0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)


def _inv(x, m):
    return pow(x, -1, m)


def _add(p, q):
    if p is None:
        return q
    if q is None:
        return p
    if p[0] == q[0]:
        if (p[1] + q[1]) % P == 0:
            return None
        lam = (3 * p[0] * p[0] + A) * _inv(2 * p[1], P) % P
    else:
        lam = (q[1] - p[1]) * _inv(q[0] - p[0], P) % P
    x = (lam * lam - p[0] - q[0]) % P
    return x, (lam * (p[0] - x) - p[1]) % P


def _mul(k, pt):
    r = None
    while k:
        if k & 1:
            r = _add(r, pt)
        pt = _add(pt, pt)
        k >>= 1
    return r


def sign(priv, msg):
    z = int.from_bytes(hashlib.sha256(msg).digest(), "big")
    while True:
        k = secrets.randbelow(N - 1) + 1
        r = _mul(k, G)[0] % N
        if not r:
            continue
        s = _inv(k, N) * (z + r * priv) % N
        if s:
            return r, s


def verify(pub, msg, r, s):
    z = int.from_bytes(hashlib.sha256(msg).digest(), "big")
    w = _inv(s, N)
    pt = _add(_mul(z * w % N, G), _mul(r * w % N, pub))
    return pt is not None and pt[0] % N == r


# ---- minimal DER ----
def _len(n):
    if n < 128:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _tlv(tag, body):
    return bytes([tag]) + _len(len(body)) + body


def _int(n):
    b = n.to_bytes(max(1, (n.bit_length() + 8) // 8), "big")
    return _tlv(0x02, b)


def _oid(s):
    p = [int(x) for x in s.split(".")]
    out = bytes([40 * p[0] + p[1]])
    for v in p[2:]:
        chunk = [v & 0x7F]
        v >>= 7
        while v:
            chunk.append(0x80 | (v & 0x7F))
            v >>= 7
        out += bytes(reversed(chunk))
    return _tlv(0x06, out)


def _seq(*parts):
    return _tlv(0x30, b"".join(parts))


def _name(cn):
    return _seq(_tlv(0x31, _seq(_oid("2.5.4.3"), _tlv(0x0C, cn.encode()))))


def _time(t):
    return _tlv(0x17, t.strftime("%y%m%d%H%M%SZ").encode())


def _pem(label, der):
    b = base64.b64encode(der).decode()
    return "-----BEGIN %s-----\n%s\n-----END %s-----\n" % (label, "\n".join(b[i:i + 64] for i in range(0, len(b), 64)), label)


OID_P256, OID_EC, OID_ECDSA_SHA256 = "1.2.840.10045.3.1.7", "1.2.840.10045.2.1", "1.2.840.10045.4.3.2"


def make_self_signed(cn="AIO Hub (JUJUMAN)", ips=("127.0.0.1",), dns=("localhost",), days=825, now=None):
    """Return (cert_pem, key_pem, details)."""
    priv = secrets.randbelow(N - 1) + 1
    x, y = _mul(priv, G)
    pub = b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big")
    now = now or dt.datetime.now(dt.timezone.utc)
    san = b"".join([_tlv(0x82, d.encode()) for d in dns] + [_tlv(0x87, ipaddress.ip_address(i).packed) for i in ips])
    ext = _tlv(0xA3, _seq(
        _seq(_oid("2.5.29.17"), _tlv(0x04, _seq(san))),
        _seq(_oid("2.5.29.19"), _tlv(0x01, b"\xff"), _tlv(0x04, _seq())),                      # basicConstraints CA:false (critical)
        _seq(_oid("2.5.29.37"), _tlv(0x04, _seq(_oid("1.3.6.1.5.5.7.3.1")))),                   # extendedKeyUsage serverAuth
        _seq(_oid("2.5.29.15"), _tlv(0x01, b"\xff"), _tlv(0x04, _tlv(0x03, b"\x07\x80")))))     # keyUsage digitalSignature (critical)
    alg = _seq(_oid(OID_ECDSA_SHA256))
    tbs = _seq(_tlv(0xA0, _int(2)), _int(secrets.randbits(63) | 1), alg, _name(cn),
               _seq(_time(now - dt.timedelta(days=1)), _time(now + dt.timedelta(days=days))), _name(cn),
               _seq(_seq(_oid(OID_EC), _oid(OID_P256)), _tlv(0x03, b"\x00" + pub)), ext)
    r, s = sign(priv, tbs)
    cert = _seq(tbs, alg, _tlv(0x03, b"\x00" + _seq(_int(r), _int(s))))
    key = _seq(_int(1), _tlv(0x04, priv.to_bytes(32, "big")), _tlv(0xA0, _oid(OID_P256)), _tlv(0xA1, _tlv(0x03, b"\x00" + pub)))
    return _pem("CERTIFICATE", cert), _pem("EC PRIVATE KEY", key), {"pub": (x, y), "tbs": tbs, "sig": (r, s)}
