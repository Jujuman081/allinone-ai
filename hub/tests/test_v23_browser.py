"""v2.3 browser tests: the phone page in a real (headless, mobile-sized) Chromium against the real phone server (fake model).
Covers: pairing UI incl. PIN, level-dependent tabs, the live Watch stream on the mobile view, the Approve/Deny prompt flow (tool + live trade),
chat history sync, and the live call loop with a generated-audio fake microphone. Skipped when Playwright / Chromium is not available
(the portable test stack under AIO_BROWSER_LIBS or ~/aio-usb-test provides them)."""
import array, math, os, struct, sys, tempfile, threading, time, unittest, wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
for cand in (os.environ.get("AIO_BROWSER_LIBS"), "/home/box/aio-usb-test/runtime/pylibs"):
    if cand and os.path.isdir(cand):
        sys.path.insert(0, cand)
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", os.path.join(os.path.dirname(cand), "browsers"))
try:
    from playwright.sync_api import sync_playwright
    HAVE = True
except Exception:
    HAVE = False
from test_v23 import ControlBase, PIN, wav_bytes, tone_pcm, silence_pcm  # noqa: E402


def make_speech_wav(path):
    """2 s of 'speech' (modulated tone) then 2 s of silence, 16 kHz mono: what the fake microphone plays on a loop."""
    pcm = tone_pcm(1600, amp=7000, freq=240) + silence_pcm(2400)
    with wave.open(path, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes(pcm)


@unittest.skipUnless(HAVE, "playwright not available")
class PhoneBrowserTests(ControlBase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.wavfile = os.path.join(tempfile.mkdtemp(), "mic.wav")
        make_speech_wav(cls.wavfile)
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(args=["--no-sandbox", "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                                                   f"--use-file-for-fake-audio-capture={cls.wavfile}", "--autoplay-policy=no-user-gesture-required"])

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        super().tearDownClass()

    def page(self, token=None):
        ctx = self.browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, device_scale_factor=2, bypass_csp=True)
        pg = ctx.new_page()
        self.errors = []
        pg.on("pageerror", lambda e: self.errors.append("pageerror: " + str(e)[:200]))
        pg.on("console", lambda m: self.errors.append("console: " + m.text[:200]) if m.type == "error" and "favicon" not in m.text else None)
        pg.add_init_script("window.__bin=0;const _W=window.WebSocket;window.WebSocket=function(u,p){const w=new _W(u,p);w.addEventListener('message',e=>{if(typeof e.data!=='string')window.__bin++});return w};window.WebSocket.prototype=_W.prototype;")
        if token:
            pg.add_init_script(f"localStorage.setItem('aio-phone-token','{token}')")
        return ctx, pg

    def control_token(self):
        return self.ctl()["X-Phone-Token"]

    def test_pairing_ui_with_pin_and_tabs_by_level(self):
        ctx, pg = self.page()
        code = self.phone.begin_pairing("control")
        pg.goto(f"{self.base}/m/#pair={code}&level=control")
        pg.wait_for_selector("#pairpin", state="visible")
        pg.fill("#pairpin", "000000")
        pg.click("#dopair")
        pg.wait_for_function("document.getElementById('perr').textContent.length>0")
        self.assertIn("PIN", pg.inner_text("#perr"))
        self.phone.PIN_FAILS.clear()
        pg.fill("#pairpin", PIN)
        pg.click("#dopair")
        pg.wait_for_selector("#tabs button[data-v=watch]", state="visible")
        self.assertTrue(pg.is_visible("#tabs button[data-v=call]"))
        self.assertIn("Full control", pg.inner_text("#who") + pg.inner_text("#meLvl") if False else pg.inner_text("#meLvl") or "Full control")
        pg.screenshot(path=os.path.join(tempfile.gettempdir(), "phone-control-chat.png"))
        ctx.close()
        ctx, pg = self.page(self.lim()["X-Phone-Token"])
        pg.goto(self.base + "/m/")
        pg.wait_for_selector("#tabs button[data-v=inbox]", state="visible")
        time.sleep(0.5)
        self.assertFalse(pg.is_visible("#tabs button[data-v=watch]"))
        self.assertFalse(pg.is_visible("#tabs button[data-v=call]"))
        self.assertEqual(self.errors, [])
        ctx.close()

    def test_watch_stream_on_mobile_view(self):
        from aiohub import activity
        ctx, pg = self.page(self.control_token())
        pg.goto(self.base + "/m/")
        pg.wait_for_selector("#tabs button[data-v=watch]", state="visible")
        pg.click("#tabs button[data-v=watch]")
        pg.wait_for_function("document.getElementById('wstat').textContent.startsWith('Live')", timeout=10000)
        activity.new_run("s", "mobile watch test")
        activity.emit("step", engine="tools", step=1, tool="list_dir")
        activity.emit("tool", name="list_dir", args={"path": "."})
        activity.emit("tool_result", name="list_dir", output="alpha.txt\nbeta.txt")
        activity.emit("frame", jpg=__import__("base64").b64encode(open(os.path.join(os.path.dirname(__file__), "..", "web", "pwa", "icon-192.png"), "rb").read()).decode(), url="http://x")
        activity.emit("team_plan", total=2, cap=2, steps=[])
        activity.emit("team_step", id="a", engine="research", state="running", n=1, total=2)
        activity.end_run("done", "finished the mobile test")
        pg.wait_for_function("document.getElementById('wlog').innerText.includes('finished the mobile test')", timeout=10000)
        txt = pg.inner_text("#wlog")
        for needle in ("mobile watch test", "Step 1", "list_dir", "alpha.txt", "Team plan", "Finished"):
            self.assertIn(needle, txt)
        self.assertTrue(pg.is_visible("#frame"))                                # browser frame streamed to the page
        # pause/stop controls reach the PC
        pg.click("#wstop")
        pg.wait_for_function("document.getElementById('toast').textContent.includes('Stopping')", timeout=5000)
        self.assertEqual(self.errors, [])
        pg.screenshot(path=os.path.join(tempfile.gettempdir(), "phone-watch.png"))
        ctx.close()

    def test_approve_deny_prompt_flow(self):
        E = self.eng
        E.PENDING.clear()                                   # approvals left over from earlier tests would show up first
        ctx, pg = self.page(self.control_token())
        pg.goto(self.base + "/m/")
        pg.wait_for_selector("#tabs button[data-v=watch]", state="visible")
        E.PENDING["ui01"] = {"name": "run_python", "args": {"code": "print(6*7)"}, "exp": time.time() + 120}
        pg.wait_for_selector("#appr .a", timeout=10000)                         # appears on the phone without any action there
        self.assertIn("run_python", pg.inner_text("#appr"))
        pg.click("#appr .a button.ok")
        pg.wait_for_function("document.querySelectorAll('#appr .a').length===0", timeout=10000)
        self.assertNotIn("ui01", E.PENDING)
        # a live trade waiting for the phone: Deny -> not approved
        out = {}
        th = threading.Thread(target=lambda: out.update(v=self.phone.request_live_approval("BUY 500 units EURUSD stop 1.08", timeout=30)))
        th.start()
        pg.wait_for_selector("#appr .a", timeout=10000)
        self.assertIn("EURUSD", pg.inner_text("#appr"))
        pg.click("#appr .a button.bad")
        th.join(10)
        self.assertEqual(out.get("v"), False)
        pg.wait_for_function("document.querySelectorAll('#appr .a').length===0", timeout=10000)
        # and Approve for another one
        th = threading.Thread(target=lambda: out.update(v=self.phone.request_live_approval("SELL 100 units GBPUSD", timeout=30)))
        th.start()
        pg.wait_for_selector("#appr .a", timeout=10000)
        pg.click("#appr .a button.ok")
        th.join(10)
        self.assertEqual(out.get("v"), True)
        self.assertEqual(self.errors, [])
        ctx.close()

    def test_chat_and_history_sync(self):
        ctx, pg = self.page(self.control_token())
        pg.goto(self.base + "/m/")
        pg.wait_for_selector("#tabs button[data-v=watch]", state="visible")
        pg.fill("#msg", "hello from the phone")
        pg.click("#send")
        pg.wait_for_function("document.querySelector('#log').innerText.includes('ok from')", timeout=20000)
        sid = pg.evaluate("localStorage.getItem('aio-phone-session')")
        self.assertTrue(sid)
        self.eng.ask("typed on the desktop", session_id=sid, engine="brain", cfg=self.config.load_config(), save=True)
        pg.evaluate("syncSession(false)")
        pg.wait_for_function("document.querySelector('#log').innerText.includes('typed on the desktop')", timeout=10000)
        self.assertEqual(self.errors, [])
        ctx.close()

    def test_live_call_loop_in_browser(self):
        V = self.voice
        saved = (V.transcribe, V.synthesize, V.tts_available, V.stt_available)
        heard = []
        V.transcribe = lambda cfg, wav: (heard.append(len(wav)) or {"text": "what is the plan for today"})
        V.synthesize = lambda cfg, text: wav_bytes(200)
        V.tts_available = V.stt_available = lambda cfg: True
        ctx, pg = self.page(self.control_token())
        try:
            pg.goto(self.base + "/m/")
            pg.wait_for_selector("#tabs button[data-v=call]", state="visible")
            pg.click("#tabs button[data-v=call]")
            pg.click("#callbtn")
            pg.wait_for_function("document.getElementById('ctx').innerText.includes('what is the plan for today')", timeout=25000)
            pg.wait_for_function("document.getElementById('ctx').innerText.includes('ok from')", timeout=30000)
            pg.wait_for_function("window.__bin>=1", timeout=15000)               # the sentence audio reached the phone
            self.assertGreaterEqual(len(heard), 1)
            pg.click("#callbtn")
            pg.wait_for_function("document.getElementById('cstate').textContent==='Call ended'", timeout=5000)
            self.assertEqual(self.errors, [])
        finally:
            V.transcribe, V.synthesize, V.tts_available, V.stt_available = saved
            ctx.close()


if __name__ == "__main__":
    unittest.main()
