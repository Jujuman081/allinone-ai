"""Minimal RFC 6455 WebSocket (server side) for the phone call mode: handshake, masked client frames, text/binary messages,
ping/pong and close. Standard library only. One reader thread per socket; sends are serialised with a lock."""
import base64, hashlib, os, socket, struct, threading

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MSG = 4_000_000


class Closed(Exception):
    pass


def accept_key(key):
    return base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()


def handshake_response(key):
    return ("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept_key(key)}\r\n\r\n").encode()


class Conn:
    def __init__(self, sock, mask_out=False):
        self.sock, self.mask_out = sock, mask_out            # clients must mask, servers must not
        self.lock = threading.Lock()
        self.closed = False
        self._buf = b""

    def _read(self, n):
        while len(self._buf) < n:
            ch = self.sock.recv(65536)
            if not ch:
                raise Closed()
            self._buf += ch
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def send(self, payload, op=None):
        if self.closed:
            raise Closed()
        if op is None:
            op = 0x1 if isinstance(payload, str) else 0x2
        data = payload.encode() if isinstance(payload, str) else payload
        head = bytes([0x80 | op])
        n = len(data)
        m = 0x80 if self.mask_out else 0
        head += bytes([m | n]) if n < 126 else bytes([m | 126]) + struct.pack(">H", n) if n < 65536 else bytes([m | 127]) + struct.pack(">Q", n)
        if self.mask_out:
            mk = os.urandom(4)
            data = mk and bytes(b ^ mk[i % 4] for i, b in enumerate(data))
            head += mk
        with self.lock:
            try:
                self.sock.sendall(head + data)
            except OSError:
                self.closed = True
                raise Closed()

    def recv(self):
        """-> ('text'|'binary', payload) ; raises Closed."""
        frag, fop = b"", None
        while True:
            b1, b2 = self._read(2)
            fin, op = b1 & 0x80, b1 & 0x0F
            ln = b2 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._read(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._read(8))[0]
            if ln > MAX_MSG:
                self.close(1009)
                raise Closed()
            mk = self._read(4) if b2 & 0x80 else None
            data = self._read(ln) if ln else b""
            if mk:
                data = bytes(b ^ mk[i % 4] for i, b in enumerate(data))
            if op == 0x8:
                self.close()
                raise Closed()
            if op == 0x9:
                self.send(data, 0xA)
                continue
            if op == 0xA:
                continue
            if op in (0x1, 0x2):
                fop, frag = op, data
            else:                                                 # continuation
                frag += data
            if len(frag) > MAX_MSG:
                self.close(1009)
                raise Closed()
            if fin:
                return ("text", frag.decode("utf-8", "replace")) if fop == 0x1 else ("binary", frag)

    def close(self, code=1000):
        if not self.closed:
            self.closed = True
            try:
                self.sock.sendall(bytes([0x88, 2]) + struct.pack(">H", code))
            except OSError:
                pass
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def client_connect(host, port, path, tls=False, headers=None, timeout=15):
    """Tiny client used by the tests (and handy for scripting)."""
    import ssl as _ssl
    s = socket.create_connection((host, port), timeout=timeout)
    if tls:
        ctx = _ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, _ssl.CERT_NONE
        s = ctx.wrap_socket(s, server_hostname=host)
    key = base64.b64encode(os.urandom(16)).decode()
    hdr = "".join(f"{k}: {v}\r\n" for k, v in (headers or {}).items())
    s.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n{hdr}\r\n").encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        ch = s.recv(4096)
        if not ch:
            raise Closed()
        buf += ch
    head, rest = buf.split(b"\r\n\r\n", 1)
    if b" 101 " not in head.split(b"\r\n")[0] + b" ":
        raise RuntimeError(head.decode(errors="replace")[:200])
    c = Conn(s, mask_out=True)
    c._buf = rest
    s.settimeout(None)
    return c
