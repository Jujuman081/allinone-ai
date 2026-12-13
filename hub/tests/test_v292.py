"""v2.9.2 tests: the Tools agent checks a web app it built (node --check + headless browser when available) and does ONE fix round."""
import json, os, sys, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_addons import Base  # noqa: E402
from aiohub import websmoke  # noqa: E402

INDEX = "<!DOCTYPE html><html><head><title>t</title></head><body><nav><a href='#/'>Home</a></nav><main id='app'>Hello shop</main><script src='app.js'></script></body></html>"
BAD_JS = "document.getElementById('app').textContent = missingFunction();"
GOOD_JS = "document.getElementById('app').textContent = 'Hello shop';"


def call(tool, **args):
    return json.dumps({"tool": tool, "args": args})


class SmokeTests(Base):
    def setUp(self):
        self.ws = os.path.join(self.tmp, "wssmoke")
        os.makedirs(os.path.join(self.ws, "site"), exist_ok=True)
        os.environ["AIO_TOOLS_ROOT"] = self.ws

    def tearDown(self):
        os.environ.pop("AIO_TOOLS_ROOT", None)

    def put(self, name, text):
        with open(os.path.join(self.ws, "site", name), "w") as f:
            f.write(text)

    def test_find_apps(self):
        self.put("index.html", INDEX)
        self.assertEqual(websmoke.find_apps(self.ws, ["site/app.js"]), ["site"])
        self.assertEqual(websmoke.find_apps(self.ws, ["other/readme.txt"]), [])

    def test_node_check_reports_broken_js(self):
        import shutil
        if not shutil.which("node"):
            self.skipTest("node missing")
        self.put("index.html", INDEX)
        self.put("app.js", "function a( {")
        probs, _ = websmoke.check(self.ws, ["site/index.html"])
        self.assertTrue(any("SYNTAX ERROR in app.js" in p for p in probs), probs)
        self.put("app.js", GOOD_JS)
        probs, _ = websmoke.check(self.ws, ["site/index.html"])
        self.assertEqual(probs, [])

    def test_browser_check_finds_runtime_error(self):
        from aiohub import browser
        if not browser.available()[0]:
            self.skipTest("no browser")
        self.put("index.html", INDEX)
        self.put("app.js", BAD_JS)
        probs, note = websmoke.check(self.ws, ["site/index.html"])
        self.assertTrue(any("missingFunction" in p for p in probs), (probs, note))


class FixRoundTests(Base):
    def setUp(self):
        self.ws = os.path.join(self.tmp, "wsfix")
        os.makedirs(self.ws, exist_ok=True)
        os.environ["AIO_TOOLS_ROOT"] = self.ws

    def tearDown(self):
        os.environ.pop("AIO_TOOLS_ROOT", None)

    def run_loop(self, replies, problems_seq):
        it = iter(replies)
        c = self.cfg()
        c["engines"]["tools"]["max_steps"] = 8
        seen = []
        def fake_check(ws, written):
            seen.append(sorted(written))
            return problems_seq.pop(0), []
        with mock.patch("aiohub.llm.complete", side_effect=lambda *a, **k: {"text": next(it), "model": "fake", "via": "local", "truncated": False}), \
             mock.patch("aiohub.websmoke.check", side_effect=fake_check), \
             mock.patch("aiohub.websmoke.find_apps", return_value=["site"]):
            r = self.engines.run_tools(c, "build a website", "s1")
        return r, seen

    def test_fix_round_runs_when_check_fails(self):
        replies = [call("write_file", path="site/index.html", content=INDEX), call("write_file", path="site/app.js", content=BAD_JS),
                   json.dumps({"final": "built"}),
                   call("write_file", path="site/app.js", content=GOOD_JS), json.dumps({"final": "fixed"})]
        r, seen = self.run_loop(replies, [["site/: [home] JavaScript error: missingFunction is not defined"], []])
        checks = [s for s in r["steps"] if s["tool"] == "web_check"]
        self.assertEqual(len(checks), 2)
        self.assertIn("missingFunction", checks[0]["result"])
        self.assertIn("OK", checks[1]["result"])
        self.assertEqual(r["web_check_after_fix"], "ok")
        with open(os.path.join(self.ws, "site", "app.js")) as f:
            self.assertEqual(f.read(), GOOD_JS)
        self.assertIn("site/index.html", seen[0])

    def test_no_fix_round_when_clean(self):
        replies = [call("write_file", path="site/index.html", content=INDEX), json.dumps({"final": "built"})]
        r, seen = self.run_loop(replies, [[]])
        self.assertEqual(r["web_check"], "ok")
        self.assertEqual(len([s for s in r["steps"] if s["tool"] == "web_check"]), 1)
        self.assertEqual(len(seen), 1)

    def test_no_check_when_nothing_written(self):
        replies = [json.dumps({"final": "hello"})]
        with mock.patch("aiohub.websmoke.check") as chk:
            it = iter(replies)
            with mock.patch("aiohub.llm.complete", side_effect=lambda *a, **k: {"text": next(it), "model": "fake", "via": "local", "truncated": False}):
                r = self.engines.run_tools(self.cfg(), "hi", "s1")
        chk.assert_not_called()
        self.assertEqual(r["text"], "hello")


if __name__ == "__main__":
    unittest.main()
