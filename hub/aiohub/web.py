"""Web access for the research engine: search (SearXNG, Brave, Tavily, DuckDuckGo HTML, Wikipedia fallback)
and page fetching with plain-text extraction. Only http(s) to public hosts."""
import html, ipaddress, json, os, re, socket, urllib.parse, urllib.request
from html.parser import HTMLParser

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def _open(url, data=None, headers=None, timeout=15):
    h = {"User-Agent": UA, "Accept-Language": "en"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h)
    return urllib.request.urlopen(req, timeout=timeout)


FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")
BOT_UA = "AIOHub/2.0 (+https://github.com/Jujuman081/allinone-ai)"


def _public(url):
    p = urllib.parse.urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        return False
    try:
        for info in socket.getaddrinfo(p.hostname, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip in FAKE_IP_NET:      # 198.18.0.0/15: "fake-IP" DNS used by proxy/VPN clients - real host behind it
                continue
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return os.environ.get("AIO_ALLOW_PRIVATE_FETCH") == "1"
    except (socket.gaierror, ValueError):
        return False
    return True


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "aside"}

    def __init__(self):
        super().__init__()
        self.out, self.skip, self.title, self._t = [], 0, "", False

    def handle_starttag(self, tag, a):
        if tag in self.SKIP:
            self.skip += 1
        if tag == "title":
            self._t = True
        if tag in ("p", "br", "li", "h1", "h2", "h3", "h4", "tr", "div"):
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag == "title":
            self._t = False

    def handle_data(self, d):
        if self._t:
            self.title += d
        elif not self.skip:
            self.out.append(d)


def fetch(url, limit=4000):
    if not _public(url):
        return {"url": url, "title": "", "text": "", "error": "blocked: not a public http(s) URL"}
    try:
        with _open(url) as r:
            ctype = r.headers.get("Content-Type", "")
            raw = r.read(1_500_000)
        enc = "utf-8"
        m = re.search(r"charset=([\w\-]+)", ctype)
        if m:
            enc = m.group(1)
        body = raw.decode(enc, "replace")
        if "html" not in ctype and not body.lstrip().startswith("<"):
            return {"url": url, "title": url, "text": body[:limit]}
        p = _Text()
        p.feed(body)
        text = re.sub(r"[ \t\r\f\v]+", " ", "".join(p.out))
        text = re.sub(r"\n\s*\n+", "\n", text).strip()
        return {"url": url, "title": p.title.strip()[:200], "text": text[:limit]}
    except Exception as e:
        return {"url": url, "title": "", "text": "", "error": f"{type(e).__name__}: {str(e)[:120]}"}


def _searxng(q, n):
    base = os.environ.get("AIO_SEARXNG_URL")
    if not base:
        return None
    with _open(base.rstrip("/") + "/search?format=json&q=" + urllib.parse.quote(q)) as r:
        res = json.load(r).get("results", [])
    return [{"title": x.get("title", ""), "url": x["url"], "snippet": x.get("content", "")} for x in res[:n]]


def _brave(q, n):
    key = os.environ.get("AIO_BRAVE_API_KEY")
    if not key:
        return None
    with _open("https://api.search.brave.com/res/v1/web/search?count=%d&q=%s" % (n, urllib.parse.quote(q)),
               headers={"X-Subscription-Token": key, "Accept": "application/json"}) as r:
        res = json.load(r).get("web", {}).get("results", [])
    return [{"title": x.get("title", ""), "url": x["url"], "snippet": re.sub("<.*?>", "", x.get("description", ""))} for x in res[:n]]


def _tavily(q, n):
    key = os.environ.get("AIO_TAVILY_API_KEY")
    if not key:
        return None
    data = json.dumps({"api_key": key, "query": q, "max_results": n}).encode()
    with _open("https://api.tavily.com/search", data=data, headers={"Content-Type": "application/json"}) as r:
        res = json.load(r).get("results", [])
    return [{"title": x.get("title", ""), "url": x["url"], "snippet": x.get("content", "")[:300]} for x in res[:n]]


def _ddg(q, n):
    with _open("https://html.duckduckgo.com/html/", data=urllib.parse.urlencode({"q": q}).encode()) as r:
        if r.status != 200:
            return None
        body = r.read().decode("utf-8", "replace")
    out = []
    for m in re.finditer(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</a>',
                         body, re.S):
        url = html.unescape(m.group(1))
        if "uddg=" in url:
            url = urllib.parse.unquote(urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("uddg", [url])[0])
        out.append({"title": html.unescape(re.sub("<.*?>", "", m.group(2))), "url": url,
                    "snippet": html.unescape(re.sub("<.*?>", "", m.group(3)))})
        if len(out) >= n:
            break
    return out or None


def _wikipedia(q, n):
    url = ("https://en.wikipedia.org/w/api.php?action=query&list=search&format=json&srlimit=%d&srsearch=%s"
           % (n, urllib.parse.quote(q)))
    with _open(url, headers={"User-Agent": BOT_UA}) as r:
        res = json.load(r).get("query", {}).get("search", [])
    return [{"title": x["title"], "url": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(x["title"].replace(" ", "_")),
             "snippet": html.unescape(re.sub("<.*?>", "", x.get("snippet", "")))} for x in res]


def search(q, n=5):
    """Try each backend in order; returns (results, backend_name)."""
    for name, fn in (("searxng", _searxng), ("brave", _brave), ("tavily", _tavily), ("duckduckgo", _ddg),
                     ("wikipedia", _wikipedia)):
        try:
            r = fn(q, n)
        except Exception:
            r = None
        if r:
            return r, name
    return [], "none"
