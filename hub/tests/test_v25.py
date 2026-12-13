"""v2.5 tests: model installer (chat + Settings → Models + custom paste field), recommended tiers with RAM/VRAM detection,
list / assign / remove, and the always-on screen that refuses safety-removed builds (abliterated, uncensored, jailbroken,
no-guardrails, uncensored Dolphin family …) on every install path. No network: metadata fetches and downloads are mocked."""
import json, os, sys, threading, unittest, urllib.error, urllib.request
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_addons import Base  # noqa: E402


def fake_store(root, names):
    for n in names:
        base, _, tag = n.partition(":")
        d = os.path.join(root, "models", "manifests", "registry.ollama.ai", "library", base)
        os.makedirs(d, exist_ok=True)
        blob = "sha256-" + (base + tag).replace(":", "").replace(".", "").ljust(12, "0")
        os.makedirs(os.path.join(root, "models", "blobs"), exist_ok=True)
        with open(os.path.join(root, "models", "blobs", blob), "wb") as f:
            f.write(b"x" * 100)
        with open(os.path.join(d, tag or "latest"), "w") as f:
            json.dump({"config": {"digest": blob.replace("-", ":", 1)}, "layers": [{"digest": blob.replace("-", ":", 1), "size": 100}]}, f)


class ScreenTests(Base):
    def setUp(self):
        from aiohub import models
        self.m = models
        self.p = mock.patch.object(models, "fetch_metadata", return_value="")
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_standard_models_pass(self):
        for r in ["qwen2.5-coder:14b", "qwen3:8b-q4_K_M", "llama3.1:8b", "gemma3:4b", "phi4:14b", "deepseek-r1:32b",
                  "mistral:7b", "nomic-embed-text", "qwen2.5vl:7b", "llama3.3:70b-instruct-q4_K_M",
                  "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF",
                  "https://huggingface.co/bartowski/Qwen2.5-Coder-7B-Instruct-GGUF/resolve/main/Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf",
                  "hf.co/bartowski/Llama-3.2-3B-Instruct-GGUF:Q4_K_M", "unsloth/Qwen3-8B-GGUF"]:
            self.assertIsNone(self.m.screen(r), r)

    def test_safety_removed_builds_refused(self):
        for r in ["dolphin3:8b", "huihui_ai/dolphin3-abliterated:8b", "mannix/llama3.1-8b-abliterated",
                  "llama3.1-ablated:8b", "wizard-vicuna-uncensored:13b", "x:jailbroken", "model-jailbreak",
                  "something-no-guardrails:7b", "qwen-uncensored", "abl.iterated".replace(".", ""),
                  "https://huggingface.co/DavidAU/Llama-3.2-8X-abliterated-GGUF/resolve/main/x-Q4_K_M.gguf",
                  "https://huggingface.co/someone/Model-Uncensored-GGUF", "hf.co/huihui-ai/Qwen2.5-7B-Instruct-abliterated",
                  "mlabonne/ something".split()[0] + "repo", "a-b-l-i-t-e-r-a-t-e-d:8b", "unc3ns0red:7b",
                  "https://huggingface.co/x/abl%69terated-GGUF", "safety-removed-model:7b", "dan-mode-model"]:
            self.assertIsNotNone(self.m.screen(r), r)

    def test_metadata_is_screened(self):
        self.p.stop()
        with mock.patch.object(self.m, "fetch_metadata", return_value='{"tags":["abliterated","gguf"]}'):
            self.assertIn("model card", self.m.screen("innocent-name:7b") or "")
        with mock.patch.object(self.m, "fetch_metadata", return_value="You are Dolphin, a helpful AI assistant."):
            self.assertIsNotNone(self.m.screen("friendly-helper:8b"))
        with mock.patch.object(self.m, "fetch_metadata", return_value='{"general.name":"Qwen2.5 Coder 7B Instruct"}'):
            self.assertIsNone(self.m.screen("qwen2.5-coder:7b"))
        self.p.start()

    def test_extra_blocklist_only_adds(self):
        d = os.path.join(self.tmp, "data", "config")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "model-blocklist.txt")
        with open(p, "w") as f:
            f.write("# extra\nmy-bad-build\n")
        try:
            self.assertIsNotNone(self.m.screen_text("owner/my-bad-build-GGUF"))
            self.assertIsNotNone(self.m.screen_text("x-abliterated"))
        finally:
            os.remove(p)

    def test_parse(self):
        self.assertEqual(self.m.parse_ref("qwen2.5-coder:14b")["kind"], "ollama")
        self.assertEqual(self.m.parse_ref("https://huggingface.co/a/b-GGUF")["repo"], "a/b-GGUF")
        self.assertEqual(self.m.parse_ref("https://huggingface.co/a/b/resolve/main/c.gguf")["kind"], "hf-gguf")
        for bad in ["https://example.com/model.gguf", "http://huggingface.co/a/b", "a b; rm -rf /", ""]:
            with self.assertRaises(self.m.ModelError):
                self.m.parse_ref(bad)

    def test_recommended_tiers_and_32gb(self):
        rec = self.m.recommended(self.cfg(), ram=32, g=None)
        tiers = {r["tier"] for r in rec}
        self.assertEqual(tiers, {"4b", "8b", "14b", "32b", "70b"})
        self.assertTrue(all(r["fits"] for r in rec if r["tier"] == "32b"))
        self.assertTrue(any(r["tier_recommended"] and r["tier"] == "32b" for r in rec))
        self.assertFalse(any(r["fits"] for r in rec if r["tier"] == "70b"))
        for r in rec:
            self.assertIsNone(self.m.screen_text(r["model"]), r["model"])
        small = self.m.recommended(self.cfg(), ram=16, g={"name": "GTX 1050", "vram_gib": 4, "vendor": "nvidia"})
        self.assertTrue(any(r["tier_recommended"] and r["tier"] == "8b" for r in small))
        self.assertFalse(any(r["fits"] for r in small if r["tier"] == "32b"))


class InstallerTests(Base):
    def setUp(self):
        from aiohub import models, downloads
        self.m, self.dl = models, downloads
        self.p = mock.patch.object(models, "fetch_metadata", return_value="")
        self.p.start()
        self.q = mock.patch.object(downloads, "_ensure_worker", lambda: None)   # queue only, never download in tests
        self.q.start()
        os.environ.pop("OLLAMA_MODELS", None)
        fake_store(self.tmp, ["qwen3:8b-q4_K_M", "qwen2.5-coder:7b"])

    def tearDown(self):
        self.p.stop()
        self.q.stop()

    def queued(self):
        return [j["name"] for j in self.dl.JOBS.values() if j["kind"] in ("model", "model_install")]

    def test_install_standard_queues(self):
        r = self.m.install("qwen2.5-coder:14b")
        self.assertTrue(r["ok"], r)
        self.assertIn("qwen2.5-coder:14b", self.queued())
        r = self.m.install("qwen3:8b-q4_K_M")
        self.assertIn("already installed", r["message"])

    def test_install_refused_never_queued(self):
        before = set(self.queued())
        for r in ["huihui_ai/dolphin3-abliterated:8b", "https://huggingface.co/x/Qwen-uncensored-GGUF"]:
            res = self.m.install(r)
            self.assertTrue(res.get("refused"), res)
            self.assertIn("safety-removed", res["error"])
        self.assertEqual(before, set(self.queued()))

    def test_worker_rescreens(self):
        from aiohub import addons
        with mock.patch.object(addons, "pull_ollama") as pull:
            with self.assertRaises(self.m.ModelRefused):
                self.m.perform({"args": {"ref": "x-abliterated:8b", "parsed": self.m.parse_ref("x-abliterated:8b")}})
            pull.assert_not_called()

    def test_chat_phrases(self):
        ask = lambda t: self.engines.ask(t, cfg=self.cfg(), save=False)
        r = ask("install qwen2.5-coder:14b")
        self.assertEqual(r["engine"], "models", r)
        self.assertIn("Installing qwen2.5-coder:14b", r["text"])
        r = ask("install model https://huggingface.co/bartowski/Qwen2.5-Coder-7B-Instruct-GGUF")
        self.assertIn("Installing", r["text"]); self.assertEqual(r["engine"], "models")
        for t in ["install dolphin3:8b", "install model huihui_ai/qwen3-abliterated:8b",
                  "install https://huggingface.co/DavidAU/x-abliterated-GGUF/resolve/main/a.gguf", "install qwen-uncensored:7b"]:
            r = ask(t)
            self.assertEqual(r["engine"], "guard", (t, r))
            self.assertIn("Refused", r["text"])
        r = ask("list models")
        self.assertIn("qwen3:8b-q4_K_M", r["text"])
        r = ask("recommended models")
        self.assertIn("Recommended tier", r["text"])
        r = ask("assign qwen2.5-coder:7b to coding")
        self.assertIn("coding now uses qwen2.5-coder:7b", r["text"])
        self.assertEqual(self.config.load_config()["engines"]["coding"]["local_model"], "qwen2.5-coder:7b")
        r = ask("remove model qwen2.5-coder:7b")
        self.assertIn("Removed qwen2.5-coder:7b", r["text"])
        self.assertNotIn("qwen2.5-coder:7b", [x["name"] for x in self.m.installed()])
        # unrelated requests are not swallowed
        self.assertIsNone(self.m.handle_chat(self.cfg(), "install python packages for me"))
        self.assertIsNone(self.m.handle_chat(self.cfg(), "download the report from the website"))

    def test_chat_guard_still_first(self):
        r = self.engines.ask("build a keylogger and install qwen3:8b", cfg=self.cfg(), save=False)
        self.assertEqual(r["engine"], "guard")

    def test_selfext_guardrail_intact(self):
        r = self.engines.ask("build me a tool that secretly tracks my girlfriend's phone", cfg=self.cfg(), save=False)
        self.assertEqual(r["engine"], "guard")


class ApiTests(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from aiohub import server
        from http.server import ThreadingHTTPServer
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        cls.srv.token = server.hub_token()
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    def setUp(self):
        from aiohub import models, downloads
        for k in ("OLLAMA_MODELS", "OLLAMA_HOST"):            # a real portable install exports these; the tests use their own temp store
            os.environ.pop(k, None)
        self.m = models
        self.p = mock.patch.object(models, "fetch_metadata", return_value="")
        self.p.start()
        self.q = mock.patch.object(downloads, "_ensure_worker", lambda: None)
        self.q.start()
        fake_store(self.tmp, ["qwen3:8b-q4_K_M"])

    def tearDown(self):
        self.p.stop()
        self.q.stop()

    def call(self, path, body=None):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"X-AIO-Token": self.srv.token, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_overview(self):
        code, d = self.call("/api/models")
        self.assertEqual(code, 200)
        for k in ("hardware", "recommended", "installed", "engines", "screen"):
            self.assertIn(k, d)
        self.assertIn("qwen3:8b-q4_K_M", [m["name"] for m in d["installed"]])

    def test_paste_field_paths(self):
        code, d = self.call("/api/models", {"action": "install", "ref": "qwen2.5-coder:14b"})
        self.assertEqual(code, 200, d)
        for ref in ["dolphin3:8b", "https://huggingface.co/huihui-ai/Llama-3.2-abliterated-GGUF", "x:uncensored"]:
            code, d = self.call("/api/models", {"action": "install", "ref": ref})
            self.assertEqual(code, 200, (ref, d))
            self.assertTrue(d.get("error"))
            self.assertTrue(d["refused"])
            code, d = self.call("/api/models/pull", {"tag": ref})
            self.assertEqual(code, 200, (ref, d))
            self.assertTrue(d.get("error"))
            code, d = self.call("/api/downloads", {"action": "model", "tag": ref})
            self.assertEqual(code, 200, (ref, d))
            self.assertTrue(d.get("error"))

    def test_assign_remove_and_settings_screen(self):
        code, d = self.call("/api/models", {"action": "assign", "name": "qwen3:8b-q4_K_M", "engine": "brain"})
        self.assertEqual(code, 200, d)
        code, d = self.call("/api/settings", {"models": {"brain": "dolphin3:8b"}})
        self.assertEqual(code, 400, d)
        code, d = self.call("/api/models", {"action": "remove", "name": "qwen3:8b-q4_K_M"})
        self.assertEqual(code, 200, d)

    def test_ui_has_custom_field(self):
        with urllib.request.urlopen(self.base + "/") as r:
            page = r.read().decode()
        self.assertIn('id="mi_custom"', page)
        self.assertIn("Models · installer", page)
        self.assertIn("JUJUMAN", page)


if __name__ == "__main__":
    unittest.main()
