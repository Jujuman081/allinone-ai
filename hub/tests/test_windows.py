"""Windows hardening that can be checked without a Windows PC: doctor logic against a fake Windows, the pure-Python certificate,
PowerShell script safety (parsed and run with pwsh when it is installed), PSScriptAnalyzer and the installer's -DryRun."""
import base64, os, shutil, subprocess, sys, tempfile, unittest, ssl
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from aiohub import config, doctor, pycert, winps  # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
PWSH = os.environ.get("AIO_PWSH") or shutil.which("pwsh") or ("/home/box/tools/pwsh/pwsh" if os.path.exists("/home/box/tools/pwsh/pwsh") else None)
PSA = os.environ.get("AIO_PSA", "/home/box/tools/psmods/PSScriptAnalyzer/PSScriptAnalyzer.psd1")
PS_ENV = dict(os.environ, DOTNET_SYSTEM_GLOBALIZATION_INVARIANT="1")


class FakeWin(doctor.Env):
    os_name, platform = "nt", "win32"
    executable = r"E:\AllInOneAI\runtime\python\python.exe"
    environ = {"SystemRoot": r"C:\Windows"}

    def __init__(self, fs="NTFS", long_paths=False, files=(), powershell=True, free=50.0, writable=True, ports_busy=()):
        self.fs, self.lp, self.files, self.ps, self.free, self.w, self.busy = fs, long_paths, set(files), powershell, free, writable, set(ports_busy)

    def which(self, n):
        return (r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe" if n == "powershell" and self.ps else None)

    def exists(self, p):
        return p in self.files or (p.endswith("WindowsPowerShell\\v1.0\\powershell.exe") and self.ps)

    def listdir(self, p):
        return ["python312._pth"]

    def writable(self, p):
        return self.w

    def free_gb(self, p):
        return self.free

    def port_free(self, port, host="127.0.0.1"):
        return port not in self.busy

    def fs_type(self, p):
        return self.fs

    def long_paths_enabled(self):
        return self.lp


def levels(checks):
    return {c["id"]: c["level"] for c in checks}


class DoctorTests(unittest.TestCase):
    def cfg(self, **k):
        c = config.load_config()
        c["phone"] = dict(c.get("phone", {}), **k)
        return c

    def test_healthy_windows(self):
        L = levels(doctor.run(self.cfg(), FakeWin(), r"E:\AllInOneAI"))
        self.assertNotIn("fail", L.values())
        self.assertEqual(L["fs"], "ok")
        self.assertEqual(L["openssl"], "info")           # no openssl: built-in certificate generator, not a failure

    def test_fat32_is_a_failure(self):
        ch = doctor.run(self.cfg(), FakeWin(fs="FAT32"), r"F:\AllInOneAI")
        self.assertEqual(levels(ch)["fs"], "fail")
        self.assertFalse(doctor.summary(ch)["healthy"])
        self.assertIn("exFAT", [c for c in ch if c["id"] == "fs"][0]["fix"])

    def test_long_path_and_bad_characters(self):
        root = "C:\\Users\\someone\\Documents\\" + "very-long-folder-name\\" * 6 + "AllInOneAI"
        self.assertEqual(levels(doctor.run(self.cfg(), FakeWin(long_paths=False), root))["root-length"], "warn")
        self.assertEqual(levels(doctor.run(self.cfg(), FakeWin(long_paths=True), root))["root-length"], "info")
        self.assertEqual(levels(doctor.run(self.cfg(), FakeWin(), r"E:\R&D\AllInOneAI"))["root-chars"], "warn")

    def test_git_for_windows_openssl_is_found(self):
        L = levels(doctor.run(self.cfg(), FakeWin(files=[doctor.GIT_OPENSSL[0]]), r"E:\AllInOneAI"))
        self.assertEqual(L["openssl"], "ok")

    def test_missing_powershell_and_low_disk(self):
        L = levels(doctor.run(self.cfg(), FakeWin(powershell=False, free=3.0), r"E:\AllInOneAI"))
        self.assertEqual(L["powershell"], "warn")
        self.assertEqual(L["disk"], "warn")

    def test_read_only_drive_fails(self):
        self.assertEqual(levels(doctor.run(self.cfg(), FakeWin(writable=False), r"E:\AllInOneAI"))["root-write"], "fail")

    def test_firewall_note_only_when_phone_on(self):
        self.assertNotIn("firewall", levels(doctor.run(self.cfg(enabled=False), FakeWin(), r"E:\AllInOneAI")))
        self.assertIn("firewall", levels(doctor.run(self.cfg(enabled=True), FakeWin(), r"E:\AllInOneAI")))

    def test_real_machine_runs(self):
        ch = doctor.run(self.cfg(), root=tempfile.mkdtemp())
        self.assertTrue(ch and doctor.render(ch))


class CertTests(unittest.TestCase):
    def test_pure_python_cert_is_valid_and_loadable(self):
        crt, key, d = pycert.make_self_signed(ips=("192.168.1.20", "127.0.0.1"))
        self.assertTrue(pycert.verify(d["pub"], d["tbs"], *d["sig"]))
        self.assertFalse(pycert.verify(d["pub"], d["tbs"] + b"x", *d["sig"]))
        tmp = tempfile.mkdtemp()
        cp, kp = os.path.join(tmp, "c.pem"), os.path.join(tmp, "k.pem")
        open(cp, "w").write(crt)
        open(kp, "w").write(key)
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(cp, kp)
        if shutil.which("openssl"):
            r = subprocess.run(["openssl", "verify", "-CAfile", cp, cp], capture_output=True, text=True)
            self.assertIn("OK", r.stdout)
            t = subprocess.run(["openssl", "x509", "-in", cp, "-noout", "-text"], capture_output=True, text=True).stdout
            self.assertIn("IP Address:192.168.1.20", t)

    def test_phone_uses_fallback_when_openssl_is_missing(self):
        from aiohub import phone
        os.environ["AIO_ROOT"] = tempfile.mkdtemp()
        orig = phone._openssl
        phone._openssl = lambda: None
        try:
            r = phone.ensure_cert("10.1.2.3")
            self.assertTrue(r and os.path.exists(r[0]))
            ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(*r)
            self.assertEqual(phone.ensure_cert("10.1.2.3"), r)               # reused while the address is unchanged
            crt1 = open(r[0]).read()
            phone.ensure_cert("10.9.9.9")
            self.assertNotEqual(open(r[0]).read(), crt1)                     # regenerated for a new LAN address
        finally:
            phone._openssl = orig


@unittest.skipUnless(PWSH, "pwsh not installed")
class PowerShellTests(unittest.TestCase):
    def ps(self, *args, **kw):
        return subprocess.run([PWSH, "-NoProfile"] + list(args), capture_output=True, text=True, env=PS_ENV, timeout=120, **kw)

    def test_embedded_scripts_parse(self):
        for name in ("NOTIFY", "PLAY", "CAPTURE", "DPI"):
            script = getattr(winps, name)
            r = self.ps("-Command", "$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseInput([Console]::In.ReadToEnd(),[ref]$t,[ref]$e);$e.Count", input=script)
            self.assertEqual(r.stdout.strip(), "0", name + ": " + r.stdout + r.stderr)

    def test_text_with_quotes_cannot_break_out(self):
        evil = "don’t ‘forget’ '; Write-Output INJECTED; '\"`$(Write-Output INJECTED2) "
        argv, env = winps.build("Write-Output $env:AIO_ARG_TEXT", text=evil)
        argv[0] = PWSH
        r = subprocess.run(argv, env=dict(env, DOTNET_SYSTEM_GLOBALIZATION_INVARIANT="1"), capture_output=True, text=True, timeout=60)
        self.assertEqual(r.stdout.strip(), evil.strip())
        self.assertNotIn("\nINJECTED", "\n" + r.stdout)

    def test_script_analyzer_is_clean(self):
        if not os.path.exists(PSA):
            self.skipTest("PSScriptAnalyzer not installed")
        cmd = (f"Import-Module '{PSA}'; $r = Get-ChildItem -Path '{REPO}' -Recurse -Filter *.ps1 | Where-Object {{ $_.FullName -notmatch '[\\\\/]\\.git[\\\\/]' }} | "
               "ForEach-Object { Invoke-ScriptAnalyzer -Path $_.FullName -Severity Error,Warning,Information }; "
               "if ($r) { $r | ForEach-Object { \"$($_.ScriptName):$($_.Line) $($_.RuleName)\" }; exit 1 }")
        r = self.ps("-Command", cmd)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_install_dry_run_changes_nothing(self):
        target = os.path.join(tempfile.mkdtemp(), "usb")
        r = self.ps("-File", os.path.join(REPO, "install.ps1"), "-DryRun", "-Portable", target, "-Model", "4b", "-Addons", "voice")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Nothing was changed", r.stdout)
        self.assertIn("qwen3:4b-instruct", r.stdout)
        self.assertFalse(os.path.exists(target))

    def test_install_refuses_real_run_off_windows(self):
        r = self.ps("-File", os.path.join(REPO, "install.ps1"), "-NoModels")
        self.assertNotEqual(r.returncode, 0)

    def test_start_stop_dry_run(self):
        root = os.path.join(tempfile.mkdtemp(), "AllInOneAI")
        os.makedirs(os.path.join(root, "app")), os.makedirs(os.path.join(root, "data", "run")), os.makedirs(os.path.join(root, "runtime", "python"))
        shutil.copytree(os.path.join(REPO, "portable"), os.path.join(root, "app", "portable"))
        os.symlink(sys.executable, os.path.join(root, "runtime", "python", "python.exe"))
        env = dict(PS_ENV, AIO_NO_BROWSER="1")
        r = subprocess.run([PWSH, "-NoProfile", "-File", os.path.join(root, "app", "portable", "start.ps1"), "-DryRun", "-SkipCheck"], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("would start hub", r.stdout)
        self.assertFalse(os.path.exists(os.path.join(root, "data", "run", "hub.pid")))
        open(os.path.join(root, "data", "run", "hub.pid"), "w").write(str(os.getppid()))        # a pid that is NOT ours
        r = subprocess.run([PWSH, "-NoProfile", "-File", os.path.join(root, "app", "portable", "stop.ps1"), "-DryRun"], capture_output=True, text=True, env=env, timeout=60)
        self.assertNotIn("would stop", r.stdout)


if __name__ == "__main__":
    unittest.main()
