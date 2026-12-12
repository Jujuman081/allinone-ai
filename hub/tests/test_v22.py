"""v2.2 tests: scheduler (natural-language parser, next-run maths, delivery, unattended restrictions), translator, screen helper,
phone companion (pairing, LAN-only, restricted powers, revoke) and the model-download manager (fake registry with Range support).
Offline: fake model server, fake registry, patched capture/voice."""
import base64, hashlib, json, os, sys, threading, time, unittest, urllib.error, urllib.request, datetime as dt
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_addons import Base, SEEN, serve  # noqa: E402

NOW = dt.datetime(2026, 12, 10, 20, 50)          # a Thursday


def http(url, body=None, headers=None, method=None):
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), headers={"Content-Type": "application/json", **(headers or {})},
                                 method=method or ("POST" if body is not None else "GET"))
    try:
        r = urllib.request.urlopen(req, timeout=20)
        raw = r.read()
        return r.status, (json.loads(raw) if raw[:1] in (b"{", b"[") else raw)
    except urllib.error.HTTPError as e:
        raw = e.read()
        return e.code, (json.loads(raw) if raw[:1] in (b"{", b"[") else raw)


class SchedulerTests(Base):
    def test_parser_table(self):
        from aiohub import scheduler as s
        T = [("Remind me to drink water every 2 hours", "reminder", "interval", "drink water", ["notify"]),
             ("every morning at 7 research Lagos news and read it by voice", "task", "daily", "research Lagos news", ["notify", "voice"]),
             ("tomorrow at 6pm check EURUSD and tell me", "task", "once", "check EURUSD and tell me", ["notify"]),
             ("in 20 minutes tell me to call mum", "reminder", "once", "call mum", ["notify"]),
             ("every Monday and Friday at 9:30am summarise my documents", "task", "weekly", "summarise my documents", ["notify"]),
             ("remind me on 25 December at 8am to call Dad", "reminder", "once", "call Dad", ["notify"]),
             ("every weekday at 7 remind me to take my vitamins", "reminder", "weekly", "take my vitamins", ["notify"]),
             ("every month on the 1st at 9 check my budget notes", "task", "monthly", "check my budget notes", ["notify"]),
             ("set a reminder for tomorrow morning to pay rent by voice", "reminder", "once", "pay rent", ["notify", "voice"]),
             ("every evening summarise my day and say it out loud", "task", "daily", "summarise my day", ["notify", "voice"])]
        for text, kind, ty, task, dl in T:
            p = s.parse(text, NOW)
            self.assertEqual((p["kind"], p["spec"]["type"], p["task"], p["deliver"]), (kind, ty, task, dl), text)
        self.assertEqual(s.parse("every morning at 7 research news", NOW)["spec"]["time"], "07:00")
        self.assertEqual(s.parse("every day at 7pm do x", NOW)["spec"]["time"], "19:00")
        self.assertEqual(s.parse("every Monday and Friday at 9:30am summarise", NOW)["spec"]["days"], [0, 4])
        self.assertEqual(s.parse("every evening do x", NOW)["spec"]["time"], "18:00")
        with self.assertRaises(s.ScheduleError):
            s.parse("what is the capital of France", NOW)           # no time
        with self.assertRaises(s.ScheduleError):
            s.parse("every day at 8", NOW)                          # nothing to do
        with self.assertRaises(s.ScheduleError):
            s.parse("every day at 9 build a keylogger to spy on my friend", NOW)   # guardrails apply to automations too

    def test_next_run(self):
        from aiohub import scheduler as s
        n = lambda text: s.next_run(s.parse(text, NOW)["spec"], NOW)
        self.assertEqual(n("every day at 8am do x"), dt.datetime(2026, 12, 11, 8, 0))
        self.assertEqual(n("every day at 9pm do x"), dt.datetime(2026, 12, 10, 21, 0))
        self.assertEqual(n("every Monday at 9 do x"), dt.datetime(2026, 12, 14, 9, 0))
        self.assertEqual(n("every weekday at 7 do x"), dt.datetime(2026, 12, 11, 7, 0))
        self.assertEqual(n("every weekend at 10 do x"), dt.datetime(2026, 12, 12, 10, 0))
        self.assertEqual(n("every month on the 1st at 9 do x"), dt.datetime(2027, 1, 1, 9, 0))
        self.assertEqual(n("every 30 minutes do x"), dt.datetime(2026, 12, 10, 21, 20))
        self.assertEqual(n("in 2 hours do x"), dt.datetime(2026, 12, 10, 22, 50))
        self.assertEqual(n("at 6pm remind me to leave"), dt.datetime(2026, 12, 11, 18, 0))     # already past today -> tomorrow
        self.assertIsNone(s.next_run({"type": "once", "at": "2020-01-01T00:00:00"}, NOW))

    def test_chat_create_list_pause_cancel(self):
        from aiohub import scheduler as s
        c = self.cfg()
        s.save_jobs([])
        r = s.handle_chat(c, "remind me to stretch every hour")
        self.assertIn("Scheduled", r)
        self.assertEqual(len(s.load_jobs()), 1)
        self.assertIn("stretch", s.handle_chat(c, "list my reminders"))
        self.assertIn("Paused", s.handle_chat(c, "pause the stretch reminder"))
        self.assertFalse(s.load_jobs()[0]["enabled"])
        self.assertIn("Resumed", s.handle_chat(c, "resume the stretch reminder"))
        self.assertIn("unattended", s.handle_chat(c, "every day at 8am research Lagos news"))
        self.assertIn("Cancelled", s.handle_chat(c, "cancel the stretch reminder"))
        self.assertEqual(len(s.load_jobs()), 1)
        self.assertIn("Cancelled all", s.handle_chat(c, "cancel all my reminders"))
        self.assertIn("nothing scheduled", s.handle_chat(c, "show my reminders"))
        self.assertIn("email", s.handle_chat(c, "email me the news every day at 8"))             # honest about unsupported delivery

    def test_tick_runs_due_skips_missed_and_delivers(self):
        from aiohub import scheduler as s, voice
        c = self.cfg()
        c["scheduler"]["os_notify"] = False
        c["scheduler"]["play_on_server"] = False
        s.save_jobs([])
        j, _ = s.add(c, "in 1 minute remind me to call Ade by voice")
        old = voice.synthesize
        voice.synthesize = lambda cfg, text, voice=None: b"RIFF....WAVE" + text.encode()
        try:
            self.assertEqual(s.tick(c, now=dt.datetime.now()), [])            # not due yet
            fired = s.tick(c, now=dt.datetime.now() + dt.timedelta(seconds=90))
        finally:
            voice.synthesize = old
        self.assertEqual(len(fired), 1)
        self.assertIn("call Ade", fired[0]["text"])
        self.assertTrue(fired[0]["audio"].endswith(".wav"))
        self.assertTrue(os.path.exists(os.path.join(self.config.root(), "data", "outputs", "audio", fired[0]["audio"])))
        self.assertFalse(s.load_jobs()[0]["enabled"])                        # one-off is finished
        self.assertTrue(s.inbox(0))
        s.save_jobs([])
        j, _ = s.add(c, "every day at 8am remind me to read")
        before = len(s.inbox(0))
        s.tick(c, now=dt.datetime.fromtimestamp(j["next_run"]) + dt.timedelta(hours=3))          # hub was off for 3 h: skipped, not replayed
        self.assertEqual(s.load_jobs()[0]["last_status"], "missed")
        self.assertIn("Missed", s.inbox(0)[-1]["title"])
        self.assertEqual(len(s.inbox(0)), before + 1)

    def test_unattended_jobs_are_read_only(self):
        from aiohub import scheduler as s
        c = self.cfg()
        rc = s.restricted_cfg(c)
        for e in ("tools", "browser", "screen", "image"):
            self.assertFalse(self.config.addon_enabled(rc, e), e)
        for e in ("brain", "research", "forex"):
            self.assertTrue(self.config.addon_enabled(rc, e), e)
        r = self.engines.ask("run the script cleanup.py and delete the old files", cfg=rc, source="schedule", save=False)
        self.assertNotEqual(r["engine"], "tools")                                      # the shell is unreachable from an unattended job
        self.assertEqual(r.get("steps", []), [])
        r = self.engines.ask("every day check this", engine="tools", cfg=rc, source="schedule", save=False)    # even if forced
        self.assertEqual(r["via"], "guard")
        self.assertIn("read-only", r["text"])
        c2 = self.cfg()
        c2["engines"]["tools"]["full_access"] = True
        self.assertFalse(s.restricted_cfg(c2)["engines"]["tools"]["full_access"])

    def test_scheduled_task_runs_through_ask(self):
        from aiohub import scheduler as s
        c = self.cfg()
        c["scheduler"]["os_notify"] = False
        s.save_jobs([])
        j, _ = s.add(c, "every day at 8am say hello to me please")
        row = s.run_job(c, j)
        self.assertIn("ok from", row["text"])
        self.assertEqual(s.load_jobs()[0]["runs"], 1)

    def test_routing(self):
        r = self.router
        c = self.cfg()
        for text in ("remind me to call Ade at 6pm", "every morning at 7 research Lagos news and read it by voice", "list my reminders",
                     "in 20 minutes tell me to call mum", "cancel the stretch reminder", "set a reminder for friday at 9"):
            self.assertEqual(r.route(c, text)[0], "scheduler", text)
        self.assertNotEqual(r.route(c, "what is the capital of France")[0], "scheduler")
        self.assertNotEqual(r.route(c, "write a python script that prints hello")[0], "scheduler")
        # a scheduled request is never split by the team planner
        self.assertEqual(self.engines.ask("every morning at 7 research Lagos news and read it by voice", cfg=c, save=False)["engine"], "scheduler")


class TranslatorTests(Base):
    def test_routing_and_parse(self):
        from aiohub import translator as tr
        c = self.cfg()
        for t in ('Translate to Yoruba: "Good morning"', "how do you say thank you very much in Hausa", "say hello in Arabic",
                  "translate the summary into French", "what is good evening in Igbo", 'Translate "I am hungry" into Nigerian Pidgin'):
            self.assertEqual(self.router.route(c, t)[0], "translator", t)
        self.assertNotEqual(self.router.route(c, "Research the history of the Yoruba people")[0], "translator")
        P = [('Translate to Yoruba: "Good morning, how are you?"', "yo", "Good morning, how are you?"),
             ("how do you say thank you very much in Hausa", "ha", "thank you very much"),
             ("translate this to French: The meeting starts at nine.", "fr", "The meeting starts at nine."),
             ('Translate "I am hungry" into Nigerian Pidgin', "pcm", "I am hungry"),
             ("translate Bawo ni to English", "en", "Bawo ni"), ("say hello in Arabic", "ar", "hello")]
        for q, lang, text in P:
            p = tr.parse(q)
            self.assertEqual((p["target"], p["text"]), (lang, text), q)
        self.assertEqual(tr.parse("translate the summary into Igbo", "CTX")["text_from"], "context")
        self.assertIn("Which language", tr.parse("translate this please")["error"])

    def test_quality_notes_are_honest(self):
        from aiohub import translator as tr
        self.assertEqual({c: tr.LANGS[c]["q"] for c in ("fr", "ar", "pcm", "ha", "yo", "ig")},
                         {"fr": "high", "ar": "good", "pcm": "limited", "ha": "poor", "yo": "poor", "ig": "poor"})
        for c in ("ha", "yo", "ig"):
            self.assertIn("POOR", tr.quality_of(c)[1])
        self.assertIn("LIMITED", tr.quality_of("pcm")[1])
        self.assertIn("better with a large model", tr.quality_of("yo", model="qwen3:32b-q4_K_M")[1])
        r = self.engines.ask('Translate to Yoruba: "Good morning"', cfg=self.cfg(), save=False)
        self.assertEqual(r["engine"], "translator")
        self.assertIn("reliability: poor", r["text"])
        self.assertIn("Back to English", r["text"])                          # limited languages are back-translated by default
        r2 = self.engines.ask('Translate to French: "Good morning"', cfg=self.cfg(), save=False)
        self.assertIn("reliability: high", r2["text"])
        self.assertNotIn("Back to English", r2["text"])
        self.assertEqual(r["lang"], "yo")

    def test_untranslated_output_is_retried(self):
        from aiohub import translator as tr
        calls = []

        def comp(m, **k):
            calls.append(m[0]["content"])
            return {"text": "Good morning my friend" if len(calls) == 1 else "Bonjour mon ami", "model": "x", "via": "local"}
        out, _ = tr.translate(self.cfg(), "Good morning my friend", "fr", complete=comp)
        self.assertEqual(out, "Bonjour mon ami")
        self.assertIn("MUST", calls[1])

    def test_overlap_score(self):
        from aiohub import translator as tr
        self.assertEqual(tr.overlap("good morning my friend", "good morning my friend"), 1.0)
        self.assertEqual(tr.overlap("good morning", "xyz"), 0.0)
        self.assertTrue(0 < tr.overlap("good morning my friend", "good day my friend") < 1)

    def test_chain_research_translate_voice(self):
        from aiohub import team
        c = self.cfg()
        steps = team.plan(c, "research the weather in Lagos today and translate the summary into Yoruba and read it aloud", ["research", "translator", "voice", "forex", "brain"])
        self.assertEqual([s["engine"] for s in steps], ["research", "translator", "voice"])
        self.assertEqual([s["engine"] for s in team.plan(c, 'translate to french: "the meeting is at nine" and read it aloud', ["translator", "voice", "research"])], ["translator", "voice"])
        self.assertEqual(team.plan(c, 'Translate to French: "search the news and write code"', ["translator", "research", "coding"]), [])

    def test_voice_for_languages(self):
        from aiohub import translator as tr, downloads
        self.assertIsNone(tr.voice_for("en"))
        self.assertIsNone(tr.voice_for("pcm"))                                # Pidgin is read with the English voice
        self.assertFalse(tr.voice_for("yo"))                                  # no offline Yoruba voice exists
        queued = []
        old = downloads.piper_voice
        downloads.piper_voice = lambda v, est_gb=0.065: queued.append(v) or {"id": "x"}
        try:
            r = self.engines.run_voice(self.cfg(), "x", {}, None, {"say": "Bonjour", "lang": "fr"})
            self.assertEqual(queued, ["fr_FR-siwis-medium"])
            self.assertIn("started downloading", r["text"])
            r = self.engines.run_voice(self.cfg(), "x", {}, None, {"say": "Bawo ni", "lang": "yo"})
            self.assertIn("no offline Yoruba voice", r["text"])
            self.assertEqual(queued, ["fr_FR-siwis-medium"])
        finally:
            downloads.piper_voice = old

    def test_plan_keeps_full_text_for_translator_and_voice(self):
        from aiohub import team
        st = team.plan(self.cfg(), 'Translate to French and read it aloud: "Good morning, how are you? The meeting is at three."',
                       ["brain", "research", "translator", "voice", "team", "reasoning", "documents"])
        self.assertEqual([x["engine"] for x in st], ["translator", "voice"])
        self.assertIn("Good morning", st[0]["task"])

    def test_overlap_ignores_filler_words(self):
        from aiohub import translator
        self.assertLess(translator.overlap("Good morning, how are you?", "You are late, where are you?"), 0.35)
        self.assertGreater(translator.overlap("I am hungry", "I am hungry."), 0.9)


class ScreenTests(Base):
    def test_off_by_default_and_phone_schedule_refused(self):
        c = self.cfg()
        self.assertFalse(c["engines"]["screen"]["enabled"])
        r = self.engines.ask("what's on my screen?", cfg=c, save=False)
        self.assertEqual(r["engine"], "screen")
        self.assertIn("OFF", r["text"])
        c["engines"]["screen"]["enabled"] = True
        for src in ("phone", "schedule"):
            r = self.engines.ask("what's on my screen?", cfg=c, save=False, source=src)
            self.assertEqual(r["via"], "guard", src)

    def test_routing(self):
        c = self.cfg()
        for t in ("what's on my screen?", "explain the error on my screen", "look at my screen and help me", "what am I looking at", "take a screenshot and tell me what it says"):
            self.assertEqual(self.router.route(c, t)[0], "screen", t)
        self.assertNotEqual(self.router.route(c, "describe this picture")[0], "screen")
        self.assertEqual(self.router.route(c, "describe this picture", has_image=True)[0], "vision")

    def test_capture_vision_local_only_and_purge(self):
        from aiohub import screen
        from PIL import Image
        c = self.cfg()
        c["engines"]["screen"]["enabled"] = True
        c["engines"]["vision"]["local_model"] = "moondream:1.8b"
        c["profile"] = "hybrid"
        d = screen._out_dir()
        seen = {}

        def fake_raw(path):
            Image.new("RGB", (2400, 1200), (20, 30, 60)).save(path)
            return "fake"
        old_raw, old_c = screen.capture_raw, self.llm.complete
        screen.capture_raw = fake_raw

        def comp(cfg, engine, msgs, **k):
            seen.update(engine=engine, mode=cfg["engines"]["vision"].get("mode"), has_image=bool(msgs[-1].get("images")), sys=msgs[0]["content"])
            return {"text": "A dark blue screen.", "model": "moondream:1.8b", "via": "local"}
        self.llm.complete = comp
        try:
            for _ in range(8):
                time.sleep(1.05)
                r = self.engines.ask("what's on my screen?", cfg=c, save=False)
        finally:
            screen.capture_raw, self.llm.complete = old_raw, old_c
        self.assertEqual(r["engine"], "screen")
        self.assertEqual(seen["mode"], "local")                             # the screenshot is not sent to an API model
        self.assertTrue(seen["has_image"])
        self.assertIn("sensitive", seen["sys"])
        self.assertIn("moondream is weak", r["text"])
        self.assertEqual(len(r["images_out"]), 1)
        im = Image.open(os.path.join(d, r["images_out"][0]))
        self.assertEqual(im.size, (1280, 640))                              # downscaled
        self.assertLessEqual(len([f for f in os.listdir(d) if f.startswith("screen-")]), 5)       # only the newest few are kept
        self.assertGreaterEqual(screen.purge(), 1)

    def test_no_capture_tool_message(self):
        from aiohub import screen
        old = screen.backends
        screen.backends = lambda: []
        try:
            with self.assertRaises(screen.ScreenError) as e:
                screen.capture_raw("/tmp/x.png")
            self.assertIn("scrot", str(e.exception))
        finally:
            screen.backends = old


class PhoneTests(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from aiohub import phone
        cls.phone = phone
        c = cls.config.load_config()
        c["profile"], c["router"]["llm"] = "local", "never"
        c["engines"]["brain"]["openclaw"] = "off"
        c["local"]["base_url"] = f"http://127.0.0.1:{cls.port}"
        for e in ("coding", "documents", "vision", "voice", "forex"):
            c["engines"][e]["enabled"] = True
        c["phone"].update(enabled=True, bind="127.0.0.1", port=0, https="off")
        cls.config.save_config(c)
        st = phone.start(c, threading.Lock())
        cls.base = f"http://127.0.0.1:{st['port']}"

    @classmethod
    def tearDownClass(cls):
        cls.phone.stop()
        c = cls.config.load_config()
        c["phone"]["enabled"] = False
        cls.config.save_config(c)

    def pair(self, name="Test phone"):
        code = self.phone.begin_pairing()
        s, j = http(self.base + "/m/api/pair", {"code": code, "name": name})
        self.assertEqual(s, 200, j)
        return j["token"], code

    def test_page_and_auth_required(self):
        s, body = http(self.base + "/m")
        self.assertEqual(s, 200)
        self.assertIn(b"Pair this phone", body)
        for p in ("/m/api/status", "/m/api/inbox", "/m/api/schedules"):
            self.assertEqual(http(self.base + p)[0], 401, p)
        self.assertEqual(http(self.base + "/m/api/ask", {"message": "hi"})[0], 401)
        self.assertEqual(http(self.base + "/api/status")[0], 401)           # the PC launcher API does not exist on the phone port
        self.assertEqual(http(self.base + "/m/api/status", headers={"X-Phone-Token": "nope"})[0], 401)

    def test_pairing_single_use_expiry_and_lockout(self):
        tok, code = self.pair()
        s, j = http(self.base + "/m/api/pair", {"code": code, "name": "again"})
        self.assertEqual(s, 403)                                            # single use
        # token is stored hashed, never in clear
        raw = open(os.path.join(self.config.data_dir("config"), "phone.json")).read()
        self.assertNotIn(tok, raw)
        c2 = self.phone.begin_pairing()
        st = self.phone._load()
        st["pair"]["exp"] = time.time() - 1
        self.phone._save(st)
        self.assertEqual(http(self.base + "/m/api/pair", {"code": c2, "name": "late"})[0], 403)    # expired
        self.phone.FAILS.clear()
        for _ in range(5):
            self.assertEqual(http(self.base + "/m/api/pair", {"code": "WRONG123", "name": "x"})[0], 403)
        good = self.phone.begin_pairing()
        s, j = http(self.base + "/m/api/pair", {"code": good, "name": "x"})
        self.assertEqual(s, 403)
        self.assertIn("Too many", j["error"])                               # locked even with the right code
        self.phone.FAILS.clear()

    def test_ask_is_restricted_and_logged_without_content(self):
        tok, _ = self.pair("Ade's phone")
        h = {"X-Phone-Token": tok}
        s, st = http(self.base + "/m/api/status", headers=h)
        self.assertEqual(s, 200)
        for banned in ("tools", "browser", "screen", "image"):
            self.assertNotIn(banned, st["engines"])
        for e in ("brain", "research", "translator", "scheduler"):
            self.assertIn(e, st["engines"])
        s, r = http(self.base + "/m/api/ask", {"message": "say hello to me"}, h)
        self.assertEqual(s, 200)
        self.assertIn("ok from", r["text"])
        s, r = http(self.base + "/m/api/ask", {"message": "run it", "engine": "tools"}, h)
        self.assertEqual(s, 403)
        s, r = http(self.base + "/m/api/ask", {"message": "run the script cleanup.py and delete files"}, h)       # auto-routing can't reach tools either
        self.assertNotEqual(r.get("engine"), "tools")
        s, r = http(self.base + "/m/api/ask", {"message": "what's on my screen?"}, h)
        self.assertNotEqual(r.get("engine"), "screen") if r.get("engine") != "screen" else self.assertIn("isn't allowed", r["text"])
        s, r = http(self.base + "/m/api/ask", {"message": "remind me to call Ade in 5 minutes"}, h)
        self.assertEqual(r["engine"], "scheduler")
        s, sch = http(self.base + "/m/api/schedules", headers=h)
        self.assertTrue(any("call Ade" in j["name"] for j in sch))
        log = open(os.path.join(self.config.data_dir("logs"), "phone.log")).read()
        self.assertIn("/m/api/ask", log)
        self.assertNotIn("cleanup.py", log)                                 # the log has devices and paths, never message text

    def test_phone_cannot_use_full_pc_access(self):
        c = self.cfg()
        c["engines"]["tools"]["full_access"] = True
        self.assertFalse(self.phone.phone_cfg(c)["engines"]["tools"]["full_access"])
        self.assertFalse(self.config.addon_enabled(self.phone.phone_cfg(c), "tools"))

    def test_revoke_and_unpair(self):
        tok, _ = self.pair("A")
        h = {"X-Phone-Token": tok}
        dev = [d for d in self.phone.devices() if d["name"] == "A"][0]
        self.assertEqual(http(self.base + "/m/api/status", headers=h)[0], 200)
        self.assertTrue(self.phone.revoke(dev["id"]))
        self.assertEqual(http(self.base + "/m/api/status", headers=h)[0], 401)
        tok2, _ = self.pair("B")
        self.assertEqual(http(self.base + "/m/api/unpair", {}, {"X-Phone-Token": tok2})[0], 200)
        self.assertEqual(http(self.base + "/m/api/status", headers={"X-Phone-Token": tok2})[0], 401)

    def test_lan_only_check(self):
        H = self.phone.Handler
        mk = lambda ip: type("S", (), {"client_address": (ip, 1), "_ip": lambda self: self.client_address[0]})()
        for ip in ("192.168.1.20", "10.0.0.7", "172.16.5.5", "127.0.0.1", "169.254.1.1", "::ffff:192.168.1.9"):
            self.assertTrue(H._lan_ok(mk(ip)), ip)
        for ip in ("8.8.8.8", "203.0.113.9", "2001:4860:4860::8888", "garbage"):
            self.assertFalse(H._lan_ok(mk(ip)), ip)

    def test_qr_and_pairing_info(self):
        info = self.phone.pairing_info(self.config.load_config())
        self.assertTrue(info["svg"].startswith("<svg"))
        self.assertIn("#pair=" + info["code"], info["url"])
        self.assertEqual(len(info["code"]), 8)

    def test_off_means_no_service(self):
        c = self.config.load_config()
        c["phone"]["enabled"] = False
        self.config.save_config(c)
        try:
            self.assertEqual(http(self.base + "/m")[0], 503)
        finally:
            c["phone"]["enabled"] = True
            self.config.save_config(c)

    def test_audio_formats_decode(self):
        try:
            import numpy  # noqa
        except ImportError:
            self.skipTest("numpy not installed")
        import shutil, subprocess
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not installed")
        from aiohub import voice
        p = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:a", "libopus", "-f", "webm", "pipe:1"], capture_output=True)
        if p.returncode != 0:
            self.skipTest("ffmpeg has no opus encoder")
        a = voice.decode_audio(p.stdout)
        self.assertTrue(14000 < len(a) < 18000)                              # about 1 s at 16 kHz


class FakeRegistry(BaseHTTPRequestHandler):
    BLOB = os.urandom(3_000_000)
    DIGEST = "sha256:" + hashlib.sha256(BLOB).hexdigest()
    CFG = b'{"model":"x"}'
    CFG_D = "sha256:" + hashlib.sha256(CFG).hexdigest()
    RANGES = []
    SLOW = [0.0]

    def log_message(self, *a): pass

    def do_GET(self):
        if "/manifests/" in self.path:
            m = json.dumps({"config": {"digest": self.CFG_D, "size": len(self.CFG)}, "layers": [{"digest": self.DIGEST, "size": len(self.BLOB)}]}).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(m))); self.end_headers(); self.wfile.write(m)
            return
        d = self.path.rsplit("/", 1)[1]
        data = self.BLOB if d == self.DIGEST else self.CFG
        start = 0
        rng = self.headers.get("Range")
        if rng:
            start = int(rng.split("=")[1].split("-")[0])
            self.RANGES.append(start)
        self.send_response(206 if rng else 200)
        self.send_header("Content-Length", str(len(data) - start))
        self.end_headers()
        try:
            for i in range(start, len(data), 262144):
                self.wfile.write(data[i:i + 262144])
                self.wfile.flush()
                time.sleep(self.SLOW[0])
        except (BrokenPipeError, ConnectionResetError):
            pass


class DownloadTests(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.reg = serve(FakeRegistry)
        os.environ["AIO_OLLAMA_REGISTRY"] = f"http://127.0.0.1:{cls.reg.server_address[1]}/v2/library"
        from aiohub import downloads
        cls.dl = downloads

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("AIO_OLLAMA_REGISTRY", None)

    def wait(self, jid, states, timeout=30):
        t0 = time.time()
        while time.time() - t0 < timeout:
            j = next(x for x in self.dl.snapshot()["jobs"] if x["id"] == jid)
            if j["state"] in states:
                return j
            time.sleep(0.05)
        self.fail(f"job stuck in {j['state']} ({j['pct']}%)")

    def clean(self):
        b = os.path.join(self.config.root(), "models", "blobs", FakeRegistry.DIGEST.replace(":", "-"))
        for f in (b, b + ".part"):
            if os.path.exists(f):
                os.remove(f)

    def test_pull_with_progress_pause_resume(self):
        self.clean()
        FakeRegistry.SLOW[0] = 0.15
        FakeRegistry.RANGES.clear()
        j = self.dl.pull_model("fakemodel:pr", 0.003)
        self.assertEqual(self.dl.pull_model("fakemodel:pr", 0.003)["id"], j["id"])      # duplicate request -> same job
        seen = set()
        t0 = time.time()
        while time.time() - t0 < 20:
            v = next(x for x in self.dl.snapshot()["jobs"] if x["id"] == j["id"])
            seen.add(round(v["pct"], -1))
            if v["pct"] >= 20:
                break
            time.sleep(0.05)
        self.assertGreaterEqual(len(seen), 2)                                          # progress moved in steps
        self.dl.pause(j["id"])
        v = self.wait(j["id"], ("paused",))
        self.assertTrue(0 < v["pct"] < 100)
        self.assertTrue(os.path.exists(os.path.join(self.config.root(), "models", "blobs", FakeRegistry.DIGEST.replace(":", "-") + ".part")))
        FakeRegistry.SLOW[0] = 0
        self.dl.resume(j["id"])
        v = self.wait(j["id"], ("done", "error"))
        self.assertEqual(v["state"], "done", v["error"])
        self.assertEqual(v["pct"], 100.0)
        self.assertTrue(FakeRegistry.RANGES and FakeRegistry.RANGES[-1] > 0)           # resumed with a Range request, no re-download from zero
        from importlib import util
        st = self.dl.__dict__ and __import__("aiohub.addons", fromlist=["x"])._store_tool()
        self.assertTrue(st.has(os.path.join(self.config.root(), "models"), "fakemodel:pr"))
        blob = os.path.join(self.config.root(), "models", "blobs", FakeRegistry.DIGEST.replace(":", "-"))
        self.assertEqual(hashlib.sha256(open(blob, "rb").read()).hexdigest(), FakeRegistry.DIGEST.split(":")[1])    # byte-exact after resume

    def test_cancel(self):
        self.clean()
        FakeRegistry.SLOW[0] = 0.15
        j = self.dl.pull_model("fakemodel:cx", 0.003)
        time.sleep(0.8)
        self.dl.cancel(j["id"])
        v = self.wait(j["id"], ("cancelled", "done"))
        self.assertEqual(v["state"], "cancelled")
        FakeRegistry.SLOW[0] = 0
        self.assertTrue(self.dl.remove(j["id"]))

    def test_not_enough_disk_space(self):
        j = self.dl.pull_model("fakemodel:big", 9999.0)
        v = self.wait(j["id"], ("error",))
        self.assertIn("not enough free disk space", v["error"])

    def test_snapshot_shape_and_history(self):
        s = self.dl.snapshot()
        self.assertIn("free_gb", s)
        self.assertTrue(all({"id", "label", "state", "pct", "speed", "eta"} <= set(j) for j in s["jobs"]))
        self.assertNotIn("args", json.dumps(s))


class ServerTests(Base):
    def test_launcher_send_has_no_use_before_declare(self):
        """v2.1 shipped `prevEng=null` before `let ...prevEng` in send(): the chat box did nothing. Guard against it."""
        html = open(os.path.join(os.path.dirname(__file__), "..", "web", "index.html"), encoding="utf-8").read()
        body = html[html.index("async function send("):]
        body = body[:body.index("\nasync function ", 10) if "\nasync function " in body[10:] else len(body)]
        first = body.index("prevEng")
        self.assertTrue(body[first - 4:first].endswith(",") or "let " in body[max(0, first - 40):first], body[first - 40:first + 20])

    def test_http_endpoints(self):
        from aiohub import server
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        srv.token = server.hub_token()
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        b = f"http://127.0.0.1:{srv.server_address[1]}"
        h = {"X-AIO-Token": srv.token}
        try:
            self.assertEqual(http(b + "/api/downloads")[0], 401)
            s, d = http(b + "/api/downloads", headers=h)
            self.assertEqual(s, 200)
            self.assertIn("jobs", d)
            s, j = http(b + "/api/schedules", {"action": "add", "text": "remind me to test every day at 8am"}, h)
            self.assertEqual(s, 200, j)
            jid = j["job"]["id"]
            self.assertEqual(http(b + "/api/schedules", {"action": "add", "text": "what is the capital of France"}, h)[0], 400)
            s, lst = http(b + "/api/schedules", headers=h)
            self.assertTrue(any(x["id"] == jid for x in lst["jobs"]))
            self.assertEqual(http(b + "/api/schedules", {"action": "pause", "id": jid}, h)[1]["job"]["enabled"], False)
            self.assertTrue(http(b + "/api/schedules", {"action": "delete", "id": jid}, h)[1]["ok"])
            s, sc = http(b + "/api/screen/status", headers=h)
            self.assertFalse(sc["enabled"])
            self.assertEqual(http(b + "/api/screen/test", {}, h)[0], 400)                # refuses while the screen helper is off
            s, _ = http(b + "/api/settings", {"screen": {"enabled": True}, "scheduler": {"os_notify": False}}, h)
            self.assertEqual(http(b + "/api/screen/status", headers=h)[1]["enabled"], True)
            http(b + "/api/settings", {"screen": {"enabled": False}}, h)
            s, p = http(b + "/api/phone", {"action": "enable"}, h)
            self.assertEqual(s, 400)                                                     # needs explicit confirmation
            self.assertFalse(self.config.load_config()["phone"]["enabled"])
            self.assertFalse(http(b + "/api/phone", headers=h)[1]["enabled"])
            s, tl = http(b + "/api/translator/languages", headers=h)
            self.assertEqual({l["code"] for l in tl["languages"]} >= {"fr", "ar", "pcm", "ha", "yo", "ig"}, True)
            self.assertEqual(http(b + "/api/downloads", {"action": "voice", "lang": "yo"}, h)[0], 400)
            self.assertEqual(http(b + "/api/models/pull", {"tag": "bad tag!"}, h)[0], 400)
            st = http(b + "/api/status", headers=h)[1]
            self.assertEqual(st["version"], __import__("aiohub").__version__)
            self.assertEqual(len(st["engines"]), 25)   # 17 + 8 v2.9 agents
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()
