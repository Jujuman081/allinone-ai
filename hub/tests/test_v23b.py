"""v2.3 tests, part 2: model-based team planner (DAG, parallel steps within RAM limits, progress events), scheduler event triggers,
documents folder watcher, streamed / persistent text-to-speech, NLLB routing. Offline."""
import json, os, stat, sys, tempfile, threading, time, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_addons import Base  # noqa: E402


class PlannerTests(Base):
    def setUp(self):
        from aiohub import team, activity, engines
        self.team, self.activity, self.E = team, activity, engines
        self._ram = team.ram_free_gb
        team.ram_free_gb = lambda: 32.0
        self.saved = dict(engines.RUNNERS)
        self.log = []

        def mk(name, secs=0.4):
            def run(cfg, task, session, skill=None, req=None):
                t0 = time.time()
                time.sleep(secs)
                self.log.append((name, t0, time.time()))
                return {"text": f"{name} result for: {task[:30]}", "via": "local", "model": "fake"}
            return run
        for n in ("research", "forex", "coding", "documents", "vision", "image", "reasoning"):
            engines.RUNNERS[n] = mk(n)

    def tearDown(self):
        self.team.ram_free_gb = self._ram
        self.E.RUNNERS.clear()
        self.E.RUNNERS.update(self.saved)

    def run_plan(self, steps, cap="3"):
        c = self.cfg()
        c["team"] = {"auto": True, "max_parallel": cap, "planner": "auto"}
        c["engines"]["browser"]["enabled"] = False
        t0 = time.time()
        seq0 = self.activity.latest_seq()
        r = self.E.run_team(c, "do all the things for the user please", "sess", None, {"steps": steps})
        return r, time.time() - t0, seq0

    def test_normalize_validates_model_plans(self):
        T = self.team
        allowed = ["research", "forex", "coding", "voice", "brain"]
        raw = [{"id": "a", "engine": "research", "task": "x", "after": []}, {"id": "b", "engine": "nope", "task": "y"},
               {"id": "c", "engine": "coding", "task": "z", "after": ["a", "ghost", "c"]}, "junk", {"id": "d", "engine": "team"}]
        out = T.normalize(raw, allowed, "t")
        self.assertEqual([s["engine"] for s in out], ["research", "coding"])
        self.assertEqual(out[1]["after"], ["a"])                          # unknown + self dependencies dropped
        cyc = T.normalize([{"id": "a", "engine": "research", "after": ["b"]}, {"id": "b", "engine": "coding", "after": ["a"]}], allowed)
        self.assertEqual({s["id"]: s["after"] for s in cyc}, {"a": [], "b": ["a"]})   # a cycle falls back to stage order
        many = T.normalize([{"engine": "research", "task": str(i)} for i in range(12)], allowed)
        self.assertEqual(len(many), T.MAX_STEPS)
        self.assertEqual(T.normalize("not a list", allowed), [])
        # rule plans get stage dependencies
        rs = T.ensure_deps([{"engine": "research", "task": "a"}, {"engine": "forex", "task": "b"}, {"engine": "coding", "task": "c"}])
        self.assertEqual([s["after"] for s in rs], [[], ["s1"], ["s1"]] if False else [[], ["s1"], ["s1"]])

    def test_llm_plan_parses_json_and_survives_garbage(self):
        T = self.team
        orig = T.llm.complete
        try:
            T.llm.complete = lambda *a, **k: {"text": 'Sure!\n[{"id":"a","engine":"research","task":"find news","after":[]},{"id":"b","engine":"forex","task":"chart","after":[]},{"id":"c","engine":"coding","task":"script","after":["a","b"]}]'}
            steps = T.llm_plan(self.cfg(), "big job", ["research", "forex", "coding", "team"])
            self.assertEqual([(s["id"], s["after"]) for s in steps], [("a", []), ("b", []), ("c", ["a", "b"])])
            T.llm.complete = lambda *a, **k: {"text": "I cannot comply"}
            self.assertEqual(T.llm_plan(self.cfg(), "big job", ["research"]), [])
        finally:
            T.llm.complete = orig

    def test_parallel_independent_steps_and_dependency_order(self):
        steps = [{"id": "a", "engine": "research", "task": "find news", "after": []}, {"id": "b", "engine": "forex", "task": "check chart", "after": []},
                 {"id": "c", "engine": "coding", "task": "write script", "after": ["a", "b"]}]
        r, secs, seq0 = self.run_plan(steps, cap="3")
        t = {n: (a, b) for n, a, b in self.log}
        self.assertLess(t["forex"][0], t["research"][1])                  # a and b overlapped
        self.assertGreaterEqual(t["coding"][0], max(t["research"][1], t["forex"][1]) - 0.01)   # c waited for both
        self.assertEqual([c["engine"] for c in r["chain"]][:3], ["research", "forex", "coding"])
        self.assertEqual(r["chain"][2]["after"], ["a", "b"])
        evs = self.activity.since(seq0, timeout=0.1)
        kinds = [e["kind"] for e in evs]
        self.assertIn("team_plan", kinds)
        states = [(e["id"], e["state"]) for e in evs if e["kind"] == "team_step"]
        self.assertIn(("a", "running"), states)
        self.assertIn(("c", "done"), states)
        plan = [e for e in evs if e["kind"] == "team_plan"][0]
        self.assertEqual((plan["total"], plan["cap"]), (3, 3))

    def test_cap_one_runs_sequentially(self):
        steps = [{"id": "a", "engine": "research", "task": "x", "after": []}, {"id": "b", "engine": "forex", "task": "y", "after": []}]
        r, secs, _ = self.run_plan(steps, cap="1")
        t = {n: (a, b) for n, a, b in self.log}
        self.assertGreaterEqual(t["forex"][0], t["research"][1] - 0.01)
        self.assertGreaterEqual(secs, 0.8)

    def test_heavy_models_never_overlap_and_low_ram_forces_serial(self):
        steps = [{"id": "a", "engine": "vision", "task": "look", "after": []}, {"id": "b", "engine": "image", "task": "draw", "after": []},
                 {"id": "c", "engine": "research", "task": "read", "after": []}]
        self.run_plan(steps, cap="3")
        t = {n: (a, b) for n, a, b in self.log}
        v, i = t["vision"], t["image"]
        self.assertTrue(v[1] <= i[0] + 0.02 or i[1] <= v[0] + 0.02, "two heavy models overlapped")
        self.assertLess(t["research"][0], max(v[1], i[1]))                # but a light step ran alongside
        self.assertEqual(self.team.effective_cap({"profile": "local"}, 3, free_gb=3.0), 1)
        self.assertEqual(self.team.effective_cap({"profile": "local"}, 3, free_gb=20.0), 3)
        self.assertEqual(self.team.effective_cap({"profile": "api"}, 3, free_gb=3.0), 3)

    def test_failed_step_does_not_block_dependants(self):
        def boom(cfg, task, session, skill=None, req=None):
            raise RuntimeError("kaboom")
        self.E.RUNNERS["forex"] = boom
        steps = [{"id": "a", "engine": "forex", "task": "x", "after": []}, {"id": "b", "engine": "coding", "task": "y", "after": ["a"]}]
        r, _, seq0 = self.run_plan(steps, cap="3")
        self.assertEqual([c["ok"] for c in r["chain"][:2]], [False, True])
        self.assertTrue(any(e.get("state") == "failed" for e in self.activity.since(seq0, timeout=0.1) if e["kind"] == "team_step"))

    def test_auto_gate_for_model_planner(self):
        T = self.team
        c = self.cfg()
        c["team"] = {"auto": True, "max_parallel": "auto", "planner": "auto"}
        allowed = ["team", "research", "forex"]
        self.assertFalse(T.wants_model_plan(c, "what is the weather", allowed))
        long = "first look up the latest central bank news, then compare it with last week's chart notes, and also prepare a short brief for my boss for tomorrow morning"
        self.assertTrue(T.wants_model_plan(c, long, allowed))
        c["team"]["planner"] = "rules"
        self.assertFalse(T.wants_model_plan(c, long, allowed))


class TriggerTests(Base):
    def setUp(self):
        from aiohub import triggers, scheduler
        self.T, self.S = triggers, scheduler
        self.prices = {"EURUSD": 1.0900}
        self.rsi_vals = None
        T = triggers
        self._f, self._h = T.FETCH, T.HTTP

        def fetch(pair, interval, bars):
            if self.rsi_vals is not None:
                return [{"t": i, "o": v, "h": v + 0.001, "l": v - 0.001, "c": v} for i, v in enumerate(self.rsi_vals)]
            p = self.prices[pair]
            return [{"t": i, "o": p, "h": p + 0.001 * (i % 3), "l": p - 0.001, "c": p} for i in range(bars)]
        T.FETCH = fetch
        self.page = "<html><body>Out of stock</body></html>"
        T.HTTP = lambda url: self.page
        scheduler.save_jobs([])
        self.cfg_ = self.cfg()

    def tearDown(self):
        self.T.FETCH, self.T.HTTP = self._f, self._h
        self.S.save_jobs([])

    def test_parse_table(self):
        P = self.T.parse
        C = lambda s: P(s)["cond"]
        self.assertEqual(C("tell me when EURUSD goes above 1.0950"), {"kind": "price", "pair": "EURUSD", "op": ">=", "value": 1.095})
        self.assertEqual(C("alert me if GBP/USD drops below 1.25")["op"], "<=")
        self.assertEqual(C("let me know when USDJPY hits 150.5")["op"], "cross")
        self.assertEqual(C("alert me when EURUSD RSI falls below 30 on the daily"), {"kind": "rsi", "pair": "EURUSD", "tf": "1d", "op": "<=", "value": 30.0})
        self.assertEqual(C("notify me when EURUSD rsi goes above 70")["op"], ">=")
        self.assertEqual(C("notify me if EURUSD moves more than 0.5% in an hour"), {"kind": "move", "pair": "EURUSD", "amount": 0.5, "unit": "pct", "window_s": 3600})
        self.assertEqual(C("tell me when https://shop.example.com/x says 'in stock'")["contains"], "in stock")
        self.assertTrue(C("tell me when https://x.org/news changes")["changes"])
        p = P("alert me when EURUSD rises above 1.1 keep watching, check every 10 minutes and say it out loud")
        self.assertTrue(p["repeat"])
        self.assertEqual((p["poll_s"], p["deliver"], p["cooldown_s"]), (600, ["notify", "voice"], 3600))
        self.assertEqual(P("tell me when EURUSD goes above 1.1 check every 5 seconds")["poll_s"], 60)           # floor
        for bad in ("alert me when gold drops", "tell me when EURUSD is interesting", "tell me when https://x.org/ is nice", "alert me when EURUSD RSI is weird"):
            with self.assertRaises(self.T.TriggerError):
                P(bad)
        with self.assertRaises(self.T.TriggerError):
            P("tell me when EURUSD above 1.1 and build a keylogger to spy on my friend")

    def test_routes_to_scheduler_not_forex_or_brain(self):
        c = self.cfg()
        for t in ("tell me when EURUSD goes above 1.0950", "alert me when EURUSD RSI falls below 30", "watch https://x.org and tell me when it says hello"):
            self.assertEqual(self.router.route(c, t, use_llm="never")[0], "scheduler", t)
        self.assertEqual(self.router.route(c, "what is the EURUSD rsi right now", use_llm="never")[0], "forex")
        self.assertNotEqual(self.router.route(c, "tell me when the French revolution started", use_llm="never")[0], "scheduler")

    def run_tick(self, now_ts=None):
        jobs = self.S.load_jobs()
        for j in jobs:
            j["next_run"] = time.time() - 1                         # due now
        self.S.save_jobs(jobs)
        return self.S.tick(self.cfg_, None)

    def test_price_alert_fires_once_then_switches_off(self):
        self.S.handle_chat(self.cfg_, "tell me when EURUSD goes above 1.0950")
        self.assertEqual(self.S.load_jobs()[0]["kind"], "watch")
        self.assertEqual(self.run_tick(), [None])                    # below the level: quiet
        self.assertEqual(self.S.load_jobs()[0]["last_status"], "watching")
        n0 = len(self.S.inbox(0))
        self.prices["EURUSD"] = 1.0960
        fired = self.run_tick()
        self.assertEqual(len(fired), 1)
        self.assertIn("EURUSD is", fired[0]["text"])
        j = self.S.load_jobs()[0]
        self.assertFalse(j["enabled"])                               # one-shot
        self.assertEqual(len(self.S.inbox(0)), n0 + 1)
        self.assertEqual(self.run_tick(), [])                        # disabled: nothing more

    def test_repeat_with_cooldown_and_cross(self):
        self.S.handle_chat(self.cfg_, "alert me when EURUSD goes below 1.0950 keep watching")
        self.prices["EURUSD"] = 1.0900
        n0 = len(self.S.inbox(0))
        self.assertEqual(len(self.run_tick()), 1)
        self.assertEqual(len(self.run_tick()), 1)                    # still below, but cooling down: returns None row
        self.assertEqual(len(self.S.inbox(0)) - n0, 1)               # only one notification
        self.assertTrue(self.S.load_jobs()[0]["enabled"])
        self.S.save_jobs([])
        self.S.handle_chat(self.cfg_, "tell me when EURUSD hits 1.1000")
        self.prices["EURUSD"] = 1.09
        self.run_tick()
        self.assertEqual(self.S.load_jobs()[0]["state"]["side"], False)
        self.prices["EURUSD"] = 1.101
        self.assertEqual(len([r for r in self.run_tick() if r]), 1)  # crossed upward

    def test_rsi_and_move_and_web(self):
        self.S.handle_chat(self.cfg_, "alert me when EURUSD RSI falls below 30")
        self.rsi_vals = [1.2 - 0.002 * i for i in range(120)]        # relentless decline -> RSI ~0
        self.assertEqual(len([r for r in self.run_tick() if r]), 1)
        self.rsi_vals = None
        self.S.save_jobs([])
        self.S.handle_chat(self.cfg_, "notify me if EURUSD moves more than 0.05% in an hour")
        self.assertEqual(len([r for r in self.run_tick() if r]), 1)  # fake candles have a 0.2% range
        self.S.save_jobs([])
        self.S.handle_chat(self.cfg_, "watch https://shop.example.com/item and tell me when it says 'in stock'")
        self.assertEqual([r for r in self.run_tick() if r], [])
        self.page = "<html><script>x</script><body>NOW <b>In Stock</b>!</body></html>"
        self.assertEqual(len([r for r in self.run_tick() if r]), 1)
        self.S.save_jobs([])
        self.S.handle_chat(self.cfg_, "tell me when https://x.org/news changes")
        self.run_tick()
        self.page = "<html>different</html>"
        self.assertEqual(len([r for r in self.run_tick() if r]), 1)

    def test_data_errors_are_quiet_then_reported_once(self):
        self.S.handle_chat(self.cfg_, "tell me when EURUSD goes above 1.2")
        self.T.FETCH = lambda *a: (_ for _ in ()).throw(RuntimeError("no data"))
        rows = []
        for _ in range(13):
            rows += [r for r in self.run_tick() if r]
        self.assertEqual(len(rows), 1)
        self.assertIn("can't read the data", rows[0]["text"])
        self.assertTrue(self.S.load_jobs()[0]["enabled"])

    def test_listing_and_cancel(self):
        self.S.handle_chat(self.cfg_, "tell me when EURUSD goes above 1.2")
        txt = self.S.handle_chat(self.cfg_, "list my reminders")
        self.assertIn("👁", txt)
        self.assertIn("watching: EURUSD", self.S.job_view(self.S.load_jobs()[0])["when"])
        self.assertIn("never trades", self.S.handle_chat(self.cfg_, "tell me when EURUSD goes above 1.3"))
        self.assertIn("Cancelled", self.S.handle_chat(self.cfg_, "cancel all my reminders"))


class DocWatchTests(Base):
    def setUp(self):
        from aiohub import docwatch, docs
        self.W, self.D = docwatch, docs
        self.dir = tempfile.mkdtemp(prefix="aiohub-watch-")
        self.cfg_ = self.cfg()
        self.cfg_["docwatch"] = {"enabled": True, "folders": [self.dir], "interval_s": 10, "recursive": True, "remove_deleted": True, "notify": True}
        # clean slate
        for f in list(self.D.listing()["files"]):
            self.D.remove(f["name"])
        self.W._save({})

    def write(self, name, text, age=10):
        p = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
        t = time.time() - age
        os.utime(p, (t, t))
        return p

    def names(self):
        return sorted(f["name"] for f in self.D.listing()["files"])

    def test_add_change_remove_and_settle(self):
        base = os.path.basename(self.dir)
        self.write("a.txt", "The quarterly report mentions zebras and invoices. " * 5)
        self.write("sub/b.md", "# Notes\nMarkdown about giraffes. " * 5)
        self.write("skip.exe", "binary")
        self.write("~$lock.txt", "temp lock file text " * 5)
        self.write("fresh.txt", "still being written " * 5, age=0)
        r = self.W.scan(self.cfg_)
        self.assertEqual(sorted(r["added"]), [f"{base}/a.txt", f"{base}/sub/b.md"])
        self.assertEqual(r["pending"], 1)                                    # fresh.txt hasn't settled yet
        self.assertEqual(self.W.scan(self.cfg_)["added"], [])                # nothing new: no rework
        hits = self.D.search(self.cfg_, "zebras", 3)
        self.assertTrue(hits)
        self.write("a.txt", "Totally different content about elephants and budgets. " * 5)
        r = self.W.scan(self.cfg_)
        self.assertEqual(r["changed"], [f"{base}/a.txt"])
        os.remove(os.path.join(self.dir, "sub", "b.md"))
        r = self.W.scan(self.cfg_)
        self.assertEqual(r["removed"], [f"{base}/sub/b.md"])
        self.assertNotIn(f"{base}/sub/b.md", self.names())
        os.utime(os.path.join(self.dir, "fresh.txt"), (time.time() - 20, time.time() - 20))
        self.assertEqual(self.W.scan(self.cfg_)["added"], [f"{base}/fresh.txt"])

    def test_unreadable_file_is_not_retried_every_pass_and_budget(self):
        self.write("empty.txt", " ")
        r = self.W.scan(self.cfg_)
        self.assertEqual(len(r["errors"]), 1)
        self.assertEqual(self.W.scan(self.cfg_)["errors"], [])
        for i in range(30):
            self.write(f"f{i}.txt", f"document number {i} about topic {i} " * 6)
        r = self.W.scan(self.cfg_)
        self.assertEqual(len(r["added"]), self.W.MAX_PER_SCAN)
        self.assertEqual(r["pending"], 5)
        self.assertEqual(len(self.W.scan(self.cfg_)["added"]), 5)

    def test_missing_folder_reported_and_disabled_by_default(self):
        self.cfg_["docwatch"]["folders"] = [os.path.join(self.dir, "nope")]
        self.assertIn("folder not found", self.W.scan(self.cfg_)["errors"][0])
        self.assertFalse(self.config.DEFAULTS["docwatch"]["enabled"])


class TtsTests(Base):
    def make_fake_piper(self):
        d = tempfile.mkdtemp(prefix="aiohub-fakepiper-")
        exe = os.path.join(d, "piper")
        with open(exe, "w") as f:
            f.write("#!%s\n" % sys.executable + '''
import sys, json, os, wave, time, struct
a = sys.argv[1:]
def arg(n, d=None):
    return a[a.index(n) + 1] if n in a else d
def wav(path, n=800):
    w = wave.open(path, "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050); w.writeframes(struct.pack("<h", 300) * n); w.close()
if "--json-input" in a:
    out = arg("--output_dir", ".")
    i = 0
    for line in sys.stdin:
        i += 1
        p = os.path.join(out, "u%d.wav" % i); wav(p, 400 + 100 * len(json.loads(line)["text"]))
        print(p, flush=True)
else:
    text = sys.stdin.read()
    o = arg("--output_file")
    if o == "-":
        import io
        b = io.BytesIO(); w = wave.open(b, "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050); w.writeframes(b"\\0\\0" * 500); w.close(); sys.stdout.buffer.write(b.getvalue())
    else:
        wav(o)
''')
        os.chmod(exe, 0o755)
        model = os.path.join(d, "v.onnx")
        open(model, "wb").write(b"x")
        return exe, model

    def test_persistent_piper_streams_sentences_and_falls_back(self):
        from aiohub import voice
        exe, model = self.make_fake_piper()
        cfg = self.cfg()
        old = (voice.piper_paths, voice.tts_available)
        voice.piper_paths = lambda c, v=None: (exe, model)
        voice.tts_available = lambda c: True
        try:
            out = list(voice.stream_sentences(cfg, "First sentence here. Second one follows! And a **third**?"))
            self.assertEqual([i for i, _, _ in out], [0, 1, 2])
            self.assertEqual(len(voice._PiperProc.PROCS), 1)                  # one process reused for all sentences
            self.assertTrue(all(w[:4] == b"RIFF" for _, _, w in out))
            self.assertNotIn("**", out[2][1])
            pid = list(voice._PiperProc.PROCS.values())[0].proc.pid
            voice.synthesize(cfg, "Another one.")
            self.assertEqual(list(voice._PiperProc.PROCS.values())[0].proc.pid, pid)
            list(voice._PiperProc.PROCS.values())[0].proc.kill()               # crash: next call falls back / restarts
            time.sleep(0.2)
            self.assertEqual(voice.synthesize(cfg, "After a crash.")[:4], b"RIFF")
            cfg["engines"]["voice"]["persistent_tts"] = False
            self.assertEqual(voice.synthesize(cfg, "One shot.")[:4], b"RIFF")
        finally:
            voice.stop_piper()
            voice.piper_paths, voice.tts_available = old


class NllbRoutingTests(Base):
    def test_routing_settings_and_fallback(self):
        from aiohub import translator as tr, nllb
        c = self.cfg()
        orig = nllb.best_installed
        try:
            nllb.best_installed = lambda prefer=None: None
            self.assertFalse(tr.use_nllb(c, "ha", "en"))                       # not installed: chat model path
            nllb.best_installed = lambda prefer=None: "600m"
            self.assertTrue(tr.use_nllb(c, "ha", "en"))
            self.assertTrue(tr.use_nllb(c, "en", "yo"))
            self.assertFalse(tr.use_nllb(c, "fr", "en"))                        # non-African languages are untouched
            self.assertFalse(tr.use_nllb(c, "pcm", "en"))                       # Pidgin is not an NLLB language
            c["engines"]["translator"]["african"] = "llm"
            self.assertFalse(tr.use_nllb(c, "ha", "en"))
            self.assertEqual(tr.quality_of("ha", c, "", nllb=True)[0], "fair")
            self.assertNotEqual(tr.quality_of("ha", c, "", nllb=False)[0], "fair")
        finally:
            nllb.best_installed = orig

    def test_engine_uses_nllb_then_falls_back_when_it_fails(self):
        from aiohub import translator as tr
        E = self.engines
        c = self.cfg()
        c["engines"]["translator"]["verify"] = "never"
        o = (tr.use_nllb, tr.translate_nllb)
        try:
            tr.use_nllb = lambda cfg, tgt, src=None: True
            tr.translate_nllb = lambda cfg, text, tgt, src=None: ("Ina kwana", {"via": "local", "model": "nllb-test"})
            r = E.run_translator(c, "translate good morning into Hausa", "s", None, {})
            self.assertIn("Ina kwana", r["text"])
            self.assertEqual(r["quality"], "fair")
            tr.translate_nllb = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("ctranslate2 missing"))
            r = E.run_translator(c, "translate good morning into Hausa", "s", None, {})
            self.assertTrue(r["text"])                                          # still answers (chat model), no crash
            self.assertNotEqual(r.get("quality"), "fair")
        finally:
            tr.use_nllb, tr.translate_nllb = o


if __name__ == "__main__":
    unittest.main()


class LightReasoningRetry(Base):
    """v2.3 final pass: a reasoning model that burns the light-mode cap on hidden thinking must not return an empty answer."""

    def test_retry_when_thinking_ate_the_cap(self):
        from unittest import mock
        from aiohub import llm, config
        cfg = self.cfg()
        calls = []

        def fake(cfg_, model, messages, think=False, max_tokens=None, timeout=600, stream_cb=None, guard_marker=False):
            calls.append((think, max_tokens))
            if max_tokens:
                return {"text": "", "thinking": "hmm...", "truncated": True, "model": model, "via": "local"}
            return {"text": "391", "thinking": "17*23", "truncated": False, "model": model, "via": "local"}
        with mock.patch.object(llm, "call_local", fake):
            r = llm.complete(cfg, "reasoning", [{"role": "system", "content": "s"}, {"role": "user", "content": "17*23?"}], mode="light")
        self.assertEqual(r["text"], "391")
        self.assertEqual(len(calls), 2)
        self.assertIsNone(calls[1][1])
        self.assertTrue(any("retried" in n for n in r["notes"]))
