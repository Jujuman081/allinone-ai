"""v2.3 tests: phone Full-control mode (pairing + PIN, levels, unlock, remote guard, rate limits, async asks, confirm/approve flow, live-trade approval,
watch stream, history sync, PWA files), the live call loop over a real WebSocket with generated audio (VAD, transcript, sentence-streamed reply,
narration, barge-in), Web Push crypto (RFC 8291 vector), remote set-up helper, NLLB unit tests.
Offline: fake model server; speech-to-text / text-to-speech are replaced by stand-ins (the real Whisper/Piper loop is exercised in the manual smoke test)."""
import array, base64, io, json, math, os, struct, sys, threading, time, unittest, urllib.error, urllib.request, wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_addons import Base  # noqa: E402
from test_v22 import http  # noqa: E402

PIN = "482915"


def tone_pcm(ms, amp=6000, freq=220, rate=16000):
    n = rate * ms // 1000
    return array.array("h", [int(amp * math.sin(2 * math.pi * freq * i / rate) * (0.6 + 0.4 * math.sin(i / 800))) for i in range(n)]).tobytes()


def silence_pcm(ms, rate=16000):
    return b"\0\0" * (rate * ms // 1000)


def wav_bytes(ms=120):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes(tone_pcm(ms, 3000))
    return b.getvalue()


class ControlBase(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from aiohub import phone, voice, engines
        cls.phone, cls.voice, cls.eng = phone, voice, engines
        c = cls.config.load_config()
        c["profile"], c["router"]["llm"] = "local", "never"
        c["engines"]["brain"]["openclaw"] = "off"
        c["local"]["base_url"] = f"http://127.0.0.1:{cls.port}"
        for e in ("coding", "documents", "vision", "voice", "forex", "tools"):
            c["engines"][e]["enabled"] = True
        c["phone"].update(enabled=True, bind="127.0.0.1", port=0, https="off", control_enabled=True, allowed_engines=["brain", "research"])
        cls.config.save_config(c)
        phone.set_pin(PIN)
        st = phone.start(c, threading.Lock())
        cls.base = f"http://127.0.0.1:{st['port']}"
        cls.sport = st["port"]

    @classmethod
    def tearDownClass(cls):
        cls.phone.stop()
        c = cls.config.load_config()
        c["phone"].update(enabled=False, control_enabled=False)
        cls.config.save_config(c)

    def setUp(self):
        self.phone.FAILS.clear(), self.phone.PIN_FAILS.clear(), self.phone.RATE.clear()

    def pair(self, level="limited", pin=None, name="T", headers=None):
        code = self.phone.begin_pairing(level)
        s, j = http(self.base + "/m/api/pair", {"code": code, "name": name, "pin": pin}, headers)
        return s, j

    def ctl(self):
        s, j = self.pair("control", PIN)
        self.assertEqual(s, 200, j)
        return {"X-Phone-Token": j["token"]}

    def lim(self):
        s, j = self.pair("limited")
        self.assertEqual(s, 200, j)
        return {"X-Phone-Token": j["token"]}


class ControlPairingTests(ControlBase):
    def test_control_needs_pin_and_enabled(self):
        self.assertEqual(self.pair("control", None)[0], 403)
        self.assertEqual(self.pair("control", "000000")[0], 403)
        s, j = self.pair("control", PIN)
        self.assertEqual((s, j["level"]), (200, "control"))
        self.assertTrue(any(d["level"] == "control" for d in self.phone.devices()))
        c = self.config.load_config()
        c["phone"]["control_enabled"] = False
        self.config.save_config(c)
        try:
            self.assertEqual(self.pair("control", PIN)[0], 403)
            with self.assertRaises(RuntimeError):
                self.phone.pairing_info(self.config.load_config(), "control")
        finally:
            c["phone"]["control_enabled"] = True
            self.config.save_config(c)

    def test_pin_stored_hashed_and_lockout(self):
        raw = open(os.path.join(self.config.data_dir("config"), "phone.json")).read()
        self.assertNotIn(PIN, raw)
        for _ in range(6):
            self.pair("control", "111111")
        code = self.phone.begin_pairing("control")
        s, j = http(self.base + "/m/api/pair", {"code": code, "name": "x", "pin": PIN})
        self.assertEqual(s, 403)                              # locked out even with the right PIN
        self.phone.PIN_FAILS.clear()
        self.phone.FAILS.clear()

    def test_pin_validation(self):
        for bad in ("123", "abcdef", "1" * 13, ""):
            with self.assertRaises(ValueError):
                self.phone.set_pin(bad)

    def test_limited_phone_cannot_use_control_endpoints(self):
        h = self.lim()
        for p in ("/m/api/watch", "/m/api/events", "/m/api/pending", "/m/api/sessions"):
            self.assertEqual(http(self.base + p, headers=h)[0], 403, p)
        self.assertEqual(http(self.base + "/m/api/confirm", {"id": "x", "approve": True}, h)[0], 403)
        self.assertEqual(http(self.base + "/m/api/control", {"action": "stop"}, h)[0], 403)
        s, j = http(self.base + "/m/api/ask", {"message": "run any tool", "engine": "tools"}, h)
        self.assertEqual(s, 403)                              # tools agent is not allowed for limited phones
        s, j = http(self.base + "/m/api/status", headers=h)
        self.assertEqual((j["level"], j["unlocked"]), ("limited", False))


class ControlFlowTests(ControlBase):
    def test_control_can_run_any_agent_and_async_job(self):
        h = self.ctl()
        s, j = http(self.base + "/m/api/status", headers=h)
        self.assertEqual((j["level"], j["unlocked"]), ("control", True))
        self.assertIn("tools", j["engines"])
        s, j = http(self.base + "/m/api/ask", {"message": "hello there", "engine": "brain", "async": True}, h)
        self.assertEqual(s, 200)
        jid = j["job"]
        for _ in range(100):
            s, r = http(self.base + f"/m/api/job/{jid}", headers=h)
            if r["state"] != "running":
                break
            time.sleep(0.1)
        self.assertEqual(r["state"], "done")
        self.assertIn("ok from", r["result"]["text"])
        self.assertTrue(r["result"]["session"])
        self.assertEqual(http(self.base + f"/m/api/job/{jid}", headers=self.ctl())[0], 404)      # another device can't read it

    def test_history_synced_with_desktop(self):
        h = self.ctl()
        s, j = http(self.base + "/m/api/ask", {"message": "sync me please", "engine": "brain"}, h)
        sid = j["session"]
        self.assertTrue(any(x["id"] == sid for x in http(self.base + "/m/api/sessions", headers=h)[1]))
        msgs = http(self.base + f"/m/api/session/{sid}", headers=h)[1]["messages"]
        self.assertEqual(msgs[0]["content"], "sync me please")
        # a message made on the desktop (same store) appears on the phone, and the phone can continue the desktop chat
        self.eng.ask("desktop says hi", session_id=sid, engine="brain", cfg=self.config.load_config(), save=True)
        msgs = http(self.base + f"/m/api/session/{sid}", headers=h)[1]["messages"]
        self.assertTrue(any(m["content"] == "desktop says hi" for m in msgs))
        s, j = http(self.base + "/m/api/ask", {"message": "and back", "engine": "brain", "session": sid}, h)
        self.assertEqual(j["session"], sid)
        self.assertEqual(http(self.base + "/m/api/session/..%2f..%2fx", headers=h)[0], 404)

    def test_confirm_flow_deny_then_approve(self):
        h = self.ctl()
        E = self.eng
        E.PENDING["aa11"] = {"name": "run_python", "args": {"code": "print(6*7)"}, "exp": time.time() + 60}
        E.PENDING["bb22"] = {"name": "run_python", "args": {"code": "print('nope')"}, "exp": time.time() + 60}
        s, lst = http(self.base + "/m/api/pending", headers=h)
        ids = {p["id"] for p in lst}
        self.assertTrue({"aa11", "bb22"} <= ids)
        s, r = http(self.base + "/m/api/confirm", {"id": "bb22", "approve": False}, h)
        self.assertTrue(r["ok"])
        self.assertIn("Nothing was run", r["text"])
        self.assertNotIn("bb22", E.PENDING)
        s, r = http(self.base + "/m/api/confirm", {"id": "aa11", "approve": True}, h)
        self.assertIn("42", r["text"])
        s, r = http(self.base + "/m/api/confirm", {"id": "aa11", "approve": True}, h)      # can't run twice
        self.assertFalse(r["ok"])

    def test_live_trade_approval_roundtrip(self):
        h = self.ctl()
        out = {}
        th = threading.Thread(target=lambda: out.update(v=self.phone.request_live_approval("BUY 1000 units EURUSD", timeout=15)))
        th.start()
        for _ in range(50):
            lst = http(self.base + "/m/api/pending", headers=h)[1]
            lt = [p for p in lst if p["tool"] == "live trade"]
            if lt:
                break
            time.sleep(0.1)
        self.assertTrue(lt)
        self.assertIn("EURUSD", lt[0]["summary"])
        http(self.base + "/m/api/confirm", {"id": lt[0]["id"], "approve": True}, h)
        th.join(5)
        self.assertTrue(out["v"])
        # denied, then timeout, then no phone = never approved
        th = threading.Thread(target=lambda: out.update(v=self.phone.request_live_approval("SELL x", timeout=15)))
        th.start()
        time.sleep(0.4)
        aid = [p for p in self.phone.pending_list() if p["tool"] == "live trade"][0]["id"]
        http(self.base + "/m/api/confirm", {"id": aid, "approve": False}, h)
        th.join(5)
        self.assertFalse(out["v"])
        self.assertFalse(self.phone.request_live_approval("SELL y", timeout=0.3))           # nobody answers
        self.assertFalse(self.phone.resolve_live("lt-nope", True))

    def test_trader_hook_blocks_unapproved_live_orders(self):
        import inspect
        src = inspect.getsource(self.trader)
        self.assertIn("request_live_approval", src)
        self.assertLess(src.index("request_live_approval"), src.index("b.open(pair, direction"))

    def test_unlock_window_and_lock(self):
        h = self.ctl()
        st = self.phone._load()
        for d in st["devices"]:
            d["unlocked_until"] = time.time() - 5
        self.phone._save(st)
        s, j = http(self.base + "/m/api/sessions", headers=h)
        self.assertEqual((s, j.get("locked")), (401, True))
        self.assertEqual(http(self.base + "/m/api/unlock", {"pin": "000000"}, h)[0], 403)
        self.assertEqual(http(self.base + "/m/api/unlock", {"pin": PIN}, h)[0], 200)
        self.assertEqual(http(self.base + "/m/api/sessions", headers=h)[0], 200)
        http(self.base + "/m/api/lock", {}, h)
        self.assertEqual(http(self.base + "/m/api/sessions", headers=h)[0], 401)
        self.assertEqual(http(self.base + "/m/api/unlock", {"pin": PIN}, h)[0], 200)

    def test_control_stop_endpoint(self):
        h = self.ctl()
        self.assertEqual(http(self.base + "/m/api/control", {"action": "stop"}, h)[0], 200)
        self.assertEqual(http(self.base + "/m/api/control", {"action": "nuke"}, h)[0], 400)

    def test_watch_stream_sse_and_longpoll(self):
        from aiohub import activity
        h = self.ctl()
        tok = h["X-Phone-Token"]
        seq0 = activity.latest_seq()
        got = []

        def reader():
            req = urllib.request.Request(self.base + f"/m/api/watch?t={tok}&since={seq0}&frames=1")
            r = urllib.request.urlopen(req, timeout=20)
            self.assertEqual(r.headers["Content-Type"], "text/event-stream")
            for line in r:
                if line.startswith(b"data: "):
                    got.append(json.loads(line[6:]))
                    if any(g["kind"] == "run_end" for g in got):
                        return
        th = threading.Thread(target=reader, daemon=True)
        th.start()
        time.sleep(0.5)
        activity.new_run("s1", "watch test")
        activity.emit("step", engine="tools", step=1, tool="list_dir")
        activity.emit("tool_result", name="list_dir", output="a.txt\nb.txt")
        activity.emit("frame", jpg="QUJD", url="http://x")
        activity.emit("thinking", text="private reasoning")
        activity.end_run("done", "all good")
        th.join(10)
        kinds = [g["kind"] for g in got]
        self.assertTrue({"run_start", "step", "tool_result", "run_end"} <= set(kinds), kinds)
        self.assertIn("frame", kinds)
        self.assertNotIn("thinking", kinds)                      # reasoning tokens are never streamed to the phone
        # long-poll fallback, frames off
        s, j = http(self.base + f"/m/api/events?since={seq0}&frames=0", headers=h)
        self.assertEqual(s, 200)
        self.assertNotIn("frame", [e["kind"] for e in j["events"]])
        self.assertIn("run_end", [e["kind"] for e in j["events"]])


class RemoteGuardTests(ControlBase):
    FWD = {"X-Forwarded-For": "100.64.0.9"}

    def setCfg(self, **kw):
        c = self.config.load_config()
        c["phone"]["remote"].update(kw)
        self.config.save_config(c)

    def tearDown(self):
        self.setCfg(enabled=False, allowed_logins=[])

    def test_remote_off_by_default(self):
        self.assertFalse(self.config.load_config()["phone"]["remote"]["enabled"])
        self.assertEqual(http(self.base + "/m/", headers=self.FWD)[0], 403)
        h = self.ctl()
        self.assertEqual(http(self.base + "/m/api/status", headers={**h, **self.FWD})[0], 403)

    def test_remote_needs_control_and_pin(self):
        local = self.ctl()
        limited = self.lim()
        self.setCfg(enabled=True)
        self.assertEqual(http(self.base + "/m/api/status", headers={**limited, **self.FWD})[0], 403)       # limited phones: never remote
        self.assertEqual(self.pair("limited", None, headers=self.FWD)[0], 403)
        # remote pairing works for control level with the PIN
        s, j = self.pair("control", PIN, headers={"X-Forwarded-For": "100.64.0.9"})
        self.assertEqual(s, 200, j)
        rh = {"X-Phone-Token": j["token"], **self.FWD}
        st = self.phone._load()
        for d in st["devices"]:
            d["unlocked_until"] = 0
        self.phone._save(st)
        self.assertEqual(http(self.base + "/m/api/status", headers=rh)[0], 200)                # status is allowed while locked
        self.assertEqual(http(self.base + "/m/api/sessions", headers=rh)[1].get("locked"), True)
        self.assertEqual(http(self.base + "/m/api/ask", {"message": "x"}, rh)[0], 401)
        self.assertEqual(http(self.base + "/m/api/unlock", {"pin": PIN}, rh)[0], 200)
        self.assertEqual(http(self.base + "/m/api/sessions", headers=rh)[0], 200)
        st = self.phone._load()
        left = [d["unlocked_until"] - time.time() for d in st["devices"] if d.get("unlocked_until", 0) > time.time() and d["id"] == j["device"]][0]
        self.assertLess(left, 2.1 * 3600)                                                      # remote unlock is short

    def test_tailscale_login_allowlist(self):
        self.setCfg(enabled=True, allowed_logins=["me@example.com"])
        s, j = self.pair("control", PIN, headers={**self.FWD, "Tailscale-User-Login": "me@example.com"})
        self.assertEqual(s, 200)
        rh = {"X-Phone-Token": j["token"], **self.FWD}
        self.assertEqual(http(self.base + "/m/api/status", headers={**rh, "Tailscale-User-Login": "eve@example.com"})[0], 403)
        self.assertEqual(http(self.base + "/m/api/status", headers={**rh, "Tailscale-User-Login": "me@example.com"})[0], 200)

    def test_rate_limit_remote(self):
        self.setCfg(enabled=True)
        h = {**self.FWD, "X-Forwarded-For": "100.64.0.77"}
        codes = [http(self.base + "/m/", headers=h)[0] for _ in range(100)]
        self.assertIn(429, codes)
        self.assertEqual(codes[0], 200)

    def test_main_api_not_on_phone_port(self):
        self.setCfg(enabled=True)
        for p in ("/api/status", "/api/settings", "/api/phone"):
            self.assertIn(http(self.base + p, headers=self.FWD)[0], (401, 404))

    def test_security_headers(self):
        import urllib.request as u
        r = u.urlopen(self.base + "/m/", timeout=5)
        self.assertIn("frame-ancestors 'none'", r.headers["Content-Security-Policy"])
        self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")


class PwaTests(ControlBase):
    def test_pwa_assets(self):
        s, m = http(self.base + "/m/manifest.webmanifest")
        self.assertEqual((s, m["display"], m["start_url"]), (200, "standalone", "/m/"))
        for ic in m["icons"]:
            self.assertEqual(http(self.base + ic["src"])[0], 200)
        s, sw = http(self.base + "/m/sw.js")
        self.assertEqual(s, 200)
        self.assertIn(b"addEventListener(\"push\"", sw)
        self.assertEqual(http(self.base + "/m/icon-192.png")[1][:4], b"\x89PNG")
        self.assertIn(http(self.base + "/m/../../etc/passwd")[0], (401, 404))

    def test_page_has_pwa_links(self):
        s, body = http(self.base + "/m/")
        for needle in (b"manifest.webmanifest", b"apple-touch-icon", b"/m/ws", b"EventSource", b"Approve"):
            self.assertIn(needle, body)


class WebPushTests(unittest.TestCase):
    def test_aes_and_rfc8291_vector(self):
        from aiohub import webpush as w
        self.assertEqual(w.aes_block(w._expand(bytes(range(16))), list(bytes.fromhex("00112233445566778899aabbccddeeff"))).hex(), "69c4e0d86a7b0430d8cdb78070b4c55a")
        self.assertEqual(w.aes_gcm_encrypt(bytes(16), bytes(12), bytes(16)).hex(), "0388dace60b6a392f328c2b971b2fe78ab6e47d42cec13bdf53a67b21257bddf")
        b = w.b64d
        body = w.encrypt(b"When I grow up, I want to be a watermelon", b("BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"),
                         b("BTBZMqHH6r4Tts7J_aSIgg"), int.from_bytes(b("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), b("DGv6ra1nlYgDCS1FRnbzlw"))
        self.assertEqual(w.b64u(body), "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")

    def test_vapid_jwt_verifies(self):
        import tempfile
        os.environ["AIO_ROOT"] = tempfile.mkdtemp(prefix="aiohub-vapid-")
        from aiohub import webpush as w, pycert
        hdr = w.vapid_header("https://fcm.googleapis.com/fcm/send/abc")
        t = hdr.split("t=")[1].split(",")[0]
        k = hdr.split("k=")[1]
        head, claims, sig = t.split(".")
        pub = w.b64d(k)
        sig = w.b64d(sig)
        self.assertTrue(pycert.verify((int.from_bytes(pub[1:33], "big"), int.from_bytes(pub[33:], "big")), f"{head}.{claims}".encode(),
                                      int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")))
        self.assertEqual(json.loads(w.b64d(claims))["aud"], "https://fcm.googleapis.com")
        with self.assertRaises(ValueError):
            w.subscribe("d1", {"endpoint": "http://insecure", "keys": {}})


class RemoteHelperTests(unittest.TestCase):
    def test_commands_never_publish_main_api_or_funnel(self):
        from aiohub import remote
        t = remote.commands("tailscale", 8091)
        self.assertEqual(t["start"], ["tailscale", "serve", "--bg", "https+insecure://localhost:8091"])
        self.assertNotIn("funnel", " ".join(t["start"]))
        c = remote.commands("cloudflare", 8091)
        self.assertIn("https://localhost:8091", c["start"])
        for cmd in (t, c):
            self.assertNotIn("8089", json.dumps(cmd))
        with self.assertRaises(ValueError):
            remote.commands("ngrok", 1)


# ------------------------------------------------------------------ call loop over a real WebSocket
class CallLoopTests(ControlBase):
    def setUp(self):
        super().setUp()
        V = self.voice
        self._saved = (V.transcribe, V.synthesize, V.tts_available, V.stt_available, self.eng.ask)
        self.heard = []
        V.transcribe = lambda cfg, wav: (self.heard.append(len(wav)) or {"text": "what is the plan for today"})
        V.synthesize = lambda cfg, text: (time.sleep(self.tts_delay), wav_bytes())[1]
        V.tts_available = V.stt_available = lambda cfg: True
        self.tts_delay = 0.0
        self.reply = "Here is the plan. First we check the news. Then we write the report. After that we send it. Finally we relax."
        orig = self._saved[4]

        def fake_ask(text, **kw):
            if kw.get("source") == "phone-control" or kw.get("source") == "phone-call":
                time.sleep(self.ask_delay)
                return {"text": self.reply, "engine": "brain", "session": kw.get("session_id") or "callsess", "mode": kw.get("mode"), "via": "local"}
            return orig(text, **kw)
        self.ask_delay = 0.0
        self.eng.ask = fake_ask

    def tearDown(self):
        V = self.voice
        V.transcribe, V.synthesize, V.tts_available, V.stt_available, self.eng.ask = self._saved

    def connect(self):
        from aiohub import wsock
        h = self.ctl()
        c = wsock.client_connect("127.0.0.1", self.sport, "/m/ws?t=" + h["X-Phone-Token"])
        return c

    def drain(self, c, until, timeout=15):
        """Collect frames until predicate(msgs, bins) is true."""
        msgs, bins = [], []
        t0 = time.time()
        c.sock.settimeout(1.0)
        while time.time() - t0 < timeout:
            try:
                kind, data = c.recv()
            except Exception as e:
                if "timed out" in str(e):
                    if until(msgs, bins):
                        break
                    continue
                break
            if kind == "binary":
                bins.append(data)
            else:
                msgs.append(json.loads(data))
            if until(msgs, bins):
                break
        return msgs, bins

    def speak(self, c, ms=1200, gap=1000):
        pcm = tone_pcm(ms) + silence_pcm(gap)
        for i in range(0, len(pcm), 3200):                     # 100 ms chunks like a phone would send
            c.send(pcm[i:i + 3200], op=2)
            time.sleep(0.004)

    def test_full_turn_transcript_reply_and_sentence_audio(self):
        c = self.connect()
        try:
            msgs, _ = self.drain(c, lambda m, b: any(x["type"] == "ready" for x in m), 5)
            self.assertTrue(any(x["type"] == "ready" and x["control"] for x in msgs))
            self.speak(c)
            msgs, bins = self.drain(c, lambda m, b: any(x["type"] == "done" for x in m))
            types = [x["type"] for x in msgs]
            self.assertIn("transcript", types)
            self.assertEqual([x for x in msgs if x["type"] == "transcript"][0]["text"], "what is the plan for today")
            self.assertEqual([x for x in msgs if x["type"] == "reply"][0]["text"], self.reply)
            self.assertEqual(len(bins), 5)                                     # 5 sentences -> 5 audio frames, streamed one by one
            self.assertEqual([struct.unpack(">I", b[:4])[0] for b in bins], [1, 2, 3, 4, 5])
            self.assertEqual(bins[0][4:8], b"RIFF")
            states = [x["state"] for x in msgs if x["type"] == "state"]
            self.assertEqual(states[:3], ["thinking", "speaking", "listening"])
            self.assertEqual(len(self.heard), 1)
            self.assertGreater(self.heard[0], 40000)                           # ~1.2 s of audio reached the recogniser
        finally:
            c.close()

    def test_background_noise_below_threshold_is_ignored(self):
        c = self.connect()
        try:
            pcm = tone_pcm(1500, amp=120, freq=90) + silence_pcm(900)
            for i in range(0, len(pcm), 3200):
                c.send(pcm[i:i + 3200], op=2)
            msgs, _ = self.drain(c, lambda m, b: any(x["type"] == "transcript" for x in m), 3)
            self.assertFalse(any(x["type"] == "transcript" for x in msgs))
            self.assertEqual(self.heard, [])
        finally:
            c.close()

    def test_barge_in_stops_the_speech(self):
        self.tts_delay = 0.35
        self.reply = ". ".join(f"Sentence number {i} of the long answer" for i in range(12)) + "."
        c = self.connect()
        try:
            self.speak(c)
            msgs, bins = self.drain(c, lambda m, b: len(b) >= 2, 15)
            self.assertGreaterEqual(len(bins), 2)
            talk = tone_pcm(900, amp=9000, freq=300)                            # the user starts talking over it
            for i in range(0, len(talk), 3200):
                c.send(talk[i:i + 3200], op=2)
                time.sleep(0.02)
            msgs2, bins2 = self.drain(c, lambda m, b: any(x["type"] == "stop_audio" for x in m), 5)
            self.assertTrue(any(x["type"] == "stop_audio" for x in msgs2))
            n_after = len(bins2)
            time.sleep(1.0)
            msgs3, bins3 = self.drain(c, lambda m, b: False, 1.2)
            self.assertLess(len(bins) + n_after + len(bins3), 12)              # most of the 12 sentences were never spoken
        finally:
            c.close()

    def test_narrates_during_long_task(self):
        from aiohub import activity
        self.ask_delay = 9.0
        c = self.connect()
        try:
            self.speak(c)

            def feeder():
                time.sleep(3.0)
                activity.emit("browser_action", action="goto", args="example.com")
                time.sleep(4.5)
                activity.emit("browser_page", url="http://example.com", title="Example", items=3)
            threading.Thread(target=feeder, daemon=True).start()
            msgs, bins = self.drain(c, lambda m, b: any(x["type"] == "done" for x in m), 30)
            nar = [x["text"] for x in msgs if x["type"] == "narrate"]
            self.assertTrue(any("Opening the site" in n for n in nar), nar)
            self.assertTrue(any("Found it" in n for n in nar), nar)
            self.assertGreaterEqual(len(bins), 6)                              # narration lines + the 5 answer sentences
        finally:
            c.close()

    def test_voice_stop_command_and_hangup(self):
        self.voice.transcribe = lambda cfg, wav: {"text": "Stop."}
        c = self.connect()
        try:
            self.speak(c)
            msgs, bins = self.drain(c, lambda m, b: any(x["type"] == "state" and x["state"] == "listening" for x in m) and bins_ok(b), 8)
            self.assertEqual(len(bins), 1)                                     # "Okay, stopped."
            c.send(json.dumps({"type": "hangup"}))
        finally:
            c.close()

    def test_call_rejected_without_token_and_for_limited(self):
        from aiohub import wsock
        with self.assertRaises(Exception):
            wsock.client_connect("127.0.0.1", self.sport, "/m/ws?t=bad")
        lt = self.lim()["X-Phone-Token"]
        c = wsock.client_connect("127.0.0.1", self.sport, "/m/ws?t=" + lt)       # limited phones can call, but only with their restricted agents
        try:
            msgs, _ = self.drain(c, lambda m, b: any(x["type"] == "ready" for x in m), 5)
            self.assertFalse([x for x in msgs if x["type"] == "ready"][0]["control"])
        finally:
            c.close()


def bins_ok(b):
    return len(b) >= 1


class VadUnitTests(unittest.TestCase):
    def test_vad_and_sentence_split(self):
        from aiohub import phonecall as pc
        v = pc.VAD()
        quiet = silence_pcm(20)
        loud = tone_pcm(20, 5000)
        self.assertEqual(v.feed(quiet), "silence")
        self.assertEqual(v.feed(loud), "speech")
        self.assertGreater(v.threshold(1.8), v.threshold(1.0))
        s = pc.sentences("Hello there. How are you? **Fine** thanks!\nBye now.")
        self.assertEqual(len(s), 4)
        self.assertNotIn("**", " ".join(s))
        long = " ".join(f"This is sentence number {i} of a very long reply." for i in range(60))
        out = pc.sentences(long)
        self.assertEqual(out[-1], "The rest is on your screen.")
        self.assertLess(len(out), 25)

    def test_websocket_frames_roundtrip(self):
        from aiohub import wsock
        self.assertEqual(wsock.accept_key("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")       # RFC 6455 example


if __name__ == "__main__":
    unittest.main()
