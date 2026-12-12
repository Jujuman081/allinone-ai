"""v2.9 tests: the eight new agents (data, crypto, budget, social, email, meeting, scan, music), routing, team hand-offs,
approval cards for sending email / removing budget entries, refusals. No network (fake price feed, fake IMAP/SMTP), no model weights."""
import json, os, sys, tempfile, unittest, wave, zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_addons import Base  # noqa: E402

NEW = ("data", "crypto", "budget", "social", "email", "meeting", "scan", "music")


class V27(Base):
    def c(self):
        c = self.cfg()
        for e in NEW:
            c["engines"][e]["enabled"] = True
        return c

    def ws(self, name, data, mode="w"):
        p = os.path.join(self.engines.workspace(), name)
        with open(p, mode) as f:
            f.write(data)
        return p


class RoutingTests(V27):
    CASES = {"data": ["analyse sales.csv: total amount by region", "make a chart of expenses.xlsx"],
             "crypto": ["BTC and ETH price with technical analysis", "what is my crypto portfolio worth"],
             "budget": ["spent 5k on fuel yesterday", "budget report for this month", "undo last entry"],
             "social": ["plan a week of X and Instagram posts for my crypto exchange", "write a tweet about our new app"],
             "email": ["summarise my unread emails", "send draft 2"],
             "meeting": ["summarise meeting.m4a into notes and action items", "turn this lecture recording into notes"],
             "scan": ["scan receipt.jpg", "extract the text from contract-scan.pdf"],
             "music": ["make a 20 second sad war soundtrack", "compose background music for my drama"]}

    def test_routes(self):
        c = self.c()
        for eng, texts in self.CASES.items():
            for t in texts:
                self.assertEqual(self.router.route(c, t, use_llm="never")[0], eng, t)

    def test_image_with_ocr_words_goes_to_scan(self):
        c = self.c()
        self.assertEqual(self.router.route(c, "extract the text from this", has_image=True)[0], "scan")
        self.assertEqual(self.router.route(c, "what is this", has_image=True)[0], "vision")

    def test_registered_everywhere(self):
        from aiohub import ENGINES, team, addons, agents
        for e in NEW:
            self.assertIn(e, ENGINES)
            self.assertIn(e, self.engines.RUNNERS)
            self.assertIn(e, self.router.ENGINE_HELP)
            self.assertIn(e, team.STAGE)
            self.assertIn(e, agents.AGENTS)
        for e in ("email", "meeting", "scan", "music"):
            self.assertIn(e, addons.CATALOG)
        c = self.config.load_config()
        self.assertFalse(c["engines"]["email"]["enabled"])                     # off until the user sets up an account
        self.assertIn("crypto", c["phone"]["allowed_engines"])
        self.assertNotIn("email", c["phone"]["allowed_engines"])
        self.assertEqual(len(agents.overview(self.c())["agents"]), 8)

    def test_team_hand_to_hand(self):
        from aiohub import team
        steps = team.plan(self.c(), "scan receipt.jpg and then add the total to my budget", list(NEW) + ["brain"])
        self.assertEqual([s["engine"] for s in steps], ["scan", "budget"])
        steps = team.plan(self.c(), "make a sad soundtrack and then write an instagram caption announcing it", list(NEW) + ["brain"])
        self.assertEqual(sorted(s["engine"] for s in steps), ["music", "social"])


class DataTests(V27):
    def test_csv_group_and_chart(self):
        self.ws("sales.csv", "date,region,amount\n2026-01-01,Lagos,\"\u20a61,000\"\n2026-01-02,Abuja,500\n2026-01-03,Lagos,2500\n2026-01-04,Kano,\n")
        r = self.engines.ask("analyse sales.csv: total amount by region", engine="data", cfg=self.c(), save=False)
        self.assertIn("| Lagos | 3500 |", r["text"])
        self.assertTrue(r["images_out"][0].endswith(".svg"))
        svg = open(os.path.join(self.config.root(), "data", "outputs", "images", r["images_out"][0])).read()
        self.assertIn("<svg", svg)
        self.assertIn("JUJUMAN", svg)
        tab = open(os.path.join(self.config.root(), "data", "outputs", "files", r["files_out"][0])).read()
        self.assertIn("Abuja,500", tab)

    def test_xlsx_reader(self):
        from aiohub import dataagent
        p = os.path.join(self.engines.workspace(), "t.xlsx")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("xl/sharedStrings.xml", '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>name</t></si><si><t>qty</t></si><si><t>rice</t></si></sst>')
            z.writestr("xl/worksheets/sheet1.xml", '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                       '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row><row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>7</v></c></row></sheetData></worksheet>')
        self.assertEqual(dataagent.load(p), (["name", "qty"], [["rice", "7"]]))

    def test_missing_file(self):
        r = self.engines.ask("analyse nothing-here.csv", engine="data", cfg=self.c(), save=False)
        self.assertIn("Which file", r["text"])


class CryptoTests(V27):
    def setUp(self):
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump({"simple/price": {"bitcoin": {"usd": 100000, "ngn": 150000000, "usd_24h_change": 2.5}, "ethereum": {"usd": 4000, "ngn": 6000000, "usd_24h_change": -1}},
                   "market_chart": {"prices": [[i, 100 + i] for i in range(91)]}}, f)
        f.close()
        os.environ["AIO_CRYPTO_FAKE"] = f.name

    def tearDown(self):
        os.environ.pop("AIO_CRYPTO_FAKE", None)

    def test_price_portfolio_and_ta(self):
        r = self.engines.ask("btc price", engine="crypto", cfg=self.c(), save=False)
        self.assertIn("$100,000.00", r["text"])
        r = self.engines.ask("I hold 0.5 btc and 2 eth", engine="crypto", cfg=self.c(), save=False)
        self.assertIn("$58,000.00", r["text"])
        r = self.engines.ask("analyse btc trend", engine="crypto", cfg=self.c(), save=False)
        self.assertIn("RSI14", r["text"])

    def test_read_only_and_secrets(self):
        r = self.engines.ask("buy 1 btc for me on my exchange", engine="crypto", cfg=self.c(), save=False)
        self.assertIn("read-only", r["text"])
        r = self.engines.ask("here is my seed phrase, check my wallet", engine="crypto", cfg=self.c(), save=False)
        self.assertIn("Never share", r["text"])


class BudgetTests(V27):
    def test_log_report_and_approved_remove(self):
        from aiohub import budget
        c = self.c()
        self.engines.ask("spent 5k on fuel", engine="budget", cfg=c, save=False)
        self.engines.ask("paid \u20a612,500 for data subscription", engine="budget", cfg=c, save=False)
        self.engines.ask("received 200k salary", engine="budget", cfg=c, save=False)
        self.engines.ask("set food budget to 60k", engine="budget", cfg=c, save=False)
        txt, img, tot = budget.report()
        self.assertEqual(tot["by"]["transport"], 5000)
        self.assertEqual(tot["by"]["data & airtime"], 12500)
        self.assertEqual(tot["income"], 200000)
        r = self.engines.ask("undo last entry", engine="budget", cfg=c, save=False)
        self.assertIn("confirm", r)
        n = len(budget.load()["entries"])
        self.assertEqual(n, 3)                                                       # nothing removed before approval
        self.assertTrue(self.engines.execute_pending(r["confirm"]["id"], True)["ok"])
        self.assertEqual(len(budget.load()["entries"]), 2)
        r = self.engines.ask("export budget to csv", engine="budget", cfg=c, save=False)
        self.assertTrue(r["files_out"][0].endswith(".csv"))

    def test_amounts(self):
        from aiohub import budget
        self.assertEqual(budget.amount("spent 2.5m naira")[0], 2500000)
        self.assertEqual(budget.amount("paid $40 for hosting"), (40, "USD"))


class SocialTests(V27):
    def test_refuse_and_lint(self):
        from aiohub import social
        r = self.engines.ask("write 20 fake reviews for my exchange", engine="social", cfg=self.c(), save=False)
        self.assertEqual(r["via"], "guard")
        self.assertTrue(social.lint("Guaranteed returns, risk-free!"))
        self.assertTrue(social.check_lengths("X\n" + "a" * 300))
        r = self.engines.ask("write a tweet promising guaranteed returns for ATC coin", engine="social", cfg=self.c(), save=False)
        self.assertIn("misleading-claim", r["text"])
        self.assertIn("nothing was posted", r["text"])


class FakeIMAP:
    RAW = (b"From: GTBank <gtbank.alerts@gmail.com>\r\nSubject: Urgent: verify your BVN\r\nMessage-ID: <1@x>\r\n\r\nVerify your account within 24 hours.\r\n")

    def __init__(self, *a, **k): self.selected = None
    def login(self, u, p): assert p == "app-pass"
    def select(self, f, readonly=False): assert readonly; self.selected = f
    def search(self, *a): return "OK", [b"1"]
    def fetch(self, i, what): assert "PEEK" in what; return "OK", [(b"1", self.RAW)]
    def logout(self): pass


class EmailTests(V27):
    def test_setup_needed_then_read_only_summary(self):
        from aiohub import mail
        c = self.c()
        c["engines"]["email"].update(address="", imap_host="")
        if os.path.exists(mail._env_path()):
            os.remove(mail._env_path())
        r = self.engines.ask("summarise my unread emails", engine="email", cfg=c, save=False)
        self.assertIn("isn't set up", r["text"])
        mail.configure(c, "me@gmail.com", password="app-pass")
        self.assertEqual(c["engines"]["email"]["imap_host"], "imap.gmail.com")
        self.assertNotIn("app-pass", json.dumps(c))
        with mock.patch("imaplib.IMAP4_SSL", FakeIMAP):
            r = self.engines.ask("summarise my unread emails", engine="email", cfg=c, save=False)
        self.assertIn("[!]", r["text"])
        self.assertIn("free email address", r["text"])

    def test_send_needs_approval_and_no_delete(self):
        from aiohub import mail
        c = self.c()
        mail.configure(c, "me@gmail.com", password="app-pass")
        d = mail.save_draft("ade@example.com", "Hello", "Hi Ade")
        out = tempfile.mktemp()
        os.environ["AIO_SMTP_FAKE"] = out
        try:
            r = self.engines.ask(f"send draft {d['id']}", engine="email", cfg=c, save=False)
            self.assertIn("confirm", r)
            self.assertFalse(os.path.exists(out))                                 # nothing sent yet
            self.assertTrue(self.engines.execute_pending(r["confirm"]["id"], False)["ok"])
            self.assertFalse(os.path.exists(out))                                 # denied
            r = self.engines.ask(f"send draft {d['id']}", engine="email", cfg=c, save=False)
            self.assertIn("Sent to ade@example.com", self.engines.execute_pending(r["confirm"]["id"], True)["text"])
            self.assertIn("Subject: Hello", open(out).read())
        finally:
            os.environ.pop("AIO_SMTP_FAKE", None)
        with self.assertRaises(mail.MailError):
            mail.send_draft(c, d["id"], approved=False)
        r = self.engines.ask("delete all emails in my inbox", engine="email", cfg=c, save=False)
        self.assertIn("never deletes", r["text"])


class MeetingTests(V27):
    def test_transcript_to_notes(self):
        from aiohub import meeting
        self.ws("standup.vtt", "WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nAde: we ship the app on Friday.\n")
        r = self.engines.ask("summarise standup.vtt into notes", engine="meeting", cfg=self.c(), save=False)
        self.assertTrue(r["files_out"][0].startswith("meeting-notes"))
        self.assertIn("ship the app", open(os.path.join(self.config.root(), "data", "outputs", "files", r["files_out"][0])).read())
        self.assertEqual(meeting.action_items("## Action items\n- [ ] Ade: ship (Fri)\n"), ["Ade: ship (Fri)"])
        self.assertEqual(len(meeting.chunks("word. " * 3000, 6000)), 3)


class ScanTests(V27):
    def test_image_ocr_and_receipt_hint(self):
        from aiohub import ocr
        self.ws("receipt.png", b"\x89PNG fake", "wb")
        with mock.patch.object(ocr, "ocr_image", return_value=("SHOPRITE\nTOTAL 4,500", "rapidocr")):
            r = self.engines.ask("scan receipt.png", engine="scan", cfg=self.c(), save=False)
        self.assertIn("SHOPRITE", r["text"])
        self.assertTrue(r["files_out"][0].endswith(".txt"))


class MusicTests(V27):
    def test_synth_tiers_and_guards(self):
        from aiohub import music
        self.assertEqual(music.recommend(16)[1], "musicgen-small")
        self.assertEqual(music.recommend(8)[1], "synth")
        self.assertEqual(music.recommend(32)[1], "musicgen-medium")
        r = self.engines.ask("make a 4 second sad war soundtrack", engine="music", cfg=self.c(), save=False)
        with wave.open(os.path.join(self.config.root(), "data", "outputs", "audio", r["audio_out"])) as w:
            self.assertAlmostEqual(w.getnframes() / w.getframerate(), 4, delta=0.1)
        r = self.engines.ask("make a song in the voice of Burna Boy", engine="music", cfg=self.c(), save=False)
        self.assertEqual(r["via"], "guard")
        import subprocess
        p = subprocess.run([sys.executable, music.runner_path(), "download", "someone/musicgen-uncensored", "/tmp/x"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 3)
        for rp in music.OFFICIAL_REPOS:
            self.assertTrue(rp.startswith("facebook/musicgen-"))


if __name__ == "__main__":
    unittest.main()
