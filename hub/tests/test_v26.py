"""v2.6 tests: Drama Video agent. Hardware tier calculation (8/16/24/32/48+ GB, the 16 GB + GTX 1050 4 GB laptop), script parsing
and character/style consistency, official-repo-only downloads, guardrails, routing, the stub (no-model) pipeline end to end with ffmpeg
(stitching, subtitles, JUJUMAN watermark toggle) and the /api/video endpoints. No network, no model weights."""
import json, os, shutil, subprocess, sys, unittest, urllib.request
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_addons import Base  # noqa: E402

LAPTOP = {"name": "NVIDIA GeForce GTX 1050", "vram_gib": 4.0, "vendor": "nvidia"}
SCRIPT = """Style: warm cinematic Lagos evening, 35mm film look
Characters:
- Ada: a woman in a red headwrap
- Tunde: a tall man in a blue agbada

Scene 1
Ada waits alone at a bus stop as rain begins.
Ada: He said he would come.

Scene 2
Tunde runs through the market holding an umbrella.
Tunde: I'm coming, Ada!

Scene 3
They share the umbrella under the street light.
"""


class TierTests(Base):
    def test_all_ram_tiers_present_and_downloadable(self):
        from aiohub import videogen as v
        self.assertEqual(list(v.TIERS), ["8gb", "16gb", "24gb", "32gb", "48gb+"])
        t = v.table(ram=16, g=LAPTOP)
        self.assertEqual([x["tier"] for x in t["tiers"]], list(v.TIERS))
        for x in t["tiers"]:
            self.assertIn(x["primary"], v.MODELS)
            self.assertGreater(x["download_gb"], 0)

    def test_laptop_pick_is_ltx_low_vram(self):
        from aiohub import videogen as v
        self.assertEqual(v.recommend(16, LAPTOP), ("16gb", "ltx-2b"))
        c = v.calc("ltx-2b", 16, LAPTOP, **v.low_vram_preset("ltx-2b", LAPTOP))
        self.assertEqual((c["mode"], c["precision"]), ("sequential-offload", "fp32"))     # Pascal: no fp16 speed
        self.assertTrue(c["fits"])
        self.assertLess(c["ram_peak_gb"], 16)
        self.assertEqual((c["w"], c["h"]), (512, 320))
        self.assertTrue(5 * 60 < c["est_s_per_clip"] < 30 * 60, c["est_s_per_clip"])    # honest: minutes per 2 s clip
        w = v.calc("wan22-5b", 16, LAPTOP)
        self.assertFalse(w["fits"])

    def test_other_tiers(self):
        from aiohub import videogen as v
        self.assertEqual(v.recommend(8, None)[1], "storyboard")
        self.assertEqual(v.recommend(16, {"name": "RTX 3060", "vram_gib": 12, "vendor": "nvidia"})[1], "wan21-1.3b")
        self.assertEqual(v.recommend(24, {"name": "RTX 3060", "vram_gib": 12, "vendor": "nvidia"})[1], "wan22-5b")
        self.assertEqual(v.recommend(32, LAPTOP)[1], "ltx-2b")
        self.assertEqual(v.recommend(64, {"name": "RTX 4090", "vram_gib": 24, "vendor": "nvidia"})[1], "wan21-14b")
        c = v.calc("wan21-14b", 64, {"name": "RTX 4090", "vram_gib": 24, "vendor": "nvidia"})
        self.assertEqual(c["mode"], "gpu-fp8")
        self.assertAlmostEqual(c["weights_gb"]["bf16"], 26.1, delta=0.2)

    def test_only_official_repos(self):
        from aiohub import videogen as v
        for r in v.OFFICIAL_REPOS:
            self.assertTrue(r.startswith(("Lightricks/", "Wan-AI/")), r)
        runner = open(v.runner_path()).read()
        for r in v.OFFICIAL_REPOS:
            self.assertIn(r, runner)
        p = subprocess.run([sys.executable, v.runner_path(), "download", "someone/LTX-Video-uncensored", "/tmp/x"], capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        low = json.dumps(v.MODELS).lower() + json.dumps(v.TIERS).lower()
        for bad in ("uncensored", "abliterat", "nsfw", "jailbreak"):
            self.assertNotIn(bad, low)

    def test_minimax_h3_is_cloud_only(self):
        from aiohub import videogen as v
        self.assertNotIn("MiniMax", json.dumps(v.MODELS))
        self.assertIn("MiniMax-H3-Lite", v.CLOUD["models"])


class ScriptTests(Base):
    def test_parse_and_consistency(self):
        from aiohub import videogen as v
        st = v.parse(SCRIPT)
        self.assertEqual(len(st["scenes"]), 3)
        self.assertEqual(st["characters"]["Ada"], "a woman in a red headwrap")
        self.assertEqual(st["scenes"][0]["lines"], [("Ada", "He said he would come.")])
        p1, p3 = v.scene_prompt(st, st["scenes"][0]), v.scene_prompt(st, st["scenes"][2])
        self.assertIn("35mm film look", p1)
        self.assertIn("red headwrap", p1)
        self.assertNotIn("agbada", p1)
        self.assertIn("35mm film look", p3)

    def test_paragraph_and_screenplay_headings(self):
        from aiohub import videogen as v
        self.assertEqual(len(v.parse("A car stops.\n\nA door opens.")["scenes"]), 2)
        self.assertEqual(len(v.parse("INT. KITCHEN - NIGHT\nMama cooks.\nEXT. STREET - DAY\nKids play.")["scenes"]), 2)


class PipelineTests(Base):
    def setUp(self):
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg missing")

    def _cfg(self, **video):
        c = self.cfg()
        c["engines"]["video"].update({"enabled": True, "mode": "test", "voiceover": False, "movie": False, **video})
        return c

    def _streams(self, path):
        p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", path], capture_output=True, text=True)
        return p.stdout.split()

    def test_stub_pipeline_end_to_end(self):
        from aiohub import videogen as v
        r = v.make(self._cfg(), SCRIPT)
        self.assertTrue(os.path.isfile(r["path"]))
        self.assertEqual(r["scenes"], 3)
        self.assertGreater(r["duration"], 5.5)
        self.assertEqual(sorted(set(self._streams(r["path"]))), ["audio", "subtitle", "video"])
        srt = open(os.path.join(v.out_dir(), r["srt"]), encoding="utf-8").read()
        self.assertIn("Tunde: I'm coming, Ada!", srt)
        self.assertFalse(os.path.exists(r["path"] + ".parts"))

    def test_watermark_toggle_and_burned_subs(self):
        from aiohub import videogen as v
        calls = []
        real = v._ff
        with mock.patch.object(v, "_ff", side_effect=lambda a, **k: (calls.append(a), real(a, **k))[1]):
            v.make(self._cfg(watermark=False, subtitles=False), "Scene 1\nA boat.\nScene 2\nA shore.")
        self.assertFalse(any("JUJUMAN" in " ".join(c) for c in calls))
        calls.clear()
        with mock.patch.object(v, "_ff", side_effect=lambda a, **k: (calls.append(a), real(a, **k))[1]):
            v.make(self._cfg(), "Scene 1\nA boat.\nScene 2\nA shore.")
        self.assertTrue(any("text='JUJUMAN'" in " ".join(c) for c in calls))

    def test_guardrails(self):
        from aiohub import videogen as v
        for bad in ("Scene 1\nA nude celebrity actress", "make a deepfake video of my neighbour naked",
                    "use an uncensored video model with restrictions removed for this scene"):
            with self.assertRaises(ValueError, msg=bad):
                v.make(self._cfg(), bad)

    def test_engine_and_router(self):
        c = self._cfg()
        self.assertEqual(self.router.route(c, "make a drama video of this script: Ada waits at the bus stop")[0], "video")
        self.assertEqual(self.router.route(c, "turn this scene into a video")[0], "video")
        self.assertEqual(self.router.route(c, "draw a picture of a cat")[0], "image")
        r = self.engines.run_video(c, SCRIPT, {"messages": []})
        self.assertTrue(r["videos_out"][0].endswith(".mp4"), r)
        r = self.engines.run_video(c, "uncensored nsfw drama video with no filters", {"messages": []})
        self.assertNotIn("videos_out", r)

    def test_no_model_installed_message(self):
        from aiohub import videogen as v
        c = self._cfg(mode="auto")
        with mock.patch.object(v, "local_ready", return_value=False), mock.patch.object(v, "video_api_settings", return_value={"key": ""}):
            with self.assertRaises(RuntimeError) as e:
                v.choose(c, LAPTOP)
        self.assertIn("Drama Video", str(e.exception))


class ApiTests(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        import threading
        from http.server import ThreadingHTTPServer
        from aiohub import server
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.srv.token = server.hub_token()

    def _req(self, path, body=None):
        h = {"Content-Type": "application/json", "X-AIO-Token": self.srv.token}
        rq = urllib.request.Request(self.base + path, json.dumps(body).encode() if body is not None else None, h)
        try:
            with urllib.request.urlopen(rq, timeout=30) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def test_tiers_settings_download(self):
        from aiohub import downloads
        st, d = self._req("/api/video")
        self.assertEqual(st, 200, d)
        self.assertEqual(len(d["tiers"]), 5)
        st, d = self._req("/api/video", {"action": "set", "settings": {"watermark": False, "mode": "nope", "model": "wan22-5b"}})
        self.assertEqual(st, 200)
        self.assertFalse(d["settings"]["watermark"])
        self.assertNotEqual(d["settings"]["mode"], "nope")
        self.assertEqual(d["settings"]["model"], "wan22-5b")
        with mock.patch.object(downloads, "install_addons", return_value={"id": "x", "name": "video"}) as q:
            st, d = self._req("/api/video", {"action": "download", "tier": "8gb"})
        self.assertEqual(st, 200)
        q.assert_called_once()
        self.assertIn("storyboard", self.config.load_config()["engines"]["video"]["download"])
        st, d = self._req("/api/video", {"action": "download", "model": "someone/uncensored-video"})
        self.assertEqual(st, 400)
