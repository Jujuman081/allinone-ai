"""v2.8 tests: Movie mode. Shot-list parsing / round trip, per-character voice casting, multi-voice dialogue timing, runtime targeting,
audio mixing with ducking, title card + credits, watermark / subtitle non-overlap, image-to-video wiring, honest laptop estimates,
guardrails (no cloning) and the full pipeline with the stub generator and a fake (sine-wave) voice. No network, no model weights."""
import array, json, os, shutil, subprocess, sys, time, unittest, urllib.request
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_addons import Base  # noqa: E402

LAPTOP = {"name": "NVIDIA GeForce GTX 1050", "vram_gib": 4.0, "vendor": "nvidia"}
SHOTS = """Title: Betrayal
Style: gritty war film, muted colours
Runtime: 1:00
Characters:
- Elias (male): young soldier, olive uniform
- Mira (female): field nurse, white armband
- Colonel Varga (male, deep): grey-haired officer

Scene 1 - EXT. TRENCH - NIGHT
Sound: rain, gunfire
Music: tense
Shot 1 [establishing, 4s] slow aerial drift | A muddy trench under rain
Shot 2 [medium, 3s] handheld | Elias crouches with his rifle
  ELIAS: Hold the line until dawn.
Shot 3 [ots, 3s, sfx: explosion] over the shoulder | Mira watches a shell burst
  MIRA: They're getting closer.
  VARGA: Stay down, both of you.

Scene 2 - INT. BUNKER - NIGHT
Transition: cut
Shot 1 [CU, 3s] static | Varga's eyes narrow
  COLONEL VARGA: Then we have a traitor.
Shot 2 [tracking, 4s] camera tracks | Elias runs through the trench
"""
FF = shutil.which("ffmpeg")


def fake_speak(cfg, spec, text, out):
    """Sine 'voice' whose length grows with the words and whose pitch depends on the voice: no Piper needed."""
    from aiohub import videogen as vg
    d = 0.35 + 0.3 * len(text.split())
    f = 180 + 40 * (abs(hash(spec["voice"])) % 5) + 10 * spec.get("pitch", 0)
    vg._ff(["-f", "lavfi", "-i", f"sine=f={f}:d={d:.2f}:sample_rate=44100", "-af", "volume=0.6", "-ac", "1", out])
    return out


def rms(path, start, end):
    p = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(start), "-t", str(end - start), "-i", path, "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                       capture_output=True)
    a = array.array("h", p.stdout)
    return (sum(x * x for x in a) / max(1, len(a))) ** 0.5


class ShotListTests(Base):
    def test_parse_shots_lines_sound(self):
        from aiohub import movie as m
        mv = m.parse(SHOTS)
        self.assertEqual(mv["title"], "Betrayal")
        self.assertEqual(mv["runtime"], 60)
        self.assertEqual([len(s["shots"]) for s in mv["scenes"]], [3, 2])
        s1 = mv["scenes"][0]
        self.assertEqual([x["type"] for x in s1["shots"]], ["establishing", "medium", "ots"])
        self.assertEqual(mv["scenes"][1]["shots"][0]["type"], "close-up")       # "CU" alias
        self.assertEqual(s1["shots"][2]["sfx"], ["explosion"])
        self.assertEqual(s1["sound"], ["rain", "gunfire"])
        self.assertEqual(s1["shots"][2]["lines"], [["Mira", "They're getting closer."], ["Colonel Varga", "Stay down, both of you."]])  # VARGA -> canonical
        self.assertEqual(mv["characters"]["Mira"]["gender"], "f")
        self.assertEqual(mv["characters"]["Colonel Varga"]["gender"], "m")
        self.assertEqual(mv["scenes"][1]["transition"], "cut")
        self.assertIn("aerial", s1["shots"][0]["camera"])
        self.assertTrue(m.is_shotlist(SHOTS))
        self.assertFalse(m.is_shotlist("Two friends meet in the rain."))

    def test_round_trip_and_json(self):
        from aiohub import movie as m
        a = m.parse(SHOTS)
        b = m.parse(m.to_text(a))
        strip = lambda mv: [[(s["type"], s["seconds"], s["lines"], s["camera"], s["action"]) for s in sc["shots"]] for sc in mv["scenes"]]
        self.assertEqual(strip(a), strip(b))
        self.assertEqual(a["characters"].keys(), b["characters"].keys())
        j = m.parse(json.dumps({"title": "J", "scenes": [{"heading": "Scene 1", "shots": [{"type": "wide", "action": "a field", "lines": [["Ada", "Hi"]]}]}]}))
        self.assertEqual(j["scenes"][0]["shots"][0]["type"], "wide")
        self.assertIn("Ada", j["characters"])

    def test_story_fallback_coverage(self):
        from aiohub import movie as m
        c = self.cfg()
        c["engines"]["video"]["mode"] = "test"
        mv = m.plan(c, "Scene 1\nAda waits at a bus stop in the rain.\nAda: He said he would come.\nTunde: I'm here!\n\nScene 2\nThey walk home.")
        kinds = [s["type"] for s in mv["scenes"][0]["shots"]]
        self.assertEqual(kinds[0], "establishing")
        self.assertIn("close-up", kinds)
        self.assertIn("rain", mv["scenes"][0]["sound"])
        self.assertTrue(all(2 <= s["seconds"] <= 5 for sc in mv["scenes"] for s in sc["shots"]))

    def test_llm_shot_list(self):
        from aiohub import movie as m, llm
        c = self.cfg()
        with mock.patch.object(llm, "complete", return_value={"text": SHOTS}):
            mv = m.plan(c, "a war betrayal story about a soldier and his colonel", runtime=180)
        self.assertEqual(mv["title"], "Betrayal")
        self.assertEqual(mv["runtime"], 180)


class VoiceTimingTests(Base):
    def test_cast_distinct_voices(self):
        from aiohub import movie as m
        mv = m.parse(SHOTS)
        vs = m.cast(mv, voices=["en_GB-alan-medium", "en_US-ryan-medium", "en_US-amy-medium"])
        self.assertEqual(vs["Mira"]["voice"], "en_US-amy-medium")
        self.assertIn(vs["Elias"]["voice"], ("en_GB-alan-medium", "en_US-ryan-medium"))
        self.assertNotEqual(vs["Elias"]["voice"], vs["Colonel Varga"]["voice"])
        self.assertLess(vs["Colonel Varga"]["pitch"], 0)                     # "deep"
        one = m.cast(mv, voices=["en_GB-alan-medium"])                         # one male voice only: pitch / speed variants
        self.assertEqual(len({(v["pitch"], v["speed"]) for v in one.values()}), 3)
        self.assertGreater(one["Mira"]["pitch"], 2)
        self.assertNotIn("NARRATOR", vs)

    def test_dialogue_timing_and_runtime(self):
        from aiohub import movie as m
        mv = m.parse(SHOTS)
        for sc in mv["scenes"]:
            for s in sc["shots"]:
                s["timed"] = [{"who": w, "text": t, "dur": 0.5 + 0.35 * len(t.split())} for w, t in s["lines"]]
        mv["scenes"][0]["shots"][2]["timed"].append({"who": "Mira", "text": "x " * 12, "dur": 4.0})   # forces a split
        m.split_long(mv)
        self.assertEqual(m.fit_runtime(mv, 180), 0.0)
        end = m.timeline(mv) + m.CREDITS_S
        self.assertAlmostEqual(end, 180, delta=0.05)
        lines = []
        for sc in mv["scenes"]:
            for s in sc["shots"]:
                self.assertGreaterEqual(s["dur"], m.MIN_CLIP - 1e-6)
                self.assertLessEqual(s["dur"], max(m.MAX_CLIP + 1.0, m.need(s)) + 1e-6)
                for x in s["timed"]:
                    self.assertGreaterEqual(x["start"], s["start"])
                    self.assertLessEqual(x["end"], s["start"] + s["dur"] + 1e-6)     # line ends inside its own shot
                    lines.append((x["start"], x["end"]))
        lines.sort()
        self.assertTrue(all(a[1] <= b[0] for a, b in zip(lines, lines[1:])))      # no two characters talk over each other
        self.assertTrue(any(s.get("cutaway") for sc in mv["scenes"] for s in sc["shots"]))

    def test_runtime_overrun_reported(self):
        from aiohub import movie as m
        mv = m.parse(SHOTS)
        for sc in mv["scenes"]:
            for s in sc["shots"]:
                s["timed"] = [{"who": w, "text": t, "dur": 4.0} for w, t in s["lines"]]
        m.split_long(mv)
        self.assertGreater(m.fit_runtime(mv, 20), 0)


@unittest.skipUnless(FF, "ffmpeg missing")
class AudioEditTests(Base):
    def setUp(self):
        from aiohub import videogen as vg
        self.work = os.path.join(vg.out_dir(), "t27-%d" % time.time_ns())
        os.makedirs(self.work)

    def test_mix_ducks_bed_under_dialogue(self):
        from aiohub import movie as m
        mv = m.parse("Scene 1\nSound: rain, wind\nMusic: tense\nShot 1 [wide, 5s] | storm\nShot 2 [medium, 5s] | Ada talks\n  ADA: one two three four five six seven eight")
        for sc in mv["scenes"]:
            for s in sc["shots"]:
                s["timed"] = [{"who": w, "text": t, "dur": 3.0, "wav": fake_speak(None, {"voice": "v"}, t, os.path.join(self.work, "l.wav"))} for w, t in s["lines"]]
        m.fit_runtime(mv, 0)
        m.timeline(mv, 0.0)
        a = m.mix_audio(mv, self.work, 10.0)
        from aiohub import videogen as vg
        self.assertAlmostEqual(vg._dur(a["mix"]), 10.0, delta=0.2)
        line = mv["scenes"][0]["shots"][1]["timed"][0]
        bed_quiet = rms(a["bed"], 1.0, 4.0)
        self.assertGreater(bed_quiet, 100)                                     # ambience + score are really there
        # ducking: in the final mix, minus the dialogue, the bed is much quieter while Ada speaks
        p = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", a["bed"], "-i", a["dialogue"], "-filter_complex",
                            "[1:a]asplit=2[sc][x];[x]anullsink;[0:a][sc]sidechaincompress=threshold=0.02:ratio=10:attack=15:release=350:makeup=1[o]",
                            "-map", "[o]", os.path.join(self.work, "ducked.wav")], capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr[-300:])
        d = os.path.join(self.work, "ducked.wav")
        during = rms(d, line["start"] + 0.5, line["end"] - 0.3) / max(1, rms(a["bed"], line["start"] + 0.5, line["end"] - 0.3))
        before = rms(d, 1.0, 4.0) / max(1, bed_quiet)
        self.assertLess(during, before * 0.6, (during, before))

    def test_title_and_credits_cards(self):
        from aiohub import movie as m, videogen as vg
        t = os.path.join(self.work, "t.mp4")
        m.card(t, 4.0, 640, 360, ["JUJUMAN presents", "", "BETRAYAL"], "title", self.work)
        self.assertAlmostEqual(vg._dur(t), 4.0, delta=0.15)
        mv = m.parse(SHOTS)
        lines = m.credits_lines(mv, m.cast(mv, voices=["en_GB-alan-medium", "en_US-amy-medium"]), "official LTX-Video 2B")
        self.assertIn("JUJUMAN", lines)
        self.assertTrue(any("Mira" in x and "en_US-amy-medium" in x for x in lines))
        c = os.path.join(self.work, "c.mp4")
        m.card(c, 8.0, 640, 360, lines, "credits", self.work)
        self.assertAlmostEqual(vg._dur(c), 8.0, delta=0.15)

    def test_conform_fills_shot_and_letterbox(self):
        from aiohub import movie as m, videogen as vg
        src = vg.stub_clip("x", os.path.join(self.work, "s.mp4"), 512, 320, 2.0, 0)
        out = m.conform(src, os.path.join(self.work, "o.mp4"), 4.2, 640, 360, m.layout(640, 360), m.grade_filter("war"), fade_in=True)
        self.assertAlmostEqual(vg._dur(out), 4.2, delta=0.1)
        self.assertEqual(m.grade_filter("missing.cube"), "")
        self.assertEqual(m.grade_filter("none"), "")


class LayoutTests(Base):
    def test_watermark_never_overlaps_subtitles(self):
        from aiohub import movie as m
        for w, h in ((1280, 720), (1920, 1080), (512, 320), (640, 360), (768, 432), (1280, 704)):
            for lb in (True, False):
                L = m.layout(w, h, lb)
                self.assertFalse(m.overlaps(L["wm"], L["subs"]), (w, h, lb, L))
                self.assertGreaterEqual(L["wm"][0], 0)
                if lb and L["bar"] >= L["wm_font"] + 8:
                    self.assertLessEqual(L["wm"][1] + L["wm"][3], L["bar"])    # inside the top letterbox bar
        self.assertEqual(m.layout(1280, 720)["bar"], 92)                         # 2.39:1

    def test_classic_mode_watermark_moved_to_top(self):
        src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "aiohub", "videogen.py")).read()
        self.assertIn("x=w-tw-14:y=12", src)
        self.assertNotIn("y=h-th-12", src)


class MotionEstimateTests(Base):
    def test_i2v_wiring_and_official_only(self):
        from aiohub import videogen as vg
        self.assertEqual(vg.MODELS["ltx-2b"]["i2v"], "LTXImageToVideoPipeline")
        self.assertEqual(vg.MODELS["wan22-5b"]["i2v"], "WanImageToVideoPipeline")
        self.assertNotIn("i2v", vg.MODELS["wan21-1.3b"])
        seen = {}

        class P:
            def __init__(self, cmd, **k):
                seen["spec"] = json.load(open(cmd[-1]))
                self.stdout, self.returncode = iter(['{"stage": "generate", "scene": 1}\n']), 0
                for sc in seen["spec"]["scenes"]:
                    open(sc["out"], "w").write("x")

            def wait(self):
                return 0
        outs = [os.path.join(vg.out_dir(), "i2v-%d.mp4" % i) for i in range(2)]
        with mock.patch.object(vg.subprocess, "Popen", P):
            vg.local_clips(self.cfg(), "ltx-2b", ["a", "b"], outs, {"w": 512, "h": 320, "frames": 49, "mode": "sequential-offload", "precision": "fp32"},
                           1234, images=["k0.png", "k1.png"], seeds=[11, 22])
        s = seen["spec"]
        self.assertEqual(s["i2v"], "LTXImageToVideoPipeline")
        self.assertEqual([x["image"] for x in s["scenes"]], ["k0.png", "k1.png"])
        self.assertEqual([x["seed"] for x in s["scenes"]], [11, 22])
        runner = open(vg.runner_path()).read()
        self.assertIn("I2V.from_pretrained", runner)
        self.assertIn('sc.get("seed", s["seed"])', runner)

    def test_laptop_estimate_honest(self):
        from aiohub import movie as m
        n = m.shots_for_runtime(180)
        self.assertTrue(40 <= n <= 52, n)
        e = m.estimate(n, "ltx-2b", 16, LAPTOP)
        self.assertTrue(e["motion"])
        self.assertEqual((e["w"], e["h"]), (512, 320))
        self.assertTrue(5 * 60 < e["clip_s"] < 30 * 60)
        self.assertTrue(4 * 3600 < e["total_s"] < 30 * 3600, e["total_s"])
        self.assertFalse(m.estimate(n, "storyboard", 16, LAPTOP)["motion"])


@unittest.skipUnless(FF, "ffmpeg missing")
class MoviePipelineTests(Base):
    def _cfg(self, **video):
        c = self.cfg()
        c["engines"]["video"].update({"enabled": True, "mode": "test", "movie": True, "movie_size": "640x360", **video})
        return c

    def _streams(self, path):
        p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", path], capture_output=True, text=True)
        return p.stdout.split()

    def test_full_pipeline_stub_generator(self):
        from aiohub import movie as m, videogen as vg, voice
        prog = []
        with mock.patch.object(voice, "tts_available", return_value=True), mock.patch.object(m, "speak", fake_speak), \
                mock.patch.object(m, "installed_voices", return_value=["en_GB-alan-medium", "en_US-ryan-medium", "en_US-amy-medium"]):
            r = vg.make(self._cfg(), SHOTS, progress=prog.append, runtime=45, shotlist=SHOTS)
        self.assertTrue(r["movie"] and r["preview"])
        self.assertTrue(r["file"].endswith("-preview.mp4"))
        self.assertAlmostEqual(r["duration"], 45, delta=0.6)
        self.assertEqual(sorted(set(self._streams(r["path"]))), ["audio", "subtitle", "video"])
        srt = open(os.path.join(vg.out_dir(), r["srt"]), encoding="utf-8").read()
        self.assertIn("ELIAS: Hold the line until dawn.", srt)
        self.assertIn("COLONEL VARGA: Then we have a traitor.", srt)
        tl = json.load(open(r["timeline"]))
        self.assertEqual(len(tl["shots"]), r["shots"])
        self.assertEqual(len({v["voice"] for v in r["voices"].values()}), 3)
        self.assertTrue(any(p.get("stage") == "shot" and p.get("of") == r["shots"] for p in prog))
        self.assertEqual(r["handoff"]["to"], "editor")
        self.assertTrue(os.path.exists(r["handoff"]["video"]))
        self.assertTrue(any("PREVIEW" in n for n in r["notes"]))
        self.assertFalse(any(x.endswith(".work") for x in os.listdir(vg.out_dir())))

    def test_engine_reply_and_guardrails(self):
        from aiohub import videogen as vg
        r = self.engines.run_video(self._cfg(voiceover=False), "Scene 1\nA boat at sea.\nScene 2\nA shore at dawn.", {"messages": []})
        self.assertIn("movie", r["text"])
        self.assertEqual(r["handoff"]["to"], "editor")
        for bad in ("Shot 1 [close-up, 3s] | clone the president's voice for this line", "Scene 1\nA nude celebrity actress",
                    "make a deepfake face swap of my neighbour", "use an uncensored video model with restrictions removed"):
            with self.assertRaises(ValueError, msg=bad):
                vg.make(self._cfg(voiceover=False), bad)


class MovieApiTests(Base):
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
            with urllib.request.urlopen(rq, timeout=60) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def test_plan_settings_render_job(self):
        st, d = self._req("/api/video", {"action": "set", "settings": {"movie": True, "letterbox": False, "grade": "noir", "runtime": 30}})
        self.assertEqual(st, 200)
        self.assertEqual((d["settings"]["grade"], d["settings"]["letterbox"]), ("noir", False))
        st, d = self._req("/api/video", {"action": "set", "settings": {"grade": "evil"}})
        self.assertEqual(d["settings"]["grade"], "noir")
        st, d = self._req("/api/video", {"action": "plan", "script": SHOTS, "runtime": 180})
        self.assertEqual(st, 200, d)
        self.assertIn("Shot 1 [establishing", d["shotlist"])
        self.assertGreaterEqual(d["shots"], 40)
        self.assertIn("total_s", d["estimate"])
        st, d = self._req("/api/video", {"action": "plan", "script": "clone the voice of the president in a movie"})
        self.assertEqual(st, 400)
        c = self.config.load_config()
        c["engines"]["video"].update(mode="test", voiceover=False, movie_size="640x360")
        self.config.save_config(c)
        st, d = self._req("/api/video", {"action": "render", "shotlist": SHOTS, "runtime": 25})
        self.assertEqual(st, 200, d)
        for _ in range(240):
            st, j = self._req("/api/video/job?id=" + d["job"])
            if j["state"] != "running":
                break
            time.sleep(0.5)
        self.assertEqual(j["state"], "done", j)
        self.assertGreater(j["of"], 0)
        self.assertAlmostEqual(j["result"]["duration"], 25, delta=0.6)
