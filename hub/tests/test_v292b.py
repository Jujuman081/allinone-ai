"""v2.9.2: a pruned screenshot in old chat history returns a placeholder image (200) instead of 404."""
import os, sys, threading, unittest, urllib.request, urllib.error
from http.server import ThreadingHTTPServer
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_addons import Base  # noqa: E402


class MissingImageTests(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from aiohub import server
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        cls.srv.token = server.hub_token()
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.srv.server_address[1]

    def get(self, path):
        rq = urllib.request.Request(self.base + path, headers={"X-AIO-Token": self.srv.token})
        try:
            with urllib.request.urlopen(rq) as r:
                return r.status, r.headers["Content-Type"], r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers["Content-Type"], e.read()

    def test_missing_image_is_placeholder(self):
        s, ct, b = self.get("/api/output/images/screen-gone.png")
        self.assertEqual(s, 200)
        self.assertIn("svg", ct)
        self.assertIn(b"no longer stored", b)

    def test_missing_audio_still_404(self):
        self.assertEqual(self.get("/api/output/audio/gone.wav")[0], 404)

    def test_bad_name_still_rejected(self):
        self.assertEqual(self.get("/api/output/images/..%2F..%2Fx")[0], 400)
