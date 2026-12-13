"""v2.9.1 tests: a long / cut-off / sloppy write_file from the model is recovered (and continued with append_file) instead of being
returned as plain text; append_file stays inside the sandbox."""
import json, os, sys, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_addons import Base  # noqa: E402


def wf(path, content):
    return json.dumps({"tool": "write_file", "args": {"path": path, "content": content}})


class RecoverTests(Base):
    def test_clean_json_still_parses(self):
        r = self.engines.recover_write(wf("a.js", 'let s = "x";\nfoo();\n'))
        self.assertEqual(r, ("write_file", "a.js", 'let s = "x";\nfoo();\n', True))

    def test_cut_off_reply(self):
        full = wf("shop/app.js", "function a() {\n  return 1;\n}\n" * 50)
        cut = full[:len(full) // 2]
        t, p, c, done = self.engines.recover_write(cut)
        self.assertEqual((t, p, done), ("write_file", "shop/app.js", False))
        self.assertTrue(c.startswith("function a() {\n  return 1;\n}\n") and c.count("\n") > 20)

    def test_raw_newlines_and_fences_and_prose(self):
        text = 'Sure! Here you go:\n```json\n{"tool": "write_file", "args": {"path": "i.html", "content": "<p class=\\"x\\">hi</p>\nline2"}}\n```'
        t, p, c, done = self.engines.recover_write(text)
        self.assertEqual((p, c, done), ("i.html", '<p class="x">hi</p>\nline2', True))

    def test_unicode_escapes_and_emoji(self):
        t, p, c, done = self.engines.recover_write('{"tool":"write_file","args":{"path":"p.js","content":"a\\u00e9 \\ud83c\\udf4e"}}')
        self.assertEqual(c, "a\u00e9 \U0001F34E")

    def test_quotes_inside_content_not_mistaken_for_end(self):
        t, p, c, done = self.engines.recover_write('{"tool":"write_file","args":{"path":"a.js","content":"const a = \\"b\\"; x(\\"c\\");"}}')
        self.assertEqual((c, done), ('const a = "b"; x("c");', True))

    def test_no_tool_returns_none(self):
        self.assertIsNone(self.engines.recover_write("just some prose"))
        self.assertIsNone(self.engines.recover_write('{"tool":"run_shell","args":{"command":"ls"}}'))


class ToolsLoopTests(Base):
    def setUp(self):
        self.ws = os.path.join(self.tmp, "wsrec")
        os.makedirs(self.ws, exist_ok=True)
        os.environ["AIO_TOOLS_ROOT"] = self.ws

    def tearDown(self):
        os.environ.pop("AIO_TOOLS_ROOT", None)

    def run_loop(self, replies):
        it = iter(replies)
        c = self.cfg()
        c["engines"]["tools"]["max_steps"] = 8
        with mock.patch("aiohub.llm.complete", side_effect=lambda *a, **k: {"text": next(it), "model": "fake", "via": "local", "truncated": False}):
            return self.engines.run_tools(c, "build the site", "s1")

    def test_cut_off_write_is_continued_with_append(self):
        part1 = wf("shop/app.js", "const A = 1;\nconst B = 2;\n")
        part1 = part1[:part1.index("const B")] + "const B"            # reply ends mid-content
        r = self.run_loop([part1, json.dumps({"tool": "append_file", "args": {"path": "shop/app.js", "content": " = 2;\nconst C = 3;\n"}}),
                           json.dumps({"final": "done"})])
        self.assertEqual(r["text"], "done")
        with open(os.path.join(self.ws, "shop", "app.js")) as f:
            self.assertEqual(f.read(), "const A = 1;\nconst B = 2;\nconst C = 3;\n")

    def test_sloppy_but_complete_write_is_executed(self):
        sloppy = '{"tool": "write_file", "args": {"path": "x/i.html", "content": "<h1>Hi</h1>\n<p>there</p>"}}'   # raw newline = invalid JSON
        r = self.run_loop([sloppy, json.dumps({"final": "ok"})])
        self.assertEqual(r["text"], "ok")
        with open(os.path.join(self.ws, "x", "i.html")) as f:
            self.assertEqual(f.read(), "<h1>Hi</h1>\n<p>there</p>")

    def test_syntax_error_is_reported_to_the_model(self):
        import shutil
        if not shutil.which("node"):
            self.skipTest("node not installed")
        out = self.engines.tool_call("write_file", {"path": "bad.js", "content": "const PRODUCTS = [...];\n"})
        self.assertIn("SYNTAX ERROR in bad.js", out)
        self.assertIn("rewrite it completely", out)
        self.assertNotIn("SYNTAX", self.engines.tool_call("write_file", {"path": "ok.js", "content": "const a = [1, 2];\n"}))
        self.assertIn("SYNTAX ERROR", self.engines.tool_call("write_file", {"path": "bad.json", "content": "{nope"}))
        self.assertIn("SYNTAX ERROR", self.engines.tool_call("write_file", {"path": "bad.py", "content": "def f(:\n"}))

    def test_double_escaped_file_is_decoded(self):
        bad = r'const a = 1;\nfunction f() {\n  return \"x\";\n}\n'      # one line with literal backslash-n
        self.engines.tool_call("write_file", {"path": "de.js", "content": bad})
        with open(os.path.join(self.ws, "de.js")) as f:
            self.assertEqual(f.read(), 'const a = 1;\nfunction f() {\n  return "x";\n}\n')
        good = 'console.log("a\\nb");\n'                                      # real newline present: left alone
        self.engines.tool_call("write_file", {"path": "ok.js", "content": good})
        with open(os.path.join(self.ws, "ok.js")) as f:
            self.assertEqual(f.read(), good)

    def test_append_cannot_leave_the_sandbox(self):
        out = self.engines.tool_call("append_file", {"path": "../../etc/evil.txt", "content": "x"})
        self.assertTrue(out.startswith("error"), out)
        self.assertFalse(os.path.exists("/etc/evil.txt"))


class LauncherTests(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        import threading
        from http.server import ThreadingHTTPServer
        from aiohub import server
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        cls.srv.token = server.hub_token()
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    def test_favicon_is_public(self):
        import urllib.request
        with urllib.request.urlopen(self.base + "/favicon.ico") as r:
            self.assertEqual(r.status, 200)
            self.assertIn("svg", r.headers["Content-Type"])

    def test_api_still_needs_token(self):
        import urllib.request, urllib.error
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(self.base + "/api/status")
        self.assertEqual(cm.exception.code, 401)

    def test_splash_never_blocks_clicks_and_has_a_timeout(self):
        html = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web", "index.html"), encoding="utf-8").read()
        self.assertIn("#splash{position:fixed;inset:0;z-index:50;pointer-events:none;", html)
        self.assertIn("setTimeout(r,5000)", html)


if __name__ == "__main__":
    unittest.main()
