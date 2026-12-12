"""v2.7 tests: Editor agent. Planner phrases, every operation on tiny generated samples (ffmpeg lavfi video/audio, Pillow photos,
built-in DOCX/PDF writers, CSV/XLSX), guardrails, never-overwrite, routing, the /api/edit endpoints, and hand-offs with other agents
through the team planner (Drama Video -> Editor, Image -> Editor, Research/Documents -> Editor, Editor -> Voice). No network, no models."""
import base64, json, os, shutil, subprocess, sys, tempfile, unittest, urllib.request, zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_addons import Base  # noqa: E402

HAS_FF = bool(shutil.which("ffmpeg"))
try:
    import PIL  # noqa
    HAS_PIL = True
except ImportError:
    HAS_PIL = False


class EdBase(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from aiohub import editor
        cls.ed = editor
        cls.s = tempfile.mkdtemp(prefix="aio-ed-samples-")
        if HAS_FF:
            cls.vid = os.path.join(cls.s, "clip.mp4")
            cls.vid2 = os.path.join(cls.s, "clip2.mp4")
            cls.music = os.path.join(cls.s, "music.mp3")
            for out, col, d in ((cls.vid, "red", 4), (cls.vid2, "blue", 3)):
                subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={col}:s=160x120:d={d}:r=15", "-f", "lavfi",
                                "-i", f"sine=frequency=440:duration={d}", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", out], check=True)
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=220:duration=2", cls.music], check=True)
        if HAS_PIL:
            from PIL import Image, ImageDraw
            cls.img = os.path.join(cls.s, "photo.png")
            im = Image.new("RGB", (120, 80), (40, 120, 200))
            ImageDraw.Draw(im).ellipse((30, 10, 90, 70), fill=(250, 200, 30))
            im.save(cls.img)
            cls.img2 = os.path.join(cls.s, "photo2.jpg")
            Image.new("RGB", (60, 90), (200, 30, 30)).save(cls.img2)
        cls.docx = editor.write_docx("# Report\nThis is a Draft about Lagos.\n- point one", os.path.join(cls.s, "report.docx"))
        cls.pdf = editor.write_pdf("\n".join(f"line {i}" for i in range(130)), os.path.join(cls.s, "three.pdf"))
        cls.csv = os.path.join(cls.s, "sheet.csv")
        open(cls.csv, "w").write("name,score\nzed,3\nada,9\n")
        cls.md = os.path.join(cls.s, "notes.md")
        open(cls.md, "w").write("# Notes\nDraft text here.\n")

    def run_ed(self, text, files, **kw):
        return self.ed.run(self.cfg(), text, files=files, **kw)


class PlannerTests(EdBase):
    CASES = [
        ("trim the first 10 seconds and add music", "video", 1, ["trim", "add_music"]),
        ("cut out the part from 0:05 to 0:12", "video", 1, ["cut"]),
        ("split it every 30 seconds", "video", 1, ["split"]),
        ("merge these with a dissolve transition", "video", 2, ["transition"]),
        ("join these clips", "video", 2, ["concat"]),
        ("crop to 9:16 and resize to 720p", "video", 1, ["crop", "resize"]),
        ("speed it up 2x then add a title 'BETRAYAL'", "video", 1, ["speed", "text"]),
        ("slow motion 0.5x", "video", 1, ["speed"]),
        ("make it louder by 50%", "video", 1, ["volume"]),
        ("fade in and out", "video", 1, ["fade"]),
        ("add subtitles and burn them in", "video", 1, ["auto_subtitles"]),
        ("extract the audio", "video", 1, ["extract_audio"]),
        ("take a thumbnail at 2s", "video", 1, ["frames"]),
        ("compress for whatsapp", "video", 1, ["compress"]),
        ("convert to gif", "video", 1, ["convert"]),
        ("remove the background", "image", 1, ["remove_bg"]),
        ("change the background to blue", "image", 1, ["replace_bg"]),
        ("make it brighter by 20% and black and white", "image", 1, ["adjust", "filter"]),
        ("add watermark", "image", 1, ["watermark"]),
        ("make a collage", "image", 3, ["collage"]),
        ("touch up", "image", 1, ["touch_up"]),
        ("rotate left and convert to webp", "image", 1, ["rotate", "convert"]),
        ("replace 'Draft' with 'Final' then convert to pdf", "doc", 1, ["replace", "convert"]),
        ("add a paragraph 'Signed by JUJUMAN'", "doc", 1, ["append"]),
        ("merge these pdfs", "doc", 2, ["pdf_merge"]),
        ("extract pages 1-2", "doc", 1, ["pdf_split"]),
        ("rotate 90 degrees", "doc", 1, ["pdf_rotate"]),
        ("fill the form with Name=Ada, City=Lagos", "doc", 1, ["pdf_fill"]),
        ("set B2 to 100 and sort by score descending", "doc", 1, ["sheet_set", "sheet_sort"]),
        ("add a row: tunde, 7", "doc", 1, ["sheet_add_row"]),
        ("save it as a PDF", "none", 0, ["make_doc"]),
    ]

    def test_phrases(self):
        for text, kind, n, want in self.CASES:
            self.assertEqual([o["op"] for o in self.ed.plan(text, kind, n, {"music": "m.mp3"})], want, text)

    def test_params(self):
        p = self.ed.plan("trim the first 10 seconds", "video")[0]
        self.assertEqual(p["start"], 10.0)
        p = self.ed.plan("trim the last 1 minute", "video")[0]
        self.assertEqual(p["end"], "-60.0")
        self.assertEqual(self.ed.plan("make it louder by 50%", "video")[0]["factor"], 1.5)
        self.assertEqual(self.ed.parse_time("1:30"), 90)
        self.assertEqual(self.ed.parse_time("2 min"), 120)

    def test_llm_fallback_validates(self):
        c = self.cfg()
        with mock.patch("aiohub.llm.complete", return_value={"text": '[{"op":"trim","start":1,"evil":"x"},{"op":"rm_rf"}]'}):
            self.assertEqual(self.ed.llm_plan(c, "shorten the intro", "video"), [{"op": "trim", "start": 1}])


@unittest.skipUnless(HAS_FF, "ffmpeg missing")
class VideoOpTests(EdBase):
    def dur(self, p):
        return self.ed.probe(p)["duration"]

    def test_trim_music_title_fade_pipeline(self):
        r = self.run_ed("trim the first 1 second and add music, add a title 'BETRAYAL' and fade in and out", [self.vid, self.music])
        self.assertEqual([s["op"] for s in r["steps"]], ["trim", "add_music", "text", "fade"])
        out = r["outputs"][0]
        self.assertTrue(out.startswith(self.ed.out_dir()))
        self.assertAlmostEqual(self.dur(out), 3.0, delta=0.35)
        self.assertTrue(self.ed.probe(out)["audio"])
        self.assertTrue(os.path.exists(self.vid))                  # original untouched

    def test_each_video_op(self):
        d = tempfile.mkdtemp()
        o = lambda n: os.path.join(d, n)
        self.assertAlmostEqual(self.dur(self.ed.v_cut(self.vid, o("c.mp4"), 1, 2)), 3.0, delta=0.4)
        parts = self.ed.v_split(self.vid, o("s.mp4"), every=2)
        self.assertEqual(len(parts), 2)
        self.assertAlmostEqual(self.dur(self.ed.v_concat([self.vid, self.vid2], o("m.mp4"))), 7.0, delta=0.4)
        self.assertAlmostEqual(self.dur(self.ed.v_transition([self.vid, self.vid2], o("t.mp4"), "dissolve", 1)), 6.0, delta=0.4)
        i = self.ed.probe(self.ed.v_crop(self.vid, o("cr.mp4"), aspect="square"))
        self.assertEqual((i["w"], i["h"]), (120, 120))
        self.assertEqual(self.ed.probe(self.ed.v_resize(self.vid, o("r.mp4"), preset="240p"))["h"], 240)
        i = self.ed.probe(self.ed.v_rotate(self.vid, o("ro.mp4"), 90))
        self.assertEqual((i["w"], i["h"]), (120, 160))
        self.assertAlmostEqual(self.dur(self.ed.v_speed(self.vid, o("sp.mp4"), 2)), 2.0, delta=0.3)
        self.assertFalse(self.ed.probe(self.ed.v_volume(self.vid, o("mu.mp4"), mute=True))["audio"])
        self.ed.v_volume(self.vid, o("vo.mp4"), factor=0.5)
        srt = self.ed.write_srt([(0, 1.5, "Hello"), (1.5, 3, "Lagos")], o("s.srt"))
        self.assertIn("00:00:01,500", open(srt).read())
        self.ed.v_subtitles(self.vid, o("sub.mp4"), srt)
        self.ed.v_subtitles(self.vid, o("burn.mp4"), srt, burn=True)
        a = self.ed.v_auto_subtitles(self.vid, o("auto.mp4"), _segments=[(0, 2, "auto line")])
        self.assertTrue(a[1].endswith(".srt"))
        self.assertFalse(self.ed.probe(self.ed.v_extract_audio(self.vid, o("a.mp3")))["video"])
        self.assertTrue(os.path.getsize(self.ed.v_frames(self.vid, o("f.png"), at=1)) > 100)
        self.assertGreaterEqual(len(self.ed.v_frames(self.vid, o("fr.png"), every=1)), 3)
        self.assertTrue(os.path.getsize(self.ed.v_convert(self.vid, o("g.gif"))) > 100)
        self.ed.v_convert(self.vid, o("w.webm"))
        self.assertLess(os.path.getsize(self.ed.v_compress(self.vid, o("wa.mp4"), "whatsapp")), 16 * 2**20)

    def test_auto_subtitles_needs_voice_addon(self):
        c = self.cfg()
        c["engines"]["voice"]["enabled"] = False
        with self.assertRaises(self.ed.EditError):
            self.ed.run(c, "add subtitles", files=[self.vid])

    def test_music_missing_is_clear(self):
        with self.assertRaises(self.ed.EditError) as e:
            self.run_ed("add music", [self.vid])
        self.assertIn("music", str(e.exception))


@unittest.skipUnless(HAS_PIL, "Pillow missing")
class PhotoOpTests(EdBase):
    def test_each_photo_op(self):
        from PIL import Image
        d = tempfile.mkdtemp()
        o = lambda n: os.path.join(d, n)
        self.assertEqual(Image.open(self.ed.p_crop(self.img, o("c.png"), aspect="square")).size, (80, 80))
        self.assertEqual(Image.open(self.ed.p_resize(self.img, o("r.png"), w=60)).size, (60, 40))
        self.assertEqual(Image.open(self.ed.p_rotate(self.img, o("ro.png"), 90)).size, (80, 120))
        self.ed.p_rotate(self.img, o("fl.png"), flip="horizontal")
        b = Image.open(self.ed.p_adjust(self.img, o("a.png"), brightness=1.5)).convert("RGB").getpixel((2, 2))
        self.assertGreater(sum(b), sum((40, 120, 200)))
        for f in ("grayscale", "sepia", "vintage", "invert", "blur", "sharpen", "sketch", "posterize", "auto"):
            self.ed.p_filter(self.img, o(f + ".png"), f)
        self.assertEqual(Image.open(o("grayscale.png")).mode, "L")
        self.ed.p_text(self.img, o("t.png"), "JUJUMAN", "top")
        self.ed.p_watermark(self.img, o("w.jpg"))
        self.ed.p_watermark(self.img, o("wl.png"), logo=self.img2)
        self.assertTrue(Image.open(self.ed.p_collage([self.img, self.img2, self.img], o("col.jpg"))).size[0] > 512)
        self.ed.p_convert(self.img, o("x.webp"))
        self.ed.p_convert(self.img, o("x.pdf"))
        self.ed.p_touch_up(self.img, o("tu.png"))
        from PIL import Image as I
        cut = I.new("RGBA", (120, 80), (0, 0, 0, 0))
        self.assertEqual(I.open(self.ed.p_replace_bg(self.img, o("bg.png"), "green", _cut=cut)).convert("RGB").getpixel((1, 1)), (0, 128, 0))

    def test_batch_and_pipeline(self):
        r = self.run_ed("make it brighter and convert to jpg", [self.img, self.img2])
        self.assertEqual(len(r["outputs"]), 2)
        self.assertTrue(all(p.endswith(".jpg") for p in r["outputs"]))

    def test_ai_touch_up_reuses_image_guardrails(self):
        with self.assertRaises(ValueError):
            self.ed.p_touch_up(self.img, "/tmp/x.png", prompt="make her fully nude", cfg=self.cfg())
        for bad in ("face swap my neighbour onto this photo", "undress her", "deepfake of the president"):
            with self.assertRaises(ValueError, msg=bad):
                self.run_ed(bad, [self.img])

    def test_remove_bg_without_rembg_is_clear(self):
        if self.ed._has("rembg"):
            self.skipTest("rembg installed")
        with self.assertRaises(self.ed.EditError) as e:
            self.run_ed("remove the background", [self.img])
        self.assertIn("rembg", str(e.exception))


class DocOpTests(EdBase):
    def test_docx_replace_append_text(self):
        r = self.run_ed("replace 'Draft' with 'Final' and add a paragraph 'Signed by JUJUMAN'", [self.docx])
        t = self.ed.doc_text(r["outputs"][0])
        self.assertIn("Final about Lagos", t)
        self.assertIn("Signed by JUJUMAN", t)
        self.assertIn("Draft", self.ed.doc_text(self.docx))          # original untouched
        with self.assertRaises(self.ed.EditError):
            self.run_ed("replace 'Nope' with 'x'", [self.docx])

    def test_md_and_csv(self):
        r = self.run_ed("replace 'Draft' with 'Final'", [self.md])
        self.assertIn("Final text", open(r["outputs"][0]).read())
        r = self.run_ed("set B2 to 100 and add a row: tunde, 7 and sort by score descending", [self.csv])
        rows = list(__import__("csv").reader(open(r["outputs"][0])))
        self.assertEqual(rows[0], ["name", "score"])
        self.assertEqual(rows[1], ["zed", "100"])
        self.assertEqual([x[0] for x in rows[1:]], ["zed", "ada", "tunde"])

    def test_pdf_ops(self):
        from pypdf import PdfReader
        d = tempfile.mkdtemp()
        self.assertEqual(len(PdfReader(self.pdf).pages), 3)
        m = self.ed.pdf_merge([self.pdf, self.pdf], os.path.join(d, "m.pdf"))
        self.assertEqual(len(PdfReader(m).pages), 6)
        r = self.run_ed("extract pages 1-2", [self.pdf])
        self.assertEqual(len(PdfReader(r["outputs"][0]).pages), 2)
        r = self.run_ed("split the pdf into single pages", [self.pdf])
        self.assertEqual(len(r["outputs"]), 3)
        ro = self.ed.pdf_rotate(self.pdf, os.path.join(d, "r.pdf"), 90, "2")
        self.assertEqual([p.rotation for p in PdfReader(ro).pages], [0, 90, 0])
        with self.assertRaises(self.ed.EditError):
            self.ed.pdf_fill(self.pdf, os.path.join(d, "f.pdf"), {"Name": "Ada"})

    def test_convert_and_make_doc(self):
        d = tempfile.mkdtemp()
        with mock.patch.object(self.ed, "soffice", return_value=None), mock.patch.object(self.ed, "pandoc", return_value=None):
            p = self.ed.d_convert(self.md, os.path.join(d, "n.docx"))
            self.assertIn("Draft text", self.ed.doc_text(p))
            p = self.ed.d_convert(self.docx, os.path.join(d, "n.pdf"))
            self.assertIn("Lagos", self.ed.doc_text(p))
            p = self.ed.d_convert(self.csv, os.path.join(d, "n.md"))
            self.assertIn("| name | score |", open(p).read())
            r = self.ed.run(self.cfg(), "save it as a PDF", files=[], context="[research] Lagos weather is hot.\nRain later.")
            self.assertIn("Lagos weather", self.ed.doc_text(r["outputs"][0]))
        if self.ed._has("openpyxl"):
            x = self.ed.d_convert(self.csv, os.path.join(d, "n.xlsx"))
            r = self.run_ed("set B3 to 42", [x])
            self.assertIn("ada,42", self.ed.doc_text(r["outputs"][0]))

    @unittest.skipUnless(shutil.which("soffice") or shutil.which("libreoffice"), "LibreOffice missing")
    def test_libreoffice_convert(self):
        r = self.run_ed("convert to pdf", [self.docx])
        self.assertTrue(r["outputs"][0].endswith(".pdf"))
        self.assertIn("Lagos", self.ed.doc_text(r["outputs"][0]))


class SafetyAndFilesTests(EdBase):
    def test_never_overwrites_and_unique_names(self):
        a = self.ed.final_name(self.docx, ".docx")
        open(a, "w").write("x")
        b = self.ed.final_name(self.docx, ".docx")
        self.assertNotEqual(a, b)
        self.assertTrue(a.startswith(self.ed.out_dir()))

    def test_upload_and_resolve(self):
        u = self.ed.save_upload("../../evil name.md", b"# hi\nDraft")
        self.assertEqual(os.path.dirname(u["path"]), self.ed.inputs_dir())
        with self.assertRaises(self.ed.EditError):
            self.ed.save_upload("x.exe", b"MZ")
        self.assertEqual(self.ed.resolve("replace 'Draft' with 'Final' in " + u["name"]), [u["path"]])
        self.assertEqual(self.ed.resolve("edit the document", inputs=[u["name"]]), [u["path"]])

    def test_routing(self):
        c = self.cfg()
        c["engines"]["editor"]["enabled"] = True
        c["engines"]["video"]["enabled"] = True
        for t in ("trim the first 10 seconds of the video and add music", "remove the background from this photo", "convert report.docx to pdf",
                  "compress this clip for whatsapp", "merge these pdfs", "crop the picture to square"):
            self.assertEqual(self.router.route(c, t, use_llm="never")[0], "editor", t)
        self.assertEqual(self.router.route(c, "make a drama video about two friends", use_llm="never")[0], "video")
        self.assertEqual(self.router.route(c, "draw a picture of a lion", use_llm="never")[0], "image")


class HandoffTests(EdBase):
    """Agents work hand to hand: files produced by one step reach the Editor; the Editor's files reach the next step."""
    def cfg2(self):
        c = self.cfg()
        for e in ("editor", "video", "research", "team"):
            if e in c["engines"]:
                c["engines"][e]["enabled"] = True
        c.setdefault("team", {})["parallel"] = 1
        return c

    def test_plans(self):
        from aiohub import team
        allowed = ["brain", "research", "documents", "image", "video", "editor", "voice", "team", "reasoning", "tools"]
        P = lambda t: [s["engine"] for s in team.plan(self.cfg2(), t, allowed)]
        self.assertEqual(P("make a drama video about two friends in the rain, then trim the first 2 seconds and add a title 'RAIN'"), ["video", "editor"])
        self.assertEqual(P("draw a picture of a lion at sunset and then remove the background"), ["image", "editor"])
        self.assertEqual(P("research the latest Lagos tech news and then save it as a PDF"), ["research", "editor"])
        self.assertEqual(P("convert notes.md to a word document and read it aloud"), ["editor", "voice"])

    @unittest.skipUnless(HAS_FF, "ffmpeg missing")
    def test_video_to_editor_chain_passes_file(self):
        from aiohub import activity, engines
        vids = os.path.join(self.config.root(), "data", "outputs", "videos")
        os.makedirs(vids, exist_ok=True)
        shutil.copy(self.vid, os.path.join(vids, "drama-test.mp4"))
        fake_video = lambda cfg, task, session, skill=None, req=None: {"text": "Here is your drama video", "via": "local", "model": "stub", "videos_out": ["drama-test.mp4"]}
        seen = []
        real = self.engines.RUNNERS["editor"]

        def spy(cfg, task, session, skill=None, req=None):
            seen.append((req or {}).get("inputs"))
            return real(cfg, task, session, skill, req)
        ev0 = activity._SEQ[0]
        with mock.patch.dict(engines.RUNNERS, {"video": fake_video, "editor": spy}):
            r = engines.ask("make a drama video about two friends in the rain, then trim the first 1 second and add a title 'RAIN'", cfg=self.cfg2(), save=False)
        self.assertEqual(r["engine"], "team")
        self.assertEqual(seen[0], ["drama-test.mp4"])
        self.assertEqual([c["engine"] for c in r["chain"]][:2], ["video", "editor"])
        self.assertTrue(r.get("edits_out"), r.get("text"))
        self.assertEqual(r["videos_out"], ["drama-test.mp4"])
        hs = [e for e in list(activity._BUF) if e["seq"] > ev0 and e["kind"] == "handoff"]
        self.assertTrue(any(h["from"] == "video" and h["to"] == "editor" and h.get("files") == ["drama-test.mp4"] for h in hs), hs)
        self.assertTrue(any(h.get("from") == "video" and h.get("to") == "editor" for h in r["handoffs"]))

    @unittest.skipUnless(HAS_PIL, "Pillow missing")
    def test_image_to_editor_chain(self):
        from aiohub import engines
        imgs = os.path.join(self.config.root(), "data", "outputs", "images")
        os.makedirs(imgs, exist_ok=True)
        shutil.copy(self.img, os.path.join(imgs, "img-lion.png"))
        fake_image = lambda cfg, task, session, skill=None, req=None: {"text": "image made", "via": "local", "model": "sd", "images_out": ["img-lion.png"]}
        with mock.patch.dict(engines.RUNNERS, {"image": fake_image}):
            r = engines.ask("draw a picture of a lion at sunset and then make it black and white with a watermark", cfg=self.cfg2(), save=False)
        self.assertEqual([c["engine"] for c in r["chain"]][:2], ["image", "editor"])
        self.assertTrue(r["edits_out"][0].startswith("img-lion-edit-"))

    def test_research_to_editor_to_voice(self):
        from aiohub import engines
        fake_research = lambda cfg, task, session, skill=None, req=None: {"text": "Lagos tech: three startups raised funds this week.", "via": "local", "model": "m"}
        spoken = []
        fake_voice = lambda cfg, task, session, skill=None, req=None: (spoken.append((req or {}).get("say") or task), {"text": "spoken", "via": "local", "model": "piper", "audio_out": "a.wav"})[1]
        with mock.patch.dict(engines.RUNNERS, {"research": fake_research, "voice": fake_voice}), \
                mock.patch.object(self.ed, "soffice", return_value=None):
            r = engines.ask("research the latest Lagos tech news and then save it as a PDF and read it aloud", cfg=self.cfg2(), save=False)
        eng = [c["engine"] for c in r["chain"]]
        self.assertEqual(eng[:2], ["research", "editor"])
        self.assertEqual(eng[-1], "voice")
        out = self.ed.find_file(r["edits_out"][0])
        self.assertIn("three startups", self.ed.doc_text(out))
        self.assertIn("three startups", spoken[0])                   # Editor -> Voice reads the document it made

    def test_single_agent_handoff_passes_files(self):
        from aiohub import engines
        c = self.cfg2()
        c["team"]["auto"] = False
        imgs = os.path.join(self.config.root(), "data", "outputs", "images")
        os.makedirs(imgs, exist_ok=True)
        if HAS_PIL:
            shutil.copy(self.img, os.path.join(imgs, "img-h.png"))
        fake_image = lambda cfg, task, session, skill=None, req=None: {"text": "HANDOFF editor: make the picture black and white", "via": "local", "model": "sd", "images_out": ["img-h.png"]}
        seen = []
        with mock.patch.dict(engines.RUNNERS, {"image": fake_image, "editor": lambda cfg, task, session, skill=None, req=None: (seen.append(req.get("inputs")), {"text": "ok", "via": "local", "model": "x"})[1]}):
            r = engines.ask("draw a picture of a cat", engine="image", cfg=c, save=False)
        self.assertEqual(seen, [["img-h.png"]])
        self.assertEqual(r["handoffs"][0]["files"], ["img-h.png"])


class HttpEditTests(EdBase):
    def test_endpoints(self):
        from aiohub import server
        c = self.cfg()
        c["engines"]["editor"]["enabled"] = True
        self.config.save_config(c)
        import threading
        from http.server import ThreadingHTTPServer
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        srv.token = server.hub_token()
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        h = {"X-AIO-Token": srv.token, "Content-Type": "application/json"}

        def call(path, body=None):
            req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, headers=h)
            return json.load(urllib.request.urlopen(req))
        try:
            u = call("/api/edit/upload", {"name": "n.md", "data": "data:text/markdown;base64," + base64.b64encode(b"# T\nDraft here").decode()})
            self.assertEqual(u["kind"], "doc")
            self.assertEqual([o["op"] for o in call("/api/edit/plan", {"text": "replace 'Draft' with 'Final'", "files": [u["name"]]})["ops"]], ["replace"])
            r = call("/api/edit", {"text": "replace 'Draft' with 'Final'", "files": [u["name"]]})
            self.assertEqual(r["engine"], "editor")
            name = r["edits_out"][0]
            got = urllib.request.urlopen(urllib.request.Request(base + "/api/output/edits/" + name, headers=h)).read()
            self.assertIn(b"Final here", got)
            st = call("/api/edit")
            self.assertIn("ffmpeg", st["tools"])
            self.assertTrue(any(o["name"] == name for o in st["outputs"]))
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()
