"""App management for the PC manager (v2.10): install / uninstall / update apps, bootstrap winget, vendor fallback, missing add-ons.

Design rules (see docs/PC-MANAGEMENT.md):
  * Detection and planning are deterministic (no LLM decides which command runs).
  * Nothing that changes the machine runs without the user's click on the EXISTING Approve button (engines.PENDING / execute_pending).
  * The commands are built from validated pieces (package id regex, fixed flags, fixed official URLs); the model never supplies command text.
  * Every command text is checked against engines.ALWAYS_REFUSE / SECRETS_RE as a last line of defence.
"""
import difflib, locale, os, re, shutil, subprocess, sys, threading, time, urllib.parse, urllib.request
from . import config, guard

IS_WIN = os.name == "nt"        # tests monkeypatch these
IS_MAC = sys.platform == "darwin"

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+\-]{1,100}$")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9 .+#_\-]{0,39}$")
SOURCES = ("winget", "msstore")

# Colloquial name -> what to SEARCH for. These are search terms only; the package id always comes from winget/brew/apt search.
ALIASES = {
    "whatsapp": "WhatsApp", "whats app": "WhatsApp", "chrome": "Google Chrome", "google chrome": "Google Chrome", "firefox": "Mozilla Firefox",
    "vlc": "VLC media player", "vlc player": "VLC media player", "zoom": "Zoom", "telegram": "Telegram Desktop", "spotify": "Spotify",
    "discord": "Discord", "skype": "Skype", "7zip": "7-Zip", "7-zip": "7-Zip", "winrar": "WinRAR", "notepad++": "Notepad++", "notepad plus plus": "Notepad++",
    "vscode": "Visual Studio Code", "vs code": "Visual Studio Code", "visual studio code": "Visual Studio Code", "git": "Git", "python": "Python 3",
    "nodejs": "Node.js", "node": "Node.js", "node.js": "Node.js", "obs": "OBS Studio", "obs studio": "OBS Studio", "steam": "Steam", "tiktok": "TikTok",
    "instagram": "Instagram", "facebook": "Facebook", "netflix": "Netflix", "slack": "Slack", "teams": "Microsoft Teams", "libreoffice": "LibreOffice",
    "foxit": "Foxit PDF Reader", "adobe reader": "Adobe Acrobat Reader", "acrobat reader": "Adobe Acrobat Reader", "brave": "Brave", "opera": "Opera",
    "edge": "Microsoft Edge", "teamviewer": "TeamViewer", "anydesk": "AnyDesk", "idm": "Internet Download Manager", "telegram desktop": "Telegram Desktop",
    "signal": "Signal", "gimp": "GIMP", "audacity": "Audacity", "handbrake": "HandBrake", "kodi": "Kodi", "winzip": "WinZip", "putty": "PuTTY",
    "filezilla": "FileZilla", "postman": "Postman", "docker": "Docker Desktop", "android studio": "Android Studio", "flutter": "Flutter",
}

# Official vendor installers (fallback only when winget is unusable). host suffixes = where the download may come from (incl. redirects).
VENDOR = {
    "WhatsApp": ("https://get.microsoft.com/installer/download/9NKSQGP7F2NH?cid=website_cta_psi", ("microsoft.com", "whatsapp.com", "whatsapp.net", "dsx.mp.microsoft.com", "delivery.mp.microsoft.com")),
    "Google Chrome": ("https://dl.google.com/chrome/install/ChromeStandaloneSetup64.exe", ("google.com",)),
    "Mozilla Firefox": ("https://download.mozilla.org/?product=firefox-latest&os=win64&lang=en-US", ("mozilla.org", "mozilla.net")),
    "Zoom": ("https://zoom.us/client/latest/ZoomInstallerFull.exe", ("zoom.us", "zoom.com")),
    "Telegram Desktop": ("https://telegram.org/dl/desktop/win64", ("telegram.org", "tdesktop.com")),
    "Spotify": ("https://download.scdn.co/SpotifySetup.exe", ("scdn.co", "spotify.com")),
    "Discord": ("https://discord.com/api/downloads/distributions/app/installers/latest?channel=stable&platform=win&arch=x64&format=exe", ("discord.com", "discordapp.net", "discord.media")),
    "Visual Studio Code": ("https://code.visualstudio.com/sha/download?build=stable&os=win32-x64-user", ("visualstudio.com", "microsoft.com", "vscode-cdn.net", "azureedge.net")),
    "VLC media player": ("vlc-latest", ("videolan.org",)),
}
MS_HOSTS = ("aka.ms", "microsoft.com", "github.com", "githubusercontent.com", "azureedge.net", "windowsupdate.com", "microsoft.net")
WINGET_DEPS = (
    ("Microsoft.VCLibs.x64.14.00.Desktop.appx", "https://aka.ms/Microsoft.VCLibs.x64.14.00.Desktop.appx"),
    ("Microsoft.UI.Xaml.2.8.x64.appx", "https://github.com/microsoft/microsoft-ui-xaml/releases/download/v2.8.6/Microsoft.UI.Xaml.2.8.x64.appx"),
)
WINGET_BUNDLE = ("Microsoft.DesktopAppInstaller.msixbundle", "https://aka.ms/getwinget")

ADDON_WORDS = {"coding": "coding", "coder": "coding", "code": "coding", "programming": "coding", "browser": "browser", "web": "browser", "documents": "documents",
               "document": "documents", "vision": "vision", "voice": "voice", "speech": "voice", "image": "image", "images": "image", "picture": "image",
               "forex": "forex", "video": "video", "editor": "editor", "editing": "editor", "email": "email", "mail": "email", "meeting": "meeting",
               "meetings": "meeting", "scan": "scan", "ocr": "scan", "music": "music", "light": "light"}


# ------------------------------------------------------------------ plumbing (everything external goes through run_cmd / ps so tests can mock it)
def _decode(b):
    if isinstance(b, str):
        return b
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):                       # Tee-Object / Out-File in Windows PowerShell 5.1 writes UTF-16
        return b.decode("utf-16", "replace")
    for enc in ("utf-8", locale.getpreferredencoding(False)):
        try:
            return b.decode(enc)
        except Exception:
            continue
    return b.decode("utf-8", "replace")


def assert_safe(*parts):
    """Last line of defence: the hub's own deny lists apply to every command text this module builds."""
    from . import engines
    text = " ".join(str(p) for p in parts)
    if engines.SECRETS_RE.search(text) or engines.ALWAYS_REFUSE.search(text):
        raise PermissionError("refused: this matches the hub's always-refused patterns")


_TX = threading.local()          # transcript of the terminal commands run for the current request (shown to the user)


def tx_begin():
    _TX.rows = []


def tx_rows():
    return list(getattr(_TX, "rows", []))


def visible_mode():
    try:
        return bool(config.load_config().get("pcmanage", {}).get("visible_terminal", False))
    except Exception:
        return False


def _emit(kind, **k):
    try:
        from . import activity
        activity.emit(kind, **k)
    except Exception:
        pass


def _record(cmd, rc, text):
    rows = getattr(_TX, "rows", None)
    if rows is not None and len(rows) < 40:
        rows.append({"cmd": str(cmd)[:600], "rc": rc, "out": (text or "")[-700:]})


def _ps_quote(a):
    return "'" + str(a).replace("'", "''") + "'"


def run_cmd(argv, timeout=120, env=None, check=True, display=None, change=False):
    """-> (returncode, text). Never raises for a failing command; returns (-1, message) on timeout / missing program.
    The command and its output are streamed to the Watch panel (activity events) and recorded in the request's transcript.
    change=True + pcmanage.visible_terminal on (Windows): the command runs in a visible PowerShell window the user can watch."""
    if check:
        assert_safe(*argv)
    shown = display or " ".join(str(a) for a in argv)
    _emit("tool", name="terminal", args={"command": shown[:400]})
    kw, outfile, sp = {}, None, None
    argv_run = list(argv)
    if os.name == "nt":
        kw["creationflags"] = 0x08000000   # CREATE_NO_WINDOW
        if change and visible_mode():
            import tempfile
            outfile = os.path.join(tempfile.gettempdir(), "aio-pc-%d.txt" % os.getpid())
            sp = os.path.join(tempfile.gettempdir(), "aio-pc-%d.ps1" % os.getpid())
            body = "& " + " ".join(_ps_quote(a) for a in argv) + " 2>&1 | Tee-Object -FilePath " + _ps_quote(outfile)
            with open(sp, "w", encoding="utf-8-sig") as f:
                f.write("$host.UI.RawUI.WindowTitle='AIO Hub - running (watch)';Write-Host ('PS> ' + " + _ps_quote(shown[:300]) + ") -ForegroundColor Cyan\n" + body +
                        "\n$c=$LASTEXITCODE;Write-Host ('exit code ' + $c) -ForegroundColor Yellow;Start-Sleep 6;exit $c\n")
            argv_run = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", sp]
            kw["creationflags"] = 0x10                                    # CREATE_NEW_CONSOLE
    lines, rc = [], -1
    try:
        pr = subprocess.Popen(argv_run, stdout=None if outfile else subprocess.PIPE, stderr=None if outfile else subprocess.STDOUT, env=env, **kw)
        killed = []
        timer = threading.Timer(timeout, lambda: (killed.append(1), pr.kill()))
        timer.start()
        try:
            if outfile:
                pr.wait()
            else:
                buf = b""
                while True:
                    ch = pr.stdout.read1(4096) if hasattr(pr.stdout, "read1") else pr.stdout.read(4096)
                    if not ch:
                        break
                    buf += ch
                    parts = re.split(rb"[\r\n]+", buf)
                    buf = parts.pop()
                    for ln in parts:
                        t = _decode(ln).replace("\x00", "").rstrip()
                        if t.strip():
                            lines.append(t)
                            _emit("stdout", line=t[:300])
                if buf.strip():
                    t = _decode(buf).replace("\x00", "").rstrip()
                    lines.append(t)
                    _emit("stdout", line=t[:300])
                pr.wait()
        finally:
            timer.cancel()
        rc = pr.returncode
        if outfile:
            try:
                lines = _decode(open(outfile, "rb").read()).replace("\x00", "").splitlines()
            except OSError:
                lines = []
        text = "\n".join(lines)
        if killed:
            text += f"\ntimed out after {timeout}s"
    except OSError as e:
        rc, text = -1, f"{type(e).__name__}: {e}"
    finally:
        for f_ in (outfile, sp):
            if f_ and os.path.exists(f_):
                try:
                    os.remove(f_)
                except OSError:
                    pass
    _record(shown, rc, text)
    return rc, text


def ps(script, timeout=60, change=False, **data):
    """Run a PowerShell script (sent with -EncodedCommand; data goes in $env:AIO_ARG_<NAME>, never into the script text)."""
    from . import winps
    assert_safe(script)
    argv, env = winps.build("[Console]::OutputEncoding=[Text.Encoding]::UTF8;$ProgressPreference='SilentlyContinue';" + script, **data)
    shown = "powershell -NoProfile -Command " + script.strip().replace("\n", " ")
    if data:
        shown = " ".join(f"$env:AIO_ARG_{k.upper()}='{str(v)[:60]}';" for k, v in data.items()) + " " + shown
    return run_cmd(argv, timeout, env, check=False, display=shown, change=change)


def winget_path():
    p = shutil.which("winget")
    if p:
        return p
    la = os.environ.get("LOCALAPPDATA")
    if la:
        c = os.path.join(la, "Microsoft", "WindowsApps", "winget.exe")
        if os.path.exists(c):
            return c
    return None


def platform_key():
    return "win" if IS_WIN else ("mac" if IS_MAC else "linux")


# ------------------------------------------------------------------ intent detection
_FILL = re.compile(r"^(?:(?:hey|hi|hello|ok|okay|so|then|now|please|pls|plz|kindly|just|aio|ai|hub|jarvis)\b[ ,]*|(?:can|could|would|will) you\b[ ,]*(?:please\b[ ,]*)?|"
                   r"i (?:want|need|would like|'d like|wanna|want you) (?:you )?to\b[ ,]*|i want\b[ ,]*|help me (?:to )?|go (?:and )?|try to |you should |let'?s |lets )+")
_TAIL = re.compile(r"(?:\s+(?:please|pls|plz|now|for me|right now|again|quickly|asap|thanks|thank you|ok|okay))+$")
_LOC = re.compile(r"\s+(?:on|in|onto|into|to|for|inside)\s+(?:my|this|the|our)\s+(?:system|pc|computer|laptop|machine|device|windows(?: pc)?|desktop|phone)$")
_LOC2 = re.compile(r"\s+(?:using|with|via|through|from)\s+(?:the\s+)?(?:winget|microsoft store|ms store|store|windows store|official site|website|internet)$")


def norm(task):
    t = (task or "").strip().lower().replace("\u2018", "'").replace("\u2019", "'")
    t = re.sub(r"\s+", " ", t).strip(" .!?,;:")
    for _ in range(3):
        t = _FILL.sub("", t).strip()
        t = _TAIL.sub("", t).strip(" .!?,;:")
    return t


def clean_name(rest):
    rest = re.split(r"\s+(?:and|then|&)\s+", rest, maxsplit=1)[0].strip()
    for _ in range(3):
        rest = _LOC.sub("", rest)
        rest = _LOC2.sub("", rest)
        rest = _TAIL.sub("", rest)
    rest = re.sub(r"^(?:the|a|an|my|new|latest|newest|official)\s+", "", rest)
    rest = re.sub(r"^(?:the|a|an|my|new|latest)\s+", "", rest)
    rest = re.sub(r"\s+(?:app|application|program|software|desktop app|for windows|for pc|installer)$", "", rest).strip()
    rest = re.sub(r"^(?:app|application|program|software)\s+(?:called|named)?\s*", "", rest).strip()
    return rest.strip(" .!?,\"'")


def _verb(w):
    """Map the first word (typos allowed) to install / uninstall / update / None."""
    best, kind = 0.0, None
    for word, k in (("install", "install"), ("uninstall", "uninstall"), ("update", "update"), ("upgrade", "update")):
        r = difflib.SequenceMatcher(None, w, word).ratio()
        if r > best:
            best, kind = r, k
    return kind if best >= 0.82 else None


def parse_addon(n):
    m = re.match(r"^(?:install|add|enable|activate|get|download|set ?up|turn on|switch on|start using)\s+(?:the\s+|a\s+|an\s+|my\s+|new\s+)*(?P<w>[a-z]+)(?:\s+(?:and|\+|&)\s+(?P<w2>[a-z]+))?\s+(?:agent|add-?on|addon|engine|assistant|module|helper|feature|skill)s?$", n)
    if not m:
        return None
    names = []
    for w in (m.group("w"), m.group("w2")):
        if w:
            if w not in ADDON_WORDS:
                return None
            if ADDON_WORDS[w] not in names:
                names.append(ADDON_WORDS[w])
    return {"kind": "addon", "names": names} if names else None


def parse_app(task):
    """-> {"kind":"app","op":"install|uninstall|update|update_all","name":str} | {"kind":"addon",...} | {"kind":"winupdate"|...} | None"""
    n = norm(task)
    if not n or len(n) > 160 or "\n" in (task or ""):
        return None
    ad = parse_addon(n)
    if ad:
        return ad
    if re.match(r"^set ?up\s", n):
        first, rest = "install", re.sub(r"^set ?up\s+", "", n)
    elif n.startswith("download and install "):
        first, rest = "install", n[len("download and install "):]
    else:
        first, _, rest = n.partition(" ")
    if first in ("download", "get", "remove", "delete", "reinstall"):
        op = first
    else:
        op = _verb(first)
    if op is None:
        return None
    if op == "reinstall":
        op = "install"
    rest = rest.strip()
    if not rest:
        return None
    if re.search(r"\bmodels?\b|:\S", rest):
        return None                                              # "install model qwen3:8b" belongs to models.py
    name = clean_name(rest)
    has_kind = bool(re.search(r"\b(app|apps|application|program|software|installer)\b", rest))
    known = name in ALIASES
    if op == "update":
        if re.fullmatch(r"(?:all|everything|all (?:my )?(?:apps|programs|software|applications)|my (?:apps|programs|software)|apps|programs|software|installed (?:apps|programs))", name):
            return {"kind": "app", "op": "update_all", "name": ""}
        if re.fullmatch(r"(?:windows|windows 1[01]|windows update|windows updates|updates|my (?:pc|windows|system|computer|laptop)|pc|computer|laptop|the system|system)", name):
            return {"kind": "winupdate"}
        if re.fullmatch(r"(?:aio hub|aio|yourself|your ?self|the hub|the ai|this ai|hub|ai)", name):
            return {"kind": "selfupdate"}
        if re.search(r"\bdrivers?\b", name):
            return {"kind": "drivers_update"}
        if not (known or has_kind) or not NAME_RE.match(name):
            return None
        return {"kind": "app", "op": "update", "name": name}
    if op in ("remove", "delete", "uninstall"):
        if op != "uninstall" and not (known or has_kind):
            return None
        if not NAME_RE.match(name):
            return None
        return {"kind": "app", "op": "uninstall", "name": name}
    if op in ("download", "get"):
        if not (known or re.search(r"\band install\b", rest) or has_kind) or not NAME_RE.match(name):
            return None
        return {"kind": "app", "op": "install", "name": name}
    if not NAME_RE.match(name) or len(name.split()) > 5:
        return None
    return {"kind": "app", "op": "install", "name": name}


# ------------------------------------------------------------------ winget tables
_ID_LIKE = re.compile(r"^(?:[A-Za-z0-9][A-Za-z0-9_+\-]*(?:\.[A-Za-z0-9_+\-]+)+|[A-Z0-9]{12,14})$")
_VER_LIKE = re.compile(r"^(?:[<>~]\s*)?\d[\w.\-+]*$|^Unknown$", re.I)


def parse_winget_table(text):
    """Rows after the dashed line -> [{"name","id","version","source"}]. Locale-independent (looks for 'id-like token followed by version-like token')."""
    rows, seen_dash = [], False
    for line in (text or "").replace("\r", "\n").split("\n"):
        s = line.strip()
        if not s:
            continue
        if re.fullmatch(r"-{4,}", s):
            seen_dash = True
            continue
        if not seen_dash:
            continue
        toks = s.split()
        for j in range(1, len(toks)):
            if _ID_LIKE.match(toks[j]) and (j + 1 < len(toks) and _VER_LIKE.match(toks[j + 1]) or j == len(toks) - 1):
                src = toks[-1] if toks[-1] in SOURCES else ""
                rows.append({"name": " ".join(toks[:j]), "id": toks[j], "version": toks[j + 1] if j + 1 < len(toks) else "", "source": src})
                break
    return rows


def _score(name, q):
    a, b = re.sub(r"[^a-z0-9+]", "", name.lower()), re.sub(r"[^a-z0-9+]", "", q.lower())
    if not b:
        return 9
    if a == b:
        return 0
    if a.startswith(b):
        return 1
    if b in a:
        return 2
    return 3


def pick(rows, q, limit=2):
    ranked = sorted(((_score(r["name"], q), 0 if r["source"] == "winget" else 1, r) for r in rows if ID_RE.match(r["id"])), key=lambda x: (x[0], x[1]))
    if not ranked or ranked[0][0] >= 3:
        return []
    best = ranked[0][0]
    return [r for s, _, r in ranked if s == best][:limit]


def winget_search(q, installed=False):
    wg = winget_path()
    if not wg:
        return None, "winget is not installed"
    if installed:
        argv = [wg, "list", "--name", q, "--accept-source-agreements", "--disable-interactivity"]
    else:
        argv = [wg, "search", "--name", q, "--accept-source-agreements", "--disable-interactivity"]
    rc, out = run_cmd(argv, timeout=90)
    rows = parse_winget_table(out)
    if not rows and not installed:                              # --name is exact-ish; a plain query catches more
        rc2, out2 = run_cmd([wg, "search", q, "--accept-source-agreements", "--disable-interactivity"], timeout=90)
        rows = parse_winget_table(out2)
        out = out2 if rows or rc2 != 0 else out
    return rows, out


def _fmt_c(c):
    return f"{c['name']} ({c['id']}{', ' + c['source'] if c.get('source') else ''})"


# ------------------------------------------------------------------ planning: returns {"text","confirm"?} (the caller adds engine/route fields)
def plan_app(op, name):
    why = guard.screen(name)
    if why:
        return {"text": guard.refusal(why), "via": "guard"}
    q = ALIASES.get(name, name)
    pk = platform_key()
    if op == "update_all":
        return _plan_update_all(pk)
    if pk == "win":
        return _plan_win(op, name, q)
    if pk == "mac":
        return _plan_mac(op, name, q)
    return _plan_linux(op, name, q)


def _plan_win(op, name, q):
    from . import pcmanage
    wg = winget_path()
    verb = {"install": "Install", "uninstall": "Uninstall", "update": "Update"}[op]
    if not wg:
        if op != "install":
            return {"text": f"I can't {op} apps yet because winget (Windows' app installer) is missing on this PC. Say \"install {name}\" and I'll offer to set winget up first, or use Settings > Apps."}
        extra = ""
        if q in VENDOR:
            extra = f"\nIf that fails, I can fall back to the official {q} installer from its vendor's site (also with your OK)."
        summary = (f"winget (App Installer) is not on this PC, so I can't install {q} yet.\n\nPlan, in order:\n"
                   "1. Download Microsoft's App Installer from https://aka.ms/getwinget plus its two required parts (VCLibs and UI.Xaml 2.8 from Microsoft). About 200 MB; resumes if it stops.\n"
                   "2. Install them with Add-AppxPackage (current user).\n"
                   f"3. Then look up \"{q}\" and ask you to approve the exact package." + extra)
        return {"text": f"To {op} **{q}** I first need winget, which isn't on this PC (common on a China-ROM Windows). I can install it from Microsoft's official links.\n\n{summary}\n\nUse Approve or Deny below. Nothing has been run.",
                "confirm": pcmanage.pend("pc_bootstrap_winget", {"then": {"op": op, "name": name}}, "install winget from Microsoft", summary)}
    rows, out = winget_search(q, installed=(op != "install"))
    if rows is None:
        return {"text": "winget isn't available: " + out}
    cands = pick(rows, q)
    if not cands:
        if op == "install" and q in VENDOR:
            return plan_vendor(q, f"winget couldn't find \"{q}\" (or its source is unreachable from here).")
        if op == "install":
            tip = out.strip().splitlines()[-1][:160] if out.strip() else ""
            return {"text": f"winget found no package called \"{name}\"." + (f" (winget said: {tip})" if tip else "") +
                    " Check the spelling, or give me the publisher's name (for example \"install Zoom\"). I only install from winget/the Microsoft Store or a vendor's official site, never mirrors."}
        return {"text": f"I can't find an installed app matching \"{name}\"."}
    flags = ["--accept-source-agreements", "--disable-interactivity"] + (["--accept-package-agreements"] if op != "uninstall" else [])
    cmd = " ".join(["winget", op if op != "update" else "upgrade", "--id", cands[0]["id"], "--exact"] + (["--source", cands[0]["source"]] if cands[0].get("source") else []) + flags + ["--silent"])
    summary = f"{verb} {_fmt_c(cands[0])}\nCommand: {cmd}" + (f"\nIf that fails I'll try: {_fmt_c(cands[1])}" if len(cands) > 1 else "")
    return {"text": f"Found **{cands[0]['name']}** (id {cands[0]['id']}, source {cands[0].get('source') or 'winget'}). {verb} it with winget in silent mode? It needs your OK.\n\nUse Approve or Deny below. Nothing has been run.",
            "confirm": pcmanage.pend("pc_app", {"op": op, "name": name, "cands": cands[:2]}, f"{op} an app with winget", summary)}


def _plan_update_all(pk):
    from . import pcmanage
    if pk != "win":
        return {"text": "To update everything use your package manager (brew upgrade / sudo apt upgrade). Tell me which app and I'll update just that one."}
    wg = winget_path()
    if not wg:
        return {"text": "winget is missing, so I can't update apps in bulk. Say \"install winget\" and I'll set it up."}
    rc, out = run_cmd([wg, "upgrade", "--accept-source-agreements", "--disable-interactivity"], timeout=120)
    rows = parse_winget_table(out)
    if not rows:
        return {"text": "Every app winget manages is up to date (or winget's sources couldn't be reached). Nothing to update."}
    lst = "\n".join("- " + r["name"] + " " + r["version"] for r in rows[:25])
    summary = f"winget upgrade --all --silent --accept-package-agreements --accept-source-agreements\n{len(rows)} app(s):\n{lst}"
    return {"text": f"{len(rows)} app(s) have updates:\n{lst}\n\nUpdate them all in silent mode? It needs your OK.\n\nUse Approve or Deny below. Nothing has been run.",
            "confirm": pcmanage.pend("pc_app", {"op": "update_all", "name": "", "cands": []}, "update all apps with winget", summary)}


def _plan_mac(op, name, q):
    from . import pcmanage
    if not shutil.which("brew"):
        return {"text": "Homebrew isn't installed on this Mac. Install it from https://brew.sh (the official one-liner), then ask me again."}
    token = re.sub(r"[^a-z0-9\-]", "-", q.lower()).strip("-")
    if op == "install":
        rc, out = run_cmd(["brew", "search", "--casks", token], timeout=60)
        names = [x.strip() for x in out.splitlines() if x.strip() and not x.startswith("=") and "No " not in x]
        exact = [x for x in names if x == token] or names[:1]
        if not exact:
            rc, out = run_cmd(["brew", "search", "--formulae", token], timeout=60)
            exact = [x.strip() for x in out.splitlines() if x.strip() == token]
        if not exact:
            return {"text": f"Homebrew has no package called \"{name}\"."}
        pkg = exact[0]
    else:
        pkg = token
    if not ID_RE.match(pkg):
        return {"text": "That package name looks unusual, so I won't run it."}
    cmd = f"brew {'install --cask' if op == 'install' else ('uninstall' if op == 'uninstall' else 'upgrade')} {pkg}"
    return {"text": f"I'll run: {cmd}\nIt needs your OK.\n\nUse Approve or Deny below. Nothing has been run.",
            "confirm": pcmanage.pend("pc_app", {"op": op, "name": name, "cands": [{"id": pkg, "name": pkg, "source": "brew"}]}, f"{op} an app with Homebrew", cmd)}


def _plan_linux(op, name, q):
    from . import pcmanage
    token = re.sub(r"[^a-z0-9.+\-]", "-", q.lower()).strip("-")
    if shutil.which("flatpak") and op == "install":
        rc, out = run_cmd(["flatpak", "search", "--columns=application,name", token], timeout=60)
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2 and _score(parts[1], q) <= 1 and ID_RE.match(parts[0].strip()):
                c = {"id": parts[0].strip(), "name": parts[1].strip(), "source": "flatpak"}
                cmd = f"flatpak install -y flathub {c['id']}"
                return {"text": f"Found **{c['name']}** on Flathub ({c['id']}). I'll run: {cmd}\nIt needs your OK.\n\nUse Approve or Deny below. Nothing has been run.",
                        "confirm": pcmanage.pend("pc_app", {"op": op, "name": name, "cands": [c]}, "install an app with flatpak", cmd)}
    if shutil.which("apt-get"):
        pkg = token
        if op == "install":
            rc, out = run_cmd(["apt-cache", "show", "--no-all-versions", token], timeout=30)
            if rc != 0 or "Package:" not in out:
                return {"text": f"apt has no package called \"{token}\"."}
        if not ID_RE.match(pkg):
            return {"text": "That package name looks unusual, so I won't run it."}
        verb = {"install": "install", "uninstall": "remove", "update": "install --only-upgrade"}[op]
        cmd = f"sudo -n apt-get {verb} -y {pkg}"
        return {"text": f"I'll run: {cmd}\nIt needs your OK (and passwordless sudo; otherwise I'll give you the command to run yourself).\n\nUse Approve or Deny below. Nothing has been run.",
                "confirm": pcmanage.pend("pc_app", {"op": op, "name": name, "cands": [{"id": pkg, "name": pkg, "source": "apt"}]}, f"{op} an app with apt", cmd)}
    return {"text": "I couldn't find flatpak or apt on this machine, so I don't know how to install apps here."}


def plan_vendor(q, lead=""):
    from . import pcmanage
    url, hosts = VENDOR[q]
    host = "videolan.org (official download page)" if url == "vlc-latest" else urllib.parse.urlparse(url).hostname
    summary = (f"Download the official {q} installer from {host}, check its Microsoft Authenticode signature is valid, "
               "then run it (its normal installer window will open; some need you to click Next).\nOnly this vendor's own domain is allowed.")
    return {"text": f"{lead} I can use the official {q} installer from {host} instead. {summary}\n\nUse Approve or Deny below. Nothing has been run.".strip(),
            "confirm": pcmanage.pend("pc_vendor", {"q": q}, f"download and run the official {q} installer", summary)}


# ------------------------------------------------------------------ downloads (resumable, official hosts only)
def host_ok(url, hosts):
    h = (urllib.parse.urlparse(url).hostname or "").lower()
    return any(h == s or h.endswith("." + s) for s in hosts)


def download(url, dst, hosts, log=None):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    part = dst + ".part"
    for attempt in range(6):
        have = os.path.getsize(part) if os.path.exists(part) else 0
        req = urllib.request.Request(url, headers={"User-Agent": "AIOHub/2.10", **({"Range": f"bytes={have}-"} if have else {})})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                if not host_ok(r.geturl(), hosts):
                    raise PermissionError("the download redirected to a host that is not the vendor's: " + (urllib.parse.urlparse(r.geturl()).hostname or "?"))
                if have and r.status != 206:
                    have = 0
                with open(part, "ab" if have else "wb") as f:
                    while True:
                        ch = r.read(1 << 20)
                        if not ch:
                            break
                        f.write(ch)
            os.replace(part, dst)
            return dst
        except PermissionError:
            if os.path.exists(part):
                os.remove(part)
            raise
        except Exception as e:
            if log:
                log(f"retry {attempt + 1} ({type(e).__name__})")
            time.sleep(1.5)
    raise RuntimeError("download failed: " + url)


def downloads_dir(*parts):
    d = os.path.join(config.root(), "downloads", *parts)
    os.makedirs(d, exist_ok=True)
    return d


# ------------------------------------------------------------------ execution (called from engines.execute_pending after the user clicked Approve)
def _ok(text, **k):
    return {"ok": True, "text": text, **k}


def _bad(text, **k):
    return {"ok": False, "text": text, **k}


def _tail(out, n=900):
    lines = [l.strip() for l in (out or "").replace("\r", "\n").split("\n") if l.strip() and not re.fullmatch(r"[\s\-\\|/█▒░.0-9%KMGB/]+", l.strip())]
    return "\n".join(lines[-12:])[-n:]


WINGET_OK = {0, -1978335189, -1978335135}      # success, "no newer version" (0x8A15002B), "already installed" (0x8A150061)


def exec_app(a):
    op, cands = a["op"], a.get("cands") or []
    pk = platform_key()
    if pk == "win":
        wg = winget_path()
        if not wg:
            return _bad("winget disappeared; nothing was run.")
        if op == "update_all":
            rc, out = run_cmd([wg, "upgrade", "--all", "--silent", "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"], timeout=3600, change=True)
            return (_ok if rc == 0 else _bad)(("Updated what could be updated.\n" if rc == 0 else f"winget finished with code {rc}.\n") + _tail(out))
        last, rc = "", None
        for c in cands:
            if not ID_RE.match(c.get("id", "")):
                continue
            argv = [wg, "install" if op == "install" else ("uninstall" if op == "uninstall" else "upgrade"), "--id", c["id"], "--exact", "--silent", "--accept-source-agreements", "--disable-interactivity"]
            if op != "uninstall":
                argv.append("--accept-package-agreements")
            if c.get("source") in SOURCES:
                argv += ["--source", c["source"]]
            rc, out = run_cmd(argv, timeout=3600, change=True)
            last = out
            if rc in WINGET_OK:
                done = {"install": "Installed", "uninstall": "Uninstalled", "update": "Updated"}[op]
                note = "" if rc == 0 else " (it was already " + ("installed" if op == "install" else "up to date") + ")"
                return _ok(f"{done} {c['name']}{note}.\n" + _tail(out, 500))
        q = ALIASES.get(a.get("name", ""), a.get("name", ""))
        if op == "install" and q in VENDOR:
            res = plan_vendor(q, f"winget could not install it (exit code {rc}).")
            return _bad("winget could not install it.\n" + _tail(last, 500) + "\n\n" + res["text"], confirm=res.get("confirm"))
        return _bad("winget could not finish.\n" + _tail(last, 700))
    if pk == "mac":
        c = cands[0]
        argv = ["brew", "install", "--cask", c["id"]] if op == "install" else (["brew", "uninstall", c["id"]] if op == "uninstall" else ["brew", "upgrade", c["id"]])
        rc, out = run_cmd(argv, timeout=3600, change=True)
        return (_ok if rc == 0 else _bad)(("Done.\n" if rc == 0 else f"brew failed (code {rc}).\n") + _tail(out))
    c = cands[0]
    if c["source"] == "flatpak":
        argv = ["flatpak", "install", "-y", "flathub", c["id"]]
    else:
        argv = ["sudo", "-n", "apt-get"] + {"install": ["install", "-y"], "uninstall": ["remove", "-y"], "update": ["install", "--only-upgrade", "-y"]}[op] + [c["id"]]
    rc, out = run_cmd(argv, timeout=3600)
    if rc != 0 and c["source"] != "flatpak" and ("password" in out.lower() or "sudo" in out.lower()):
        return _bad("Linux needs your sudo password for this, which I can't type. Run it yourself in a terminal:\n  sudo " + " ".join(argv[2:]))
    return (_ok if rc == 0 else _bad)(("Done.\n" if rc == 0 else f"failed (code {rc}).\n") + _tail(out))


def exec_bootstrap(a):
    import platform as _pf
    if not IS_WIN:
        return _bad("winget only exists on Windows.")
    if (os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE") or _pf.machine()).upper() not in ("AMD64", "X86_64"):
        return _bad("This setup step supports 64-bit (x64) Windows only.")
    d = downloads_dir("winget")
    paths = {}
    try:
        for fn, url in WINGET_DEPS + (WINGET_BUNDLE,):
            dst = os.path.join(d, fn)
            if not (os.path.exists(dst) and os.path.getsize(dst) > 100000):
                download(url, dst, MS_HOSTS)
            paths[fn] = dst
    except Exception as e:
        return _bootstrap_failed(a, f"Couldn't download Microsoft's App Installer: {type(e).__name__}: {str(e)[:200]}. The partial download is kept, so asking again resumes it. "
                                    "If your network blocks aka.ms or github.com, try a phone hotspot.")
    script = ("$deps=@($env:AIO_ARG_D1,$env:AIO_ARG_D2);try{Add-AppxPackage -Path $env:AIO_ARG_BUNDLE -DependencyPath $deps -ErrorAction Stop;'DONE'}"
              "catch{'ERR: '+$_.Exception.Message}")
    rc, out = ps(script, timeout=900, change=True, d1=paths[WINGET_DEPS[0][0]], d2=paths[WINGET_DEPS[1][0]], bundle=paths[WINGET_BUNDLE[0]])
    if "ERR:" in out or not winget_path():
        low = out.lower()
        hint = " Try again after Windows finishes any pending updates." if "in use" in low or "0x80073d02" in low else ""
        return _bootstrap_failed(a, "winget could not be installed: " + _tail(out, 400) + hint)
    rc, ver = run_cmd([winget_path(), "--version"], timeout=30)
    t = a.get("then") or {}
    res = _ok(f"winget {ver.strip()[:20]} is installed.")
    if t.get("op") in ("install", "uninstall", "update"):
        nxt = plan_app(t["op"], t["name"])
        res["text"] += "\n\n" + nxt["text"]
        if nxt.get("confirm"):
            res["confirm"] = nxt["confirm"]
    return res


def _bootstrap_failed(a, msg):
    res = _bad(msg)
    t = a.get("then") or {}
    q = ALIASES.get(t.get("name", ""), t.get("name", ""))
    if t.get("op") == "install" and q in VENDOR:
        v = plan_vendor(q, "winget setup failed, so")
        res["text"] += "\n\n" + v["text"]
        res["confirm"] = v.get("confirm")
    return res


def _vlc_url():
    try:
        req = urllib.request.Request("https://get.videolan.org/vlc/last/win64/", headers={"User-Agent": "AIOHub/2.10"})
        with urllib.request.urlopen(req, timeout=30) as r:
            html = r.read().decode("utf-8", "replace")
        m = re.search(r'href="(vlc-[\d.]+-win64\.exe)"', html)
        return "https://get.videolan.org/vlc/last/win64/" + m.group(1) if m else None
    except Exception:
        return None


def exec_vendor(a):
    q = a.get("q")
    if q not in VENDOR or not IS_WIN:
        return _bad("No official installer is known for that on this system.")
    url, hosts = VENDOR[q]
    if url == "vlc-latest":
        url = _vlc_url()
        if not url:
            return _bad("Couldn't read VideoLAN's download listing. Try again later.")
    fn = re.sub(r"[^A-Za-z0-9.]+", "-", q) + "-setup.exe"
    dst = os.path.join(downloads_dir("vendor"), fn)
    try:
        download(url, dst, hosts)
    except Exception as e:
        return _bad(f"Couldn't download the official installer: {type(e).__name__}: {str(e)[:200]}. Asking again resumes it.")
    rc, out = ps("$s=Get-AuthenticodeSignature -LiteralPath $env:AIO_ARG_P;'STATUS='+$s.Status;if($s.SignerCertificate){'SIGNER='+$s.SignerCertificate.Subject}", timeout=60, p=dst)
    if "STATUS=Valid" not in out:
        try:
            os.remove(dst)
        except OSError:
            pass
        return _bad("The downloaded file's digital signature is not valid, so I deleted it and did NOT run it. " + _tail(out, 200))
    signer = (re.search(r"SIGNER=(.*)", out) or [None, ""])[1][:120]
    rc, out = ps("$p=Start-Process -FilePath $env:AIO_ARG_P -Wait -PassThru;'EXIT='+$p.ExitCode", timeout=1800, change=True, p=dst)
    return _ok(f"The official {q} installer (signed: {signer}) finished. {_tail(out, 120)}\nIf a window asked you to click Next or Install, make sure you completed it.")


# ------------------------------------------------------------------ add-ons
def addon_offer(cfg, names, retry_task=None, lead=""):
    """Return {"text","confirm"} offering to install the add-on(s) (resumable download through the download manager), or a plain note."""
    from . import addons, pcmanage
    ram = None
    try:
        from . import detect
        ram = detect.ram_gib()
    except Exception:
        pass
    sz = addons.sizes(ram=ram)
    todo = []
    for n in names:
        if n not in addons.CATALOG:
            return {"text": f"I don't know an add-on called \"{n}\". Available: {', '.join(addons.CATALOG)}."}
        e = addons.ENGINE_FOR.get(n)
        on = bool(cfg["thinking"].get("light_installed")) if n == "light" else bool(e and config.addon_enabled(cfg, e))
        if not on:
            todo.append(n)
    if not todo:
        return {"text": "That add-on is already installed: " + ", ".join(names) + "."}
    gb = round(sum(sz[n] for n in todo), 1)
    desc = "\n".join(f"- {n}: {addons.CATALOG[n][0]} (~{sz[n]:.1f} GB)" for n in todo)
    summary = f"Download and enable: {', '.join(todo)} (about {gb} GB, resumable).\n{desc}"
    text = (lead + "\n\n" if lead else "") + f"This needs the **{', '.join(todo)}** add-on, which isn't installed yet. It's about {gb} GB. The download is resumable and runs in the background (watch it in Downloads).\n\n{desc}\n\nUse Approve or Deny below. Nothing has been downloaded."
    return {"text": text, "confirm": pcmanage.pend("pc_addon", {"names": todo, "gb": gb, "retry": (retry_task or "")[:300]}, "install an add-on", summary)}


def exec_addon(a):
    from . import downloads
    names = [n for n in a.get("names", [])]
    downloads.install_addons(names, float(a.get("gb") or 0))
    retry = a.get("retry")
    return _ok(f"Started downloading the {', '.join(names)} add-on (about {a.get('gb')} GB). It resumes if it stops. Watch progress in the Downloads panel; "
               "when it says done, refresh this page" + (" and send your request again." if retry else " and its chip will light up."))
