"""v2.1 tests: long-term memory (secret refusal), self-learning skills, team-mode planner/chain/reviewer, hardware tiers and per-engine model
switching, activity/watch controls, wake-word matching. Offline: fake model server, patched runners."""
import json, os, sys, threading, time, unittest
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_addons import Base, SEEN  # noqa: E402


class MemoryTests(Base):
    def test_secrets_never_stored(self):
        from aiohub import memory
        c = self.cfg()
        for bad in ("my password is hunter2", "api key: sk-abcdefghijklmnop123456", "card 4111 1111 1111 1111", "ghp_abcdefghijklmnopqrstuvwx",
                    "my seed phrase is apple banana cherry", "token = abcdefghijklmnopqrstuvwxyz0123456789"):
            ok, msg, e = memory.add(c, bad)
            self.assertFalse(ok, bad)
        self.assertNotIn("hunter2", json.dumps(memory.list_all()))

    def test_add_search_context_edit_forget(self):
        from aiohub import memory
        c = self.cfg()
        memory.forget_all()
        ok, msg, e = memory.add(c, "I live in Lagos and prefer short answers")
        self.assertTrue(ok)
        self.assertEqual(memory.add(c, "I live in Lagos and prefer short answers")[1], "already known")
        self.assertTrue(memory.search(c, "where do I live"))
        self.assertIn("Lagos", memory.context(c, "plan my commute in Lagos"))
        self.assertTrue(memory.edit(e["id"], "I live in Abuja")[0])
        self.assertIn("Abuja", memory.list_all()[0]["text"])
        self.assertFalse(memory.edit(e["id"], "password: abc123xyz")[0])
        self.assertTrue(memory.forget(e["id"]))
        self.assertEqual(memory.list_all(), [])

    def test_chat_commands(self):
        from aiohub import memory
        c = self.cfg()
        memory.forget_all()
        self.assertIn("Noted", memory.handle_command(c, "remember that my favourite colour is green")["text"])
        self.assertIn("green", memory.handle_command(c, "what do you remember about me?")["text"])
        self.assertIn("Forgotten", memory.handle_command(c, "forget my favourite colour")["text"])
        self.assertIn("secret", memory.handle_command(c, "remember that my password is hunter2")["text"])
        self.assertIn("Open Memory", memory.handle_command(c, "forget everything")["text"])      # no accidental wipe from chat
        self.assertIsNone(memory.handle_command(c, "what is the weather"))

    def test_memory_is_injected_and_extraction_is_gated(self):
        from aiohub import memory
        c = self.cfg()
        memory.forget_all()
        memory.add(c, "I prefer answers in French")
        del SEEN[:]
        self.llm.RUN.memory = memory.context(c, "give me a tip about answers")
        r = self.engines.ask("give me a tip about answers", engine="brain", cfg=c, save=False)
        self.assertTrue(r["text"])
        self.assertTrue(memory.PERSONAL_RE.search("I live in Lagos"))
        self.assertFalse(memory.PERSONAL_RE.search("what is the capital of France"))

    def test_http_memory_api_and_forget_all_needs_confirm(self):
        import urllib.request, urllib.error
        from aiohub import server
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        srv.token = server.hub_token()
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def call(path, body=None):
            req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, headers={"X-AIO-Token": srv.token, "Content-Type": "application/json"})
            try:
                return json.load(urllib.request.urlopen(req))
            except urllib.error.HTTPError as e:
                return {"_code": e.code, **json.loads(e.read())}
        r = call("/api/memory/add", {"text": "I work as a nurse"})
        self.assertTrue(r["ok"])
        self.assertEqual(call("/api/memory/add", {"text": "my pin is 1234"})["_code"], 400)
        self.assertEqual(len(call("/api/memory/list?q=nurse")["items"]), 1)
        self.assertEqual(call("/api/memory/forget_all", {})["_code"], 400)
        self.assertTrue(call("/api/memory/forget_all", {"confirm": "FORGET EVERYTHING"})["ok"])
        srv.shutdown()


class SkillTests(Base):
    def test_offer_save_match_delete(self):
        from aiohub import skillgen, store
        c = self.cfg()
        res = {"engine": "tools", "via": "local", "steps": [{"tool": "write_file", "args": {"path": "report.csv", "content": "a,b"}, "result": "wrote"},
                                                          {"tool": "run_python", "args": {"code": "print(open('report.csv').read())"}, "result": "a,b"}]}
        o = skillgen.offer(c, "create a csv report of sales figures and print the report", res)
        self.assertIsNotNone(o)
        self.assertNotIn("content", json.dumps(o["body"]))
        self.assertIsNone(skillgen.offer(c, "x", {"engine": "tools", "steps": [res["steps"][0]]}))                 # single step: no offer
        self.assertIsNone(skillgen.offer(c, "x", dict(res, via="error")))
        name = skillgen.save(o["name"], o["description"], o["engine"], o["body"], o["triggers"])
        self.assertIn(name, [s["name"] for s in store.list_skills()])
        m = skillgen.match(c, "please create a csv report of the sales figures and print it")
        self.assertEqual(m["name"], name)
        self.assertIsNone(skillgen.match(c, "what is the capital of France"))
        c["skills"]["reuse"] = False
        self.assertIsNone(skillgen.match(c, "create a csv report of sales figures and print the report"))
        self.assertTrue(skillgen.delete(name))

    def test_secrets_are_redacted_in_learned_steps(self):
        from aiohub import skillgen
        c = self.cfg()
        res = {"engine": "tools", "via": "local", "steps": [{"tool": "run_shell", "args": {"cmd": "curl -H 'x: sk-abcdefghijklmnop1234567890' https://a.b"}, "result": "ok"},
                                                          {"tool": "run_shell", "args": {"cmd": "ls"}, "result": "ok"}]}
        o = skillgen.offer(c, "call the service and list the folder", res)
        self.assertNotIn("sk-abcdefghijklmnop", o["body"])


class TeamTests(Base):
    ALLOWED = ["brain", "research", "tools", "reasoning", "coding", "documents", "vision", "voice", "image", "forex", "browser"]

    def test_planner(self):
        from aiohub import team
        c = self.cfg()
        p = team.plan(c, "research EURUSD news, analyse the chart, and tell me the summary by voice", self.ALLOWED)
        self.assertEqual([s["engine"] for s in p], ["research", "forex", "voice"])
        p = team.plan(c, "find the latest Python release, then write a script that prints it and run it", self.ALLOWED)
        self.assertEqual([s["engine"] for s in p][:2], ["research", "coding"])
        for single in ("search the latest EURUSD news", "what is the capital of France, answer by voice", "what's the weather today",
                       "fix this python bug: def f(x) return x", "draw a picture of a lighthouse"):
            self.assertEqual(team.plan(c, single, self.ALLOWED), [], single)
        p = team.plan(c, "draw a logo and read it aloud", self.ALLOWED)
        self.assertEqual([s["engine"] for s in p], ["image", "voice"])

    def test_chain_runs_in_order_shares_context_and_reviews(self):
        c = self.cfg()
        calls, ctxs = [], []
        orig = dict(self.engines.RUNNERS)

        def mk(name):
            def run(cfg, task, session, skill=None, req=None):
                calls.append((name, task))
                ctxs.append(getattr(self.llm.RUN, "context", ""))
                return {"text": f"{name} result about EURUSD", "via": "local", "model": "fake", "sources": [{"n": 1, "title": name, "url": ""}] if name == "research" else []}
            return run
        for n in ("research", "forex"):
            self.engines.RUNNERS[n] = mk(n)
        self.engines.RUNNERS["voice"] = lambda cfg, task, session, skill=None, req=None: (calls.append(("voice", task)) or {"text": "spoken", "audio_out": "x.wav", "via": "local", "model": "piper"})
        try:
            r = self.engines.ask("research EURUSD news, analyse the chart, and tell me the summary by voice", cfg=c, save=False)
        finally:
            self.engines.RUNNERS.update(orig)
        self.assertEqual(r["engine"], "team")
        self.assertEqual([x[0] for x in calls], ["research", "forex", "voice"])
        self.assertIn("research result", ctxs[1])                 # the forex step saw the research output
        self.assertEqual(r["audio_out"], "x.wav")
        self.assertEqual([x["engine"] for x in r["chain"]], ["research", "forex", "reviewer", "voice"])
        self.assertTrue(r["sources"])
        self.assertEqual([(h["from"], h["to"]) for h in r["handoffs"]][:2], [("research", "forex"), ("forex", "reviewer")])
        self.assertIn("EURUSD", calls[1][1])                       # pair is carried into the forex step

    def test_voice_suffix_on_single_agent(self):
        c = self.cfg()
        calls = []
        orig = dict(self.engines.RUNNERS)
        self.engines.RUNNERS["brain"] = lambda cfg, task, session, skill=None, req=None: (calls.append("brain") or {"text": "Paris", "via": "local", "model": "fake"})
        self.engines.RUNNERS["voice"] = lambda cfg, task, session, skill=None, req=None: (calls.append("voice") or {"text": "spoken", "audio_out": "y.wav", "via": "local", "model": "piper"})
        try:
            r = self.engines.ask("what is the capital of France, answer by voice", cfg=c, save=False)
        finally:
            self.engines.RUNNERS.update(orig)
        self.assertEqual(calls[0], "brain")
        self.assertEqual(r["audio_out"], "y.wav")

    def test_auto_off_disables_planner_and_failed_step_is_reported(self):
        c = self.cfg()
        c["team"]["auto"] = False
        r = self.engines.ask("research EURUSD news, analyse the chart, and tell me the summary by voice", cfg=c, save=False)
        self.assertNotEqual(r["engine"], "team")
        c = self.cfg()
        orig = dict(self.engines.RUNNERS)

        def boom(cfg, task, session, skill=None, req=None):
            raise RuntimeError("network down")
        self.engines.RUNNERS["research"] = boom
        self.engines.RUNNERS["forex"] = lambda cfg, task, session, skill=None, req=None: {"text": "forex ok", "via": "local", "model": "f"}
        try:
            r = self.engines.ask("research EURUSD news and then analyse the chart", cfg=c, save=False)
        finally:
            self.engines.RUNNERS.update(orig)
        self.assertFalse(r["chain"][0]["ok"])
        self.assertTrue(r["chain"][1]["ok"])

    def test_parallel_cap(self):
        c = self.cfg()
        c["team"]["max_parallel"] = 2
        self.assertEqual(self.engines._team_cap(c), 2)
        c["team"]["max_parallel"] = "auto"
        self.assertEqual(self.engines._team_cap(c), 1)           # local profile, one model in RAM


class TierTests(Base):
    def test_recommend_and_report(self):
        from aiohub import detect
        gtx = {"vendor": "nvidia", "vram_gib": 4, "name": "GTX 1050"}
        self.assertEqual(detect.recommend(16, gtx)[0], "8b")
        self.assertEqual(detect.recommend(32, None)[0], "32b")
        self.assertEqual(detect.recommend(64, None)[0], "70b")
        self.assertEqual(detect.recommend(8, None)[0], "8b")
        rep = {t["tier"]: t for t in detect.tier_report(16, gtx)}
        self.assertEqual(rep["8b"]["status"], "comfortable")
        self.assertEqual(rep["14b"]["status"], "tight")
        self.assertEqual(rep["32b"]["status"], "too big")
        self.assertEqual({t["tier"]: t["status"] for t in detect.tier_report(64, None)}["70b"], "comfortable")

    def test_apply_tier_and_settings_api(self):
        import urllib.request, urllib.error
        from aiohub import detect, server
        c = self.cfg()
        ch = detect.apply_tier(c, "32b")
        self.assertEqual(c["engines"]["brain"]["local_model"], "qwen3:32b-q4_K_M")
        self.assertEqual(c["engines"]["reasoning"]["local_model"], "deepseek-r1:32b")
        self.assertIn("coding", ch)
        detect.apply_tier(c, "8b", ["brain"])
        self.assertEqual(c["engines"]["brain"]["local_model"], "qwen3:8b-q4_K_M")
        self.assertEqual(c["engines"]["research"]["local_model"], "qwen3:32b-q4_K_M")          # per-engine switch leaves the rest
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        srv.token = server.hub_token()
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def call(path, body=None):
            req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, headers={"X-AIO-Token": srv.token, "Content-Type": "application/json"})
            try:
                return json.load(urllib.request.urlopen(req))
            except urllib.error.HTTPError as e:
                return {"_code": e.code, **json.loads(e.read())}
        fresh = self.cfg()
        fresh["local"]["base_url"] = f"http://127.0.0.1:{self.port}"
        self.config.save_config(fresh)
        s = call("/api/settings")
        self.assertEqual(len(s["tiers"]), 6)
        self.assertIn("recommended_tier", s)
        r = call("/api/settings", {"tier": "14b"})
        self.assertNotIn("_code", r)
        self.assertEqual(call("/api/settings")["models"]["brain"], "qwen3:14b-q4_K_M")
        call("/api/settings", {"models": {"research": "qwen3:8b-q4_K_M"}, "deep_model": "qwen3:32b-q4_K_M", "light_model": "qwen3:4b-instruct"})
        s = call("/api/settings")
        self.assertEqual((s["models"]["research"], s["models"]["brain"], s["deep_model"]), ("qwen3:8b-q4_K_M", "qwen3:14b-q4_K_M", "qwen3:32b-q4_K_M"))
        self.assertEqual(call("/api/settings", {"models": {"brain": "bad tag; rm -rf"}})["_code"], 400)
        self.assertEqual(call("/api/settings", {"tier": "99b"})["_code"], 400)
        self.assertEqual(call("/api/models/pull", {"tag": "x y"})["_code"], 400)
        srv.shutdown()

    def test_deep_model_used_in_deep_only(self):
        c = self.cfg()
        c["thinking"]["deep_model"] = "qwen3:8b"
        c["engines"]["brain"]["local_model"] = "qwen3:4b-instruct"
        del SEEN[:]
        self.llm.complete(c, "brain", [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}], mode="deep")
        self.llm.complete(c, "brain", [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}], mode="light")
        self.assertEqual([s[1] for s in SEEN[-2:]], ["qwen3:8b", "qwen3:4b-instruct"])

    def test_startup_check_lists_tiers(self):
        from aiohub import detect
        names = {x["name"]: x for x in detect.checks(self.cfg())}
        self.assertIn("Model tiers", names)
        self.assertIn("70B", names["Model tiers"]["detail"])


class ActivityWakeTests(Base):
    def test_run_log_pause_stop(self):
        from aiohub import activity
        rid = activity.new_run("s1", "demo task", "tools")
        activity.emit("tool", name="x", args={})
        self.assertTrue(activity.control("pause")["ok"])
        t0 = time.time()
        threading.Timer(0.5, lambda: activity.control("resume")).start()
        activity.checkpoint()
        self.assertGreater(time.time() - t0, 0.3)
        activity.control("stop")
        with self.assertRaises(activity.Stopped):
            activity.checkpoint()
        activity.end_run("stopped")
        kinds = [e["kind"] for e in activity.read_log(rid)]
        self.assertIn("run_start", kinds)
        self.assertIn("control", kinds)
        self.assertIn(rid, [l["id"] for l in activity.list_logs()])
        with self.assertRaises(ValueError):
            activity.read_log("../etc/passwd")

    def test_wake_matching(self):
        from aiohub import wake
        th = lambda n, s=85: wake.threshold(s, n)
        for heard, name in (("Nova", "Nova"), ("hey nover what's the weather", "Nova"), ("Jarvis, set a timer", "Jarvis"), ("okay luna", "Luna")):
            self.assertGreaterEqual(wake.match(heard, name, 85)[0], th(name), (heard, name))
        for heard, name in (("what time does the market open", "Nova"), ("please turn on the kitchen light", "Luna"), ("", "Nova")):
            self.assertLess(wake.match(heard, name, 70)[0], th(name, 70), (heard, name))


if __name__ == "__main__":
    unittest.main()
