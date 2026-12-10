"""Browser agent backend: a real Chromium driven by Playwright (portable: browsers live in AIO_ROOT/runtime/browsers, the persistent
profile in AIO_ROOT/data/browser-profile, downloads in data/downloads). The model never sees pixels by default: it gets a compact
text snapshot of the page (title, URL, numbered interactive elements, visible text), so a small local 8B/4B model can drive it.
Screenshots can be described by the vision engine when needed. Risky clicks (pay/buy/send/post/delete...) ask the user first.
All Playwright calls run on ONE worker thread (the sync API is not thread-safe)."""
import base64, json, os, queue, re, sys, threading, time, concurrent.futures as cf
from . import activity, config

_W = {"thread": None, "q": None, "ctx": None, "pw": None, "page": None, "headless": None, "cdp": None, "shots": 0}
_LOCK = threading.Lock()
RISKY = re.compile(r"\b(pay( now)?|purchase|buy( now)?|place (your )?order|complete (order|purchase)|confirm (order|payment|purchase)|checkout|"
                   r"submit (payment|order)|send( message| email| it)?|post( now)?|publish|tweet|reply|delete( account| forever)?|"
                   r"remove account|transfer|withdraw|subscribe|donate|book now|reserve now|sign the|submit application)\b", re.I)
CARD_FIELD = re.compile(r"(card|cc-?num|cvv|cvc|security.?code|iban|routing|account.?number|expir)", re.I)
SNAP_JS = r"""
() => {
  const vis = e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 3 && r.height > 3 && s.visibility !== 'hidden' && s.display !== 'none' && r.bottom > -50 && r.top < innerHeight + 900; };
  document.querySelectorAll('[data-aio-ref]').forEach(e => e.removeAttribute('data-aio-ref'));
  const sel = 'a[href],button,input:not([type=hidden]),select,textarea,[role=button],[role=link],[role=tab],[role=menuitem],[onclick],summary';
  const out = []; let n = 0;
  for (const e of document.querySelectorAll(sel)) {
    if (!vis(e) || n >= 70) continue;
    n++; e.setAttribute('data-aio-ref', n);
    const tag = e.tagName.toLowerCase(); const type = e.getAttribute('type') || '';
    let label = (e.innerText || e.value || e.getAttribute('aria-label') || e.getAttribute('placeholder') || e.getAttribute('title') || e.getAttribute('alt') || e.getAttribute('name') || '').trim().replace(/\s+/g, ' ').slice(0, 80);
    const extra = tag === 'a' ? ' -> ' + (e.getAttribute('href') || '').slice(0, 70) : (tag === 'input' || tag === 'textarea') ? ' value="' + (e.type === 'password' ? '***' : (e.value || '').slice(0, 40)) + '"' : '';
    out.push({ref: n, tag: tag + (type ? '(' + type + ')' : ''), label, extra, name: (e.getAttribute('name') || '') + ' ' + (e.getAttribute('autocomplete') || '') + ' ' + (e.id || '')});
  }
  const text = (document.body ? document.body.innerText : '').replace(/\n{3,}/g, '\n\n').slice(0, 6000);
  return {title: document.title, url: location.href, scrollY: Math.round(scrollY), height: document.documentElement.scrollHeight, view: innerHeight, items: out, text};
}
"""


class BrowserError(Exception):
    pass


class NeedsConfirmBrowser(Exception):
    def __init__(self, reason, action, args):
        super().__init__(reason)
        self.reason, self.action, self.args = reason, action, args


def _pylibs():
    p = os.path.join(config.root(), "runtime", "pylibs")
    if os.path.isdir(p) and p not in sys.path:
        sys.path.insert(0, p)


def browsers_dir():
    return os.path.join(config.root(), "runtime", "browsers")


def profile_dir():
    d = os.path.join(config.root(), "data", "browser-profile")
    os.makedirs(d, exist_ok=True)
    return d


def downloads_dir():
    d = os.path.join(config.root(), "data", "downloads")
    os.makedirs(d, exist_ok=True)
    return d


def available():
    """(ok, detail). Needs the playwright package and either the bundled Chromium or an installed Chrome/Edge."""
    _pylibs()
    import importlib.util
    if importlib.util.find_spec("playwright") is None:
        return False, "playwright package not installed (aio-hub addons install browser)"
    if os.path.isdir(browsers_dir()) and any(d.startswith("chromium") for d in os.listdir(browsers_dir())):
        return True, "bundled Chromium"
    for p in ("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser", "/Applications/Google Chrome.app",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
        if os.path.exists(p):
            return True, "system browser " + p
    return False, "Chromium not downloaded (aio-hub addons install browser)"


def _headless(cfg):
    want = cfg["engines"]["browser"].get("headless", False)
    if want:
        return True
    if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return True                      # no screen on this machine: fall back to headless (the Watch view still streams it)
    return False


# ------------------------------------------------------------------ worker thread
def _loop(q, ready):
    _pylibs()
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = browsers_dir()
    try:
        from playwright.sync_api import sync_playwright
        _W["pw"] = sync_playwright().start()
        ready.set_result(True)
    except Exception as e:
        ready.set_exception(e)
        return
    while True:
        try:
            job = q.get(timeout=0.05)
        except queue.Empty:
            if _W["cdp"] is not None and _W["page"] is not None:        # let CDP screencast frames flow while idle
                try:
                    _W["page"].wait_for_timeout(40)
                except Exception:
                    pass
            continue
        if job is None:
            break
        fn, fut = job
        try:
            fut.set_result(fn())
        except BaseException as e:           # noqa: BLE001
            fut.set_exception(e)
    try:
        if _W["ctx"]:
            _W["ctx"].close()
        _W["pw"].stop()
    except Exception:
        pass
    _W.update(ctx=None, pw=None, page=None, cdp=None)


def _call(fn, timeout=90):
    with _LOCK:
        if _W["thread"] is None or not _W["thread"].is_alive():
            _W["q"] = queue.Queue()
            ready = cf.Future()
            _W["thread"] = threading.Thread(target=_loop, args=(_W["q"], ready), daemon=True)
            _W["thread"].start()
            ready.result(timeout=60)
        fut = cf.Future()
        _W["q"].put((fn, fut))
    return fut.result(timeout=timeout)


def _ensure(cfg):
    """Runs on the worker thread: launch the persistent context once."""
    if _W["ctx"] is not None:
        try:
            _W["ctx"].pages
            return
        except Exception:
            _W["ctx"] = None
    bc = cfg["engines"]["browser"]
    hl = _headless(cfg)
    kw = dict(user_data_dir=profile_dir(), headless=hl, accept_downloads=True, downloads_path=downloads_dir(),
              viewport={"width": 1280, "height": 800}, args=["--disable-blink-features=AutomationControlled", "--no-default-browser-check"])
    pw = _W["pw"]
    try:
        _W["ctx"] = pw.chromium.launch_persistent_context(**kw)
    except Exception as e1:
        exe = None
        for p in ("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"):
            if os.path.exists(p):
                exe = p
                break
        try:
            if exe:
                _W["ctx"] = pw.chromium.launch_persistent_context(executable_path=exe, **kw)
            else:
                _W["ctx"] = pw.chromium.launch_persistent_context(channel="chrome", **kw)
        except Exception:
            raise BrowserError("could not start a browser: " + str(e1)[:200]) from None
    _W["headless"] = hl
    _W["ctx"].set_default_timeout(int(bc.get("timeout_ms", 20000)))
    pages = _W["ctx"].pages
    _W["page"] = pages[0] if pages else _W["ctx"].new_page()
    _attach(_W["page"])


def _attach(page):
    _W["page"] = page
    try:
        if _W["cdp"] is not None:
            try:
                _W["cdp"].detach()
            except Exception:
                pass
            _W["cdp"] = None
        if activity.WATCHERS[0] > 0:
            cdp = _W["ctx"].new_cdp_session(page)
            last = [0.0, 0]

            def on_frame(ev):
                now = time.time()
                try:
                    cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})
                except Exception:
                    pass
                if now - last[0] >= 0.5 and hash(ev["data"]) != last[1]:   # at most 2 frames/s, never the same frame twice
                    last[0], last[1] = now, hash(ev["data"])
                    activity.emit("frame", jpg=ev["data"], url=page.url[:200])
            cdp.on("Page.screencastFrame", on_frame)
            cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 50, "maxWidth": 960, "maxHeight": 600, "everyNthFrame": 2})
            _W["cdp"] = cdp
    except Exception:
        _W["cdp"] = None


def close():
    q = _W.get("q")
    if q is not None and _W["thread"] is not None and _W["thread"].is_alive():
        fut = cf.Future()
        q.put((lambda: None, fut))
        q.put(None)
        _W["thread"].join(timeout=8)
    _W.update(thread=None, ctx=None, page=None, cdp=None)


# ------------------------------------------------------------------ page snapshot + actions
def _snapshot(page, max_items=45, max_text=1800):
    s = page.evaluate(SNAP_JS)
    s["items"] = s["items"][:max_items]
    s["text"] = s["text"][:max_text]
    return s


def format_snapshot(s, tabs=None):
    lines = [f"URL: {s['url']}", f"TITLE: {s['title']}", f"SCROLL: {s['scrollY']}/{s['height']} (viewport {s['view']})"]
    if tabs and len(tabs) > 1:
        lines.append("TABS: " + " | ".join(f"{'*' if t['active'] else ''}{i}:{t['title'][:30]}" for i, t in enumerate(tabs)))
    lines.append("ELEMENTS (use the number as ref):")
    for it in s["items"]:
        lines.append(f"[{it['ref']}] {it['tag']} \"{it['label']}\"{it['extra']}")
    lines.append("PAGE TEXT:\n" + s["text"])
    return "\n".join(lines)


def _tabs():
    out = []
    for p in _W["ctx"].pages:
        try:
            out.append({"title": p.title() or p.url, "url": p.url, "active": p is _W["page"]})
        except Exception:
            pass
    return out


def _shot(tag="shot", quality=45):
    """Screenshot of the current page, saved next to the run's log (for replay) and pushed to the Watch view."""
    page = _W["page"]
    jpg = page.screenshot(type="jpeg", quality=quality, full_page=False)
    rid = activity.CUR["run"] or "adhoc"
    d = os.path.join(activity.log_dir(), rid)
    os.makedirs(d, exist_ok=True)
    _W["shots"] += 1
    name = f"{_W['shots']:03d}-{tag}.jpg"
    with open(os.path.join(d, name), "wb") as f:
        f.write(jpg)
    activity.emit("shot", file=f"{rid}/{name}", url=page.url[:200])
    activity.emit("frame", jpg=base64.b64encode(jpg).decode(), url=page.url[:200])
    return jpg


def _risky_element(page, ref):
    try:
        info = page.evaluate("""r => { const e = document.querySelector('[data-aio-ref="'+r+'"]'); if (!e) return null;
            return {text: (e.innerText||e.value||e.getAttribute('aria-label')||'').trim().slice(0,100), type: e.getAttribute('type')||'', tag: e.tagName.toLowerCase(),
                    name: (e.getAttribute('name')||'')+' '+(e.getAttribute('autocomplete')||'')+' '+(e.id||''), inForm: !!e.closest('form'),
                    formText: e.closest('form') ? e.closest('form').innerText.slice(0,300) : ''} }""", ref)
    except Exception:
        return None
    return info


def act(cfg, action, args, approved=False):
    """Execute one browser action on the worker thread. Returns an observation string (snapshot text or result)."""
    activity.checkpoint()
    short = {k: activity.trim(v, 200) for k, v in (args or {}).items()}
    activity.emit("browser_action", action=action, args=short)

    def job():
        _ensure(cfg)
        page = _W["page"]
        a = args or {}
        note = ""
        if action == "goto":
            url = a.get("url", "")
            if not re.match(r"^https?://", url):
                url = "https://" + url
            page.goto(url, wait_until="domcontentloaded")
            try:
                page.wait_for_load_state("load", timeout=6000)
            except Exception:
                pass
        elif action == "search":
            from urllib.parse import quote_plus
            page.goto("https://duckduckgo.com/?q=" + quote_plus(a.get("query", "")) + "&ia=web", wait_until="domcontentloaded")
            try:
                page.wait_for_selector("article, [data-testid=result]", timeout=8000)
            except Exception:
                pass
        elif action in ("click", "type"):
            ref = int(a.get("ref"))
            loc = page.locator(f'[data-aio-ref="{ref}"]').first
            if loc.count() == 0:
                raise BrowserError(f"no element [{ref}] on this page; read the page again")
            info = _risky_element(page, ref) or {}
            if not approved:
                hay = f"{info.get('text', '')} {info.get('formText', '')[:150]}"
                if action == "type" and CARD_FIELD.search(info.get("name", "") + " " + str(a.get("text", ""))[:0]):
                    raise NeedsConfirmBrowser("typing into a payment/card field", action, a)
                if action == "click" and (RISKY.search(info.get("text", "")) or (info.get("type") == "submit" and RISKY.search(hay))):
                    raise NeedsConfirmBrowser(f"this looks like a purchase / payment / send / post action: \"{info.get('text', '')}\"", action, a)
                if action == "type" and a.get("submit") and RISKY.search(info.get("formText", "")[:200]) and info.get("inForm"):
                    raise NeedsConfirmBrowser("submitting a form that looks like a purchase / send / post", action, a)
            if action == "click":
                with page.context.expect_page(timeout=1500) as pi:
                    try:
                        loc.click(timeout=8000)
                    except Exception:
                        loc.click(timeout=8000, force=True)
                try:
                    newp = pi.value
                    _attach(newp)
                    newp.wait_for_load_state("domcontentloaded", timeout=8000)
                    note = "(opened in a new tab)"
                except Exception:
                    pass
            else:
                loc.fill(str(a.get("text", "")))
                if a.get("submit"):
                    loc.press("Enter")
            try:
                page.wait_for_load_state("domcontentloaded", timeout=4000)
            except Exception:
                pass
            page.wait_for_timeout(500)
        elif action == "scroll":
            page.mouse.wheel(0, 700 if a.get("direction", "down") != "up" else -700)
            page.wait_for_timeout(350)
        elif action == "back":
            page.go_back(wait_until="domcontentloaded")
        elif action == "new_tab":
            p = _W["ctx"].new_page()
            _attach(p)
            if a.get("url"):
                u = a["url"] if re.match(r"^https?://", a["url"]) else "https://" + a["url"]
                p.goto(u, wait_until="domcontentloaded")
        elif action == "switch_tab":
            pages = _W["ctx"].pages
            i = int(a.get("index", 0))
            if not 0 <= i < len(pages):
                raise BrowserError("no such tab")
            pages[i].bring_to_front()
            _attach(pages[i])
        elif action == "close_tab":
            pages = _W["ctx"].pages
            if len(pages) > 1:
                _W["page"].close()
                _attach(_W["ctx"].pages[-1])
        elif action == "download":
            ref = int(a.get("ref"))
            with page.expect_download(timeout=20000) as di:
                page.locator(f'[data-aio-ref="{ref}"]').first.click()
            dl = di.value
            dest = os.path.join(downloads_dir(), re.sub(r"[^\w.\- ]", "_", dl.suggested_filename))
            dl.save_as(dest)
            activity.emit("file", op="download", path=dest)
            note = f"downloaded to {dest}"
        elif action == "find":
            q = str(a.get("text") or a.get("query") or "").strip()
            if not q:
                raise BrowserError("find needs the text to look for")
            body = page.evaluate("document.body ? document.body.innerText : ''") or ""
            hits, low, pos = [], body.lower(), 0
            while len(hits) < 5:
                i = low.find(q.lower(), pos)
                if i < 0:
                    break
                hits.append(re.sub(r"\s+", " ", body[max(0, i - 160): i + 260]))
                pos = i + 260
            note = (f"FOUND {len(hits)} match(es) for '{q}' in the whole page:\n" + "\n---\n".join(hits)) if hits else f"'{q}' not found on this page"
        elif action in ("read", "screenshot", "look"):
            pass
        else:
            raise BrowserError("unknown browser action " + str(action))
        page = _W["page"]
        jpg = _shot(action)
        snap = _snapshot(page)
        activity.emit("browser_page", url=snap["url"][:200], title=snap["title"][:120], items=len(snap["items"]))
        return {"snapshot": format_snapshot(snap, _tabs()), "note": note, "url": snap["url"], "title": snap["title"], "jpg": jpg if action in ("look", "screenshot") else None}
    try:
        return _call(job, timeout=int(cfg["engines"]["browser"].get("action_timeout_s", 90)))
    except NeedsConfirmBrowser:
        raise
    except activity.Stopped:
        raise
    except BrowserError:
        raise
    except Exception as e:
        raise BrowserError(f"{type(e).__name__}: {str(e)[:220]}") from None
