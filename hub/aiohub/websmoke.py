"""Quick self-check of a web app the Tools agent just built (v2.9.2).

After the agent finishes, every folder in the workspace that holds an index.html it wrote is opened in a headless browser
(the bundled Chromium through Playwright, when the browser add-on is installed). The checker loads the page and each hash route
in the navigation, clicks "Add to cart" buttons, opens the cart, and collects JavaScript errors, console errors and failed
requests. Without a browser it still runs node --check on the JavaScript. The problems are handed back to the model for ONE
fix round. Nothing is sent anywhere: the page is served from 127.0.0.1 only."""
import functools, http.server, os, re, shutil, socketserver, subprocess, threading

WEB_TASK = re.compile(r"\b(web ?site|web ?app|web ?page|site|shop|store|landing page|html|single[- ]page|spa|portfolio|dashboard)\b", re.I)


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def find_apps(workspace, written):
    """Folders (relative, '' = workspace root) that contain an index.html and at least one file the agent wrote."""
    apps = []
    for rel in sorted(set(os.path.dirname(w) for w in written)):
        d = os.path.join(workspace, rel)
        if os.path.isfile(os.path.join(d, "index.html")) and rel not in apps:
            apps.append(rel)
    if not apps and os.path.isfile(os.path.join(workspace, "index.html")) and written:
        apps.append("")
    return apps


def node_check(folder):
    out = []
    node = shutil.which("node")
    if not node:
        return out
    for f in sorted(os.listdir(folder)):
        if f.endswith((".js", ".mjs", ".cjs")):
            try:
                r = subprocess.run([node, "--check", os.path.join(folder, f)], capture_output=True, text=True, timeout=20)
            except Exception:
                continue
            if r.returncode:
                lines = [l for l in (r.stderr or "").splitlines() if l.strip()]
                msg = " | ".join(lines[:1] + [l for l in lines if "Error" in l][:1])[:300]
                out.append("SYNTAX ERROR in " + f + ": " + msg)
    return out


def browser_check(folder, timeout_ms=15000):
    """Returns (problems, note). problems is a list of strings; note says why the browser check was skipped."""
    try:
        from . import browser
        ok, why = browser.available()
        if not ok:
            return [], "browser check skipped: " + why
        browser._pylibs()
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", browser.browsers_dir())
        from playwright.sync_api import sync_playwright
    except Exception as e:
        return [], "browser check skipped: " + type(e).__name__
    problems = []
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=folder))
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d/" % port
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True)
            pg = b.new_page(viewport={"width": 1200, "height": 800})
            errs = []
            pg.on("pageerror", lambda e: errs.append("JavaScript error: " + str(e)[:200]))
            pg.on("console", lambda m: errs.append("console error: " + m.text[:200]) if m.type == "error" and "Failed to load resource" not in m.text else None)
            pg.on("response", lambda r: errs.append("failed request %d: %s" % (r.status, r.url.replace(base, "")[:80])) if r.status >= 400 and not r.url.endswith("favicon.ico") else None)

            def visit(h, label):
                errs.clear()
                try:
                    pg.goto(base + h, timeout=timeout_ms)
                    pg.wait_for_timeout(500)
                except Exception as e:
                    errs.append("page did not load: " + str(e)[:120])
                try:
                    empty = len((pg.inner_text("body") or "").strip()) < 3
                except Exception:
                    empty = False
                if empty:
                    errs.append("the page is blank")
                for e in dict.fromkeys(errs):
                    problems.append("[" + label + "] " + e)

            visit("", "home")
            try:
                hrefs = pg.eval_on_selector_all("a[href^='#']", "els=>[...new Set(els.map(e=>e.getAttribute('href')))]")
            except Exception:
                hrefs = []
            for h in [h for h in hrefs if h and h != "#" and not h.startswith("#/product/")][:6]:
                visit(h, "route " + h)
            try:
                pg.goto(base, timeout=timeout_ms); pg.wait_for_timeout(300)
                links = pg.eval_on_selector_all("a[href^='#/product/']", "els=>els.map(e=>e.getAttribute('href'))")
            except Exception:
                links = []
            if links:
                visit(links[0], "product detail")
            try:
                pg.goto(base, timeout=timeout_ms); pg.wait_for_timeout(300)
                btns = pg.get_by_role("button", name=re.compile("add to cart", re.I))
                n = min(btns.count(), 2)
                for i in range(n):
                    btns.nth(i).click(timeout=3000); pg.wait_for_timeout(200)
                if n:
                    cart = next((h for h in hrefs if "cart" in h.lower()), "#/cart")
                    before = len(problems)
                    visit(cart, "cart after adding items")
                    if len(problems) == before:
                        try:
                            if re.search(r"cart is empty|no items", pg.inner_text("body"), re.I):
                                problems.append("[cart after adding items] the cart says it is empty although items were added")
                        except Exception:
                            pass
            except Exception:
                pass
            b.close()
    except Exception as e:
        return problems, "browser check failed to run: " + type(e).__name__ + ": " + str(e)[:120]
    finally:
        srv.shutdown()
        srv.server_close()
    return list(dict.fromkeys(problems)), ""


def check(workspace, written):
    """Returns (problems, notes) for the web apps among the written files."""
    problems, notes = [], []
    for rel in find_apps(workspace, written):
        folder = os.path.join(workspace, rel)
        label = (rel or ".") + "/"
        for p in node_check(folder):
            problems.append(label + ": " + p)
        bp, note = browser_check(folder)
        if note:
            notes.append(note)
        problems += [label + ": " + p for p in bp]
    return problems, notes
