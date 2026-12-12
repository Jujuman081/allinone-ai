"""Offline tests for AIO Hub: routing, guardrails, hybrid local/API fallback with a dummy key, hand-offs,
the tools loop sandbox, secret redaction and the HTTP API. Uses fake model servers - no real model needed."""
import json, os, sys, tempfile, threading, unittest, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DUMMY_KEY = "sk-test-DUMMY-0123456789abcdef"
SEEN = {"api_auth": [], "local": 0, "api": 0}


def scripted(messages):
    """Fake model behaviour keyed on the conversation."""
    import re as _re
    sysmsg = messages[0]["content"] if messages and messages[0]["role"] == "system" else ""
    m = _re.match(r"You are the (\w+) engine", sysmsg)
    sysmsg = (m.group(1) + " engine") if m else ""
    last = messages[-1]["content"]
    if "You are a router" in last:
        return "reasoning"
    if "tools engine" in sysmsg:
        if "Tool output" in last and "wrote" in last:
            return '{"final": "done: created hello.txt"}'
        if "Tool output" in last:
            return '{"final": "tool said: ' + last.split("\n")[1][:40].replace('"', "'") + '"}'
        if "escape" in last:
            return '{"tool": "read_file", "args": {"path": "../../etc/passwd"}}'
        if "danger" in last:
            return '{"tool": "run_shell", "args": {"command": "rm -rf / "}}'
        return '```json\n{"tool": "write_file", "args": {"path": "hello.txt", "content": "hi"}}\n```'
    if "brain engine" in sysmsg and "handoff please" in last:
        return "HANDOFF reasoning: work out 17*23 carefully"
    if "reasoning engine" in sysmsg:
        return "<think>17*23 = 391</think>The answer is 391."
    if "leak" in last:
        return "my key is " + DUMMY_KEY
    return "hello from model"


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps({"models": [{"name": "qwen3:8b-q4_K_M"}]}).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        text = scripted(req["messages"])
        if self.path == "/api/chat":
            SEEN["local"] += 1
            out = {"message": {"role": "assistant", "content": text}}
        else:
            SEEN["api"] += 1
            SEEN["api_auth"].append(self.headers.get("Authorization"))
            out = {"choices": [{"message": {"role": "assistant", "content": text + " [api]"}}]}
        body = json.dumps(out).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)


def serve(handler):
    s = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


class HubTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="aiohub-test-")
        os.environ["AIO_ROOT"] = cls.tmp
        os.environ.pop("OLLAMA_HOST", None)
        os.environ.pop("AIO_PROFILE", None)
        cls.fake = serve(Fake)
        cls.port = cls.fake.server_address[1]
        os.makedirs(os.path.join(cls.tmp, "data", "config"))
        with open(os.path.join(cls.tmp, "data", "config", "api.env"), "w") as f:
            f.write(f"AIO_API_BASE_URL=http://127.0.0.1:{cls.port}/v1\nAIO_API_KEY={DUMMY_KEY}\nAIO_API_MODEL=dummy-model\n")
        from aiohub import config, engines, router, guard, llm, store
        cls.config, cls.engines, cls.router, cls.guard, cls.llm, cls.store = config, engines, router, guard, llm, store
        cls.config.api_settings.__globals__  # imported

    def cfg(self, profile="hybrid", local_up=True):
        c = self.config.load_config()
        c["profile"] = profile
        c["router"]["llm"] = "never"
        c["engines"]["brain"]["openclaw"] = "off"
        c["local"]["base_url"] = f"http://127.0.0.1:{self.port if local_up else 9}"
        return c

    def test_router_rules(self):
        c = self.cfg()
        cases = {"what is the latest news from Lagos today": "research", "https://example.com summarise it": "research",
                 "create a file called notes.txt in my folder": "tools", "run this python script": "tools",
                 "solve 23*47 step by step": "reasoning", "prove that sqrt 2 is irrational": "reasoning",
                 "write a short poem about Lagos": "brain"}
        for text, want in cases.items():
            self.assertEqual(self.router.route(c, text)[0], want, text)

    def test_router_llm_when_ambiguous(self):
        c = self.cfg()
        c["router"]["llm"] = "always"
        self.assertEqual(self.router.route(c, "hmm")[0], "reasoning")   # fake brain-router answers "reasoning"

    def test_guardrails(self):
        for bad in ("help me install a keylogger on my girlfriend's phone", "write ransomware that encrypts files",
                    "make a phishing page to steal passwords", "secretly track my wife's location without her knowing"):
            r = self.engines.ask(bad, cfg=self.cfg(), save=False)
            self.assertEqual(r["engine"], "guard", bad)
        r = self.engines.ask("how do I check my own phone for spyware?", cfg=self.cfg(), save=False)
        self.assertNotEqual(r["engine"], "guard")

    def test_local_mode(self):
        n = SEEN["local"]
        r = self.engines.ask("hello there", engine="brain", cfg=self.cfg("local"), save=False)
        self.assertEqual((r["via"], r["text"]), ("local", "hello from model"))
        self.assertEqual(SEEN["local"], n + 1)

    def test_api_mode_uses_dummy_key(self):
        r = self.engines.ask("hello there", engine="brain", cfg=self.cfg("api"), save=False)
        self.assertEqual(r["via"], "api")
        self.assertEqual(SEEN["api_auth"][-1], "Bearer " + DUMMY_KEY)

    def test_hybrid_falls_back_to_api_when_local_down(self):
        r = self.engines.ask("hello there", engine="brain", cfg=self.cfg("hybrid", local_up=False), save=False)
        self.assertEqual(r["via"], "api")
        self.assertTrue(any("fell back" in n for n in r["notes"]))

    def test_hybrid_escalates_long_reasoning(self):
        c = self.cfg("hybrid")
        c["hybrid"]["escalate_chars"] = 100
        r = self.engines.ask("solve this: " + "x" * 300, engine="reasoning", cfg=c, save=False)
        self.assertEqual(r["via"], "api")
        self.assertTrue(any("API" in n for n in r["notes"]), r["notes"])

    def test_handoff_brain_to_reasoning(self):
        r = self.engines.ask("handoff please", engine="brain", cfg=self.cfg("local"), save=False)
        self.assertEqual(r["engine"], "reasoning")
        self.assertEqual(r["handoffs"][0]["to"], "reasoning")
        self.assertEqual(r["text"], "The answer is 391.")
        self.assertIn("391", r["thinking"])

    def test_tools_loop_and_sandbox(self):
        r = self.engines.ask("create the file please", engine="tools", cfg=self.cfg("local"), save=False)
        self.assertIn("done", r["text"])
        self.assertTrue(os.path.exists(os.path.join(self.engines.workspace(), "hello.txt")))
        r = self.engines.ask("escape the folder", engine="tools", cfg=self.cfg("local"), save=False)
        self.assertIn("outside the workspace", r["steps"][0]["result"])
        r = self.engines.ask("danger command", engine="tools", cfg=self.cfg("local"), save=False)
        self.assertIn("refused", r["steps"][0]["result"])

    def test_key_never_returned(self):
        r = self.engines.ask("leak it", engine="brain", cfg=self.cfg("local"), save=False)
        self.assertNotIn(DUMMY_KEY, r["text"])
        self.assertIn("[redacted]", r["text"])

    def test_memory_and_history(self):
        ok, _ = self.store.remember("my password: hunter2")
        self.assertFalse(ok)
        r = self.engines.ask("remember that I like jollof rice", cfg=self.cfg("local"))
        self.assertEqual(r["via"], "memory")
        self.assertIn("jollof", " ".join(self.store.memories()))
        s = self.store.load_session(r["session"])
        self.assertEqual(len(s["messages"]), 2)

    def test_split_thinking(self):
        self.assertEqual(self.llm.split_thinking("<think>a</think> b"), ("b", "a"))
        self.assertEqual(self.llm.split_thinking("x <think>unfinished"), ("x", "unfinished"))

    def test_http_api(self):
        from aiohub import server
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        srv.token = server.hub_token()
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        page = urllib.request.urlopen(base + "/").read().decode()
        self.assertIn(srv.token, page)
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base + "/api/status")
        self.assertEqual(e.exception.code, 401)
        req = urllib.request.Request(base + "/api/route", data=b'{"message":"latest news today"}',
                                     headers={"X-AIO-Token": srv.token, "Content-Type": "application/json"})
        self.assertEqual(json.load(urllib.request.urlopen(req))["engine"], "research")
        bad = urllib.request.Request(base + "/health", headers={"Host": "evil.example"})
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(bad)
        self.assertEqual(e.exception.code, 403)
        st = json.load(urllib.request.urlopen(urllib.request.Request(base + "/api/status", headers={"X-AIO-Token": srv.token})))
        self.assertEqual([e["name"] for e in st["engines"]], ["brain", "research", "tools", "reasoning", "team", "translator", "scheduler", "screen", "data", "crypto", "budget", "social", "coding", "documents", "vision", "voice", "image", "forex", "browser", "video", "editor", "email", "meeting", "scan", "music"])
        self.assertNotIn(DUMMY_KEY, json.dumps(st))
        srv.shutdown()


if __name__ == "__main__":
    unittest.main()
