"""Forex agent backend: market data (Yahoo chart endpoint, Twelve Data / Alpha Vantage with optional free keys,
Frankfurter/ECB daily fallback), technical indicators, ATR-sized trade ideas, backtests, a local paper-trading account and an
optional OANDA *practice* connector.

Orders are never placed from this module: automated trading lives in trader.py behind explicit gating and hard risk limits.
Not financial advice; no profit is ever guaranteed."""
import json, math, os, re, secrets, threading, time, urllib.parse, urllib.request
from . import config, web

DISCLAIMER = ("Risk warning: this is educational analysis and paper-trading output, not financial advice. Forex and leveraged "
              "trading can lose more than you put in; past or back-tested results do not predict future results and no "
              "outcome is guaranteed. Never risk money you cannot afford to lose.")
CCY = ("USD EUR GBP JPY CHF AUD NZD CAD CNY NGN ZAR TRY MXN SEK NOK SGD HKD INR PLN").split()
MAJORS = ["EURUSD", "GBPUSD", "USDJPY", "USDCHF", "AUDUSD", "NZDUSD", "USDCAD", "EURGBP", "EURJPY", "GBPJPY"]
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
_CACHE = {}


class FXError(Exception):
    pass


# ------------------------------------------------------------------ helpers
def norm_pair(text):
    """'eur/usd', 'EUR USD', 'EURUSD=X' -> 'EURUSD' (None if not a pair)."""
    t = re.sub(r"[^A-Za-z]", "", (text or "").upper().replace("=X", ""))
    if len(t) == 6 and t[:3] in CCY and t[3:] in CCY and t[:3] != t[3:]:
        return t
    return None


def find_pair(text):
    for m in re.finditer(r"\b([A-Za-z]{3})\s*[/\-_ ]?\s*([A-Za-z]{3})\b", text or ""):
        p = norm_pair(m.group(1) + m.group(2))
        if p:
            return p
    return None


def pip_size(pair):
    return 0.01 if pair.endswith("JPY") else 0.0001


def _http(url, headers=None, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _cached(key, ttl, fn):
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    v = fn()
    _CACHE[key] = (time.time(), v)
    return v


def _keys():
    k = {}
    for p in (os.path.join(config.root(), "data", "config", "api.env"),):
        k.update(config._parse_env(p))
    for n in ("AIO_TWELVEDATA_API_KEY", "AIO_ALPHAVANTAGE_API_KEY", "AIO_OANDA_API_KEY", "AIO_OANDA_ACCOUNT_ID"):
        if os.environ.get(n):
            k[n] = os.environ[n]
    return {n: v for n, v in k.items() if v and "REPLACE_ME" not in v}


# ------------------------------------------------------------------ market data
YF_RANGE = {"1d": "2y", "1h": "730d", "30m": "30d", "15m": "30d", "5m": "7d"}


def _yahoo(pair, interval):
    d = _http(f"https://query1.finance.yahoo.com/v8/finance/chart/{pair}=X?interval={interval}&range={YF_RANGE.get(interval, '1y')}")
    res = d["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    out = []
    for i, t in enumerate(res.get("timestamp", [])):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c):
            continue
        out.append({"t": t, "o": o, "h": h, "l": l, "c": c})
    if len(out) < 30:
        raise FXError("yahoo returned too little data")
    return out


def _twelve(pair, interval):
    key = _keys().get("AIO_TWELVEDATA_API_KEY")
    if not key:
        raise FXError("no Twelve Data key")
    iv = {"1d": "1day", "1h": "1h", "30m": "30min", "15m": "15min", "5m": "5min"}.get(interval, "1day")
    d = _http(f"https://api.twelvedata.com/time_series?symbol={pair[:3]}/{pair[3:]}&interval={iv}&outputsize=500&apikey={key}")
    if "values" not in d:
        raise FXError("twelvedata: " + str(d.get("message", ""))[:100])
    out = []
    for v in reversed(d["values"]):
        ts = time.mktime(time.strptime(v["datetime"][:19], "%Y-%m-%d %H:%M:%S" if " " in v["datetime"] else "%Y-%m-%d")) \
            if " " in v["datetime"] else time.mktime(time.strptime(v["datetime"], "%Y-%m-%d"))
        out.append({"t": int(ts), "o": float(v["open"]), "h": float(v["high"]), "l": float(v["low"]), "c": float(v["close"])})
    return out


def _alpha(pair, interval):
    key = _keys().get("AIO_ALPHAVANTAGE_API_KEY")
    if not key or interval != "1d":
        raise FXError("no Alpha Vantage key (daily only)")
    d = _http(f"https://www.alphavantage.co/query?function=FX_DAILY&from_symbol={pair[:3]}&to_symbol={pair[3:]}&outputsize=full&apikey={key}")
    ts = d.get("Time Series FX (Daily)")
    if not ts:
        raise FXError("alphavantage: " + str(d.get("Note") or d.get("Information") or "no data")[:100])
    return [{"t": int(time.mktime(time.strptime(day, "%Y-%m-%d"))), "o": float(v["1. open"]), "h": float(v["2. high"]),
             "l": float(v["3. low"]), "c": float(v["4. close"])} for day, v in sorted(ts.items())][-600:]


def _frankfurter(pair, interval):
    if interval != "1d":
        raise FXError("frankfurter has daily data only")
    start = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 800 * 86400))
    d = _http(f"https://api.frankfurter.dev/v1/{start}..?base={pair[:3]}&symbols={pair[3:]}")
    out, prev = [], None
    for day, r in sorted(d["rates"].items()):
        c = float(r[pair[3:]])
        o = prev if prev is not None else c
        out.append({"t": int(time.mktime(time.strptime(day, "%Y-%m-%d"))), "o": o, "h": max(o, c), "l": min(o, c), "c": c})
        prev = c
    if len(out) < 30:
        raise FXError("frankfurter returned too little data")
    return out


def candles(pair, interval="1d", bars=250):
    """Returns (candles, source). Source order: Yahoo -> Twelve Data -> Alpha Vantage -> Frankfurter (ECB daily closes)."""
    pair = norm_pair(pair)
    if not pair:
        raise FXError("unknown currency pair")
    errs = []
    for name, fn in (("Yahoo Finance", _yahoo), ("Twelve Data", _twelve), ("Alpha Vantage", _alpha), ("Frankfurter/ECB", _frankfurter)):
        try:
            data = _cached((name, pair, interval), 60 if interval != "1d" else 300, lambda fn=fn: fn(pair, interval))
            return data[-bars:], name + (" (daily closes only; ATR approximated)" if name.startswith("Frank") else "")
        except Exception as e:
            errs.append(f"{name}: {str(e)[:60]}")
    raise FXError("no market data source reachable (" + "; ".join(errs) + ")")


def quote(pair):
    """Latest price + change. Uses recent daily candles (works for every source)."""
    pair = norm_pair(pair)
    cs, src = candles(pair, "1d", 10)
    last, prev = cs[-1], cs[-2]
    return {"pair": pair, "price": last["c"], "prev_close": prev["c"], "change": last["c"] - prev["c"],
            "change_pct": (last["c"] - prev["c"]) / prev["c"] * 100, "high": last["h"], "low": last["l"],
            "time": last["t"], "source": src, "pip": pip_size(pair)}


# ------------------------------------------------------------------ indicators (pure python)
def sma(v, n):
    out, s = [None] * len(v), 0.0
    for i, x in enumerate(v):
        s += x
        if i >= n:
            s -= v[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def ema(v, n):
    out, k, e = [None] * len(v), 2 / (n + 1), None
    for i, x in enumerate(v):
        if i == n - 1:
            e = sum(v[:n]) / n
        elif i >= n:
            e = x * k + e * (1 - k)
        if i >= n - 1:
            out[i] = e
    return out


def rsi(v, n=14):
    out = [None] * len(v)
    if len(v) <= n:
        return out
    gains = [max(v[i] - v[i - 1], 0) for i in range(1, len(v))]
    losses = [max(v[i - 1] - v[i], 0) for i in range(1, len(v))]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    out[n] = 100 - 100 / (1 + ag / al) if al else 100.0
    for i in range(n, len(gains)):
        ag, al = (ag * (n - 1) + gains[i]) / n, (al * (n - 1) + losses[i]) / n
        out[i + 1] = 100 - 100 / (1 + ag / al) if al else 100.0
    return out


def macd(v, fast=12, slow=26, sig=9):
    ef, es = ema(v, fast), ema(v, slow)
    line = [a - b if a is not None and b is not None else None for a, b in zip(ef, es)]
    vals = [x for x in line if x is not None]
    es_sig = ema(vals, sig)
    signal, j = [None] * len(v), 0
    for i, x in enumerate(line):
        if x is not None:
            signal[i] = es_sig[j]
            j += 1
    hist = [a - b if a is not None and b is not None else None for a, b in zip(line, signal)]
    return line, signal, hist


def bollinger(v, n=20, k=2.0):
    mid = sma(v, n)
    up, lo = [None] * len(v), [None] * len(v)
    for i in range(n - 1, len(v)):
        w = v[i - n + 1:i + 1]
        sd = math.sqrt(sum((x - mid[i]) ** 2 for x in w) / n)
        up[i], lo[i] = mid[i] + k * sd, mid[i] - k * sd
    return up, mid, lo


def atr(cs, n=14):
    tr = [cs[0]["h"] - cs[0]["l"]]
    for i in range(1, len(cs)):
        tr.append(max(cs[i]["h"] - cs[i]["l"], abs(cs[i]["h"] - cs[i - 1]["c"]), abs(cs[i]["l"] - cs[i - 1]["c"])))
    out, a = [None] * len(cs), None
    for i, x in enumerate(tr):
        if i == n - 1:
            a = sum(tr[:n]) / n
        elif i >= n:
            a = (a * (n - 1) + x) / n
        if i >= n - 1:
            out[i] = a
    return out


def levels(cs, lookback=120, wing=4, tol_atr=0.5):
    """Support/resistance from swing highs/lows, clustered within tol_atr * ATR. Returns (supports, resistances) nearest-first."""
    seg = cs[-lookback:]
    a = [x for x in atr(cs) if x][-1]
    price = cs[-1]["c"]
    pts = []
    for i in range(wing, len(seg) - wing):
        if seg[i]["h"] == max(x["h"] for x in seg[i - wing:i + wing + 1]):
            pts.append(seg[i]["h"])
        if seg[i]["l"] == min(x["l"] for x in seg[i - wing:i + wing + 1]):
            pts.append(seg[i]["l"])
    pts.sort()
    clusters = []
    for p in pts:
        if clusters and abs(p - clusters[-1][-1]) <= tol_atr * a:
            clusters[-1].append(p)
        else:
            clusters.append([p])
    lv = sorted(((sum(c) / len(c), len(c)) for c in clusters), key=lambda x: x[0])
    sup = sorted([l for l, n in lv if l < price], reverse=True)[:3]
    res = sorted([l for l, n in lv if l > price])[:3]
    return sup, res


def indicators(cs):
    closes = [c["c"] for c in cs]
    m, ms, mh = macd(closes)
    bu, bm, bl = bollinger(closes)
    at = atr(cs)
    last = lambda x: next((v for v in reversed(x) if v is not None), None)
    sup, res = levels(cs)
    return {"close": closes[-1], "sma20": last(sma(closes, 20)), "sma50": last(sma(closes, 50)), "sma200": last(sma(closes, 200)),
            "ema12": last(ema(closes, 12)), "ema20": last(ema(closes, 20)), "ema26": last(ema(closes, 26)),
            "ema50": last(ema(closes, 50)), "rsi14": last(rsi(closes)), "macd": last(m), "macd_signal": last(ms),
            "macd_hist": last(mh), "bb_upper": last(bu), "bb_mid": last(bm), "bb_lower": last(bl), "atr14": last(at),
            "support": sup, "resistance": res}


# ------------------------------------------------------------------ trade idea
def fmt(pair, x):
    return f"{x:.3f}" if pair.endswith("JPY") else f"{x:.5f}"


def _to_quote_ccy_rate(account_ccy, quote_ccy):
    if account_ccy == quote_ccy:
        return 1.0
    d = _cached(("fx", account_ccy, quote_ccy), 600, lambda: _http(f"https://api.frankfurter.dev/v1/latest?base={account_ccy}&symbols={quote_ccy}"))
    return float(d["rates"][quote_ccy])


def position_size(pair, balance, risk_pct, entry, stop, account_ccy="USD"):
    """Units/lots so that hitting the stop loses ~risk_pct of the balance (quote-currency P&L converted at today's rate)."""
    dist = abs(entry - stop)
    if dist <= 0:
        return {"units": 0, "lots": 0.0, "risk_amount": 0.0}
    risk_amount = balance * risk_pct / 100.0
    try:
        rate = _to_quote_ccy_rate(account_ccy, pair[3:])      # 1 account ccy = rate quote ccy
    except Exception:
        rate = 1.0 if account_ccy == pair[3:] else None
    if rate is None:
        return {"units": 0, "lots": 0.0, "risk_amount": risk_amount, "note": "could not convert account currency"}
    units = int(risk_amount * rate / dist)
    return {"units": units, "lots": round(units / 100000, 2), "risk_amount": round(risk_amount, 2)}


def trade_idea(pair, cs, ind, balance=10000.0, risk_pct=1.0, sl_atr=1.5, tp_atr=3.0, account_ccy="USD"):
    """Rule-based idea: trend + momentum score; SL/TP sized from ATR. Confidence is a heuristic 0-100, not a probability."""
    c, a = ind["close"], ind["atr14"]
    score, why = 0, []
    def vote(cond_long, cond_short, text_long, text_short, w=1):
        nonlocal score
        if cond_long:
            score += w; why.append("+ " + text_long)
        elif cond_short:
            score -= w; why.append("- " + text_short)
    vote(ind["ema20"] > ind["ema50"], ind["ema20"] < ind["ema50"], "EMA20 above EMA50 (uptrend)", "EMA20 below EMA50 (downtrend)", 2)
    if ind["sma200"]:
        vote(c > ind["sma200"], c < ind["sma200"], "price above SMA200", "price below SMA200")
    vote(ind["macd_hist"] > 0, ind["macd_hist"] < 0, "MACD histogram positive", "MACD histogram negative")
    r = ind["rsi14"]
    vote(55 < r < 70, 30 < r < 45, f"RSI {r:.0f} shows bullish momentum", f"RSI {r:.0f} shows bearish momentum")
    if r >= 70:
        score -= 1; why.append(f"- RSI {r:.0f} overbought (pullback risk)")
    elif r <= 30:
        score += 1; why.append(f"+ RSI {r:.0f} oversold (bounce risk)")
    if c > ind["bb_upper"]:
        score -= 1; why.append("- price above upper Bollinger Band (stretched)")
    elif c < ind["bb_lower"]:
        score += 1; why.append("+ price below lower Bollinger Band (stretched)")
    direction = "long" if score >= 3 else "short" if score <= -3 else "none"
    idea = {"pair": pair, "direction": direction, "score": score, "reasons": why, "entry": c, "atr": a,
            "atr_pips": round(a / pip_size(pair), 1), "disclaimer": DISCLAIMER}
    if direction == "none":
        idea["note"] = "No clear edge: signals conflict or are weak. Standing aside is a valid decision."
        idea["confidence"] = int(max(10, 40 - abs(score) * 5))
        return idea
    sgn = 1 if direction == "long" else -1
    sl, tp = c - sgn * sl_atr * a, c + sgn * tp_atr * a
    nearest = (ind["support"] if direction == "long" else ind["resistance"])
    note = None
    if nearest and abs(c - nearest[0]) < sl_atr * a * 0.7:
        note = f"nearest {'support' if direction == 'long' else 'resistance'} at {fmt(pair, nearest[0])} is close to entry; consider waiting for a retest"
    idea.update(stop_loss=sl, take_profit=tp, risk_reward=round(tp_atr / sl_atr, 2),
                sl_pips=round(sl_atr * a / pip_size(pair), 1), tp_pips=round(tp_atr * a / pip_size(pair), 1),
                size=position_size(pair, balance, risk_pct, c, sl, account_ccy), risk_pct=risk_pct, balance=balance,
                confidence=int(min(85, 35 + abs(score) * 8 + (5 if (ind["support"] or ind["resistance"]) else 0))),
                level_note=note)
    return idea


def idea_text(idea):
    p = idea["pair"]
    if idea["direction"] == "none":
        return f"{p}: NO TRADE ({idea['note']}) Score {idea['score']:+d}. Confidence in staying out: {idea['confidence']}/100."
    s = idea["size"]
    return (f"{p} {idea['direction'].upper()} idea (educational): entry {fmt(p, idea['entry'])}, stop-loss {fmt(p, idea['stop_loss'])} "
            f"({idea['sl_pips']} pips = 1.5 x ATR), take-profit {fmt(p, idea['take_profit'])} ({idea['tp_pips']} pips), "
            f"risk:reward 1:{idea['risk_reward']}. Size for {idea['risk_pct']}% risk of {idea['balance']:.0f}: {s.get('units', 0):,} units "
            f"({s.get('lots', 0)} lots), risking about {s.get('risk_amount', 0)}. Confidence {idea['confidence']}/100 (heuristic, not a probability).")


# ------------------------------------------------------------------ calendar + news helpers
def calendar_for(pair, limit=6):
    """This week's high/medium-impact events for the two currencies (faireconomy JSON, free, no key). [] if unavailable."""
    try:
        ev = _cached("calendar", 1800, lambda: _http("https://nfs.faireconomy.media/ff_calendar_thisweek.json", timeout=10))
    except Exception:
        return []
    import calendar as _cal
    ccys = {pair[:3], pair[3:]}
    now = time.time()
    out = []
    for e in ev:
        if e.get("country") in ccys and e.get("impact") in ("High", "Medium"):
            m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)([+-])(\d\d):(\d\d)$", e.get("date", ""))
            if not m:
                continue
            off = (int(m.group(3)) * 3600 + int(m.group(4)) * 60) * (1 if m.group(2) == "+" else -1)
            t = _cal.timegm(time.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S")) - off          # true UTC epoch
            out.append({"when": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(t)), "ts": t, "ccy": e["country"], "impact": e["impact"],
                        "title": e["title"], "forecast": e.get("forecast", ""), "previous": e.get("previous", ""), "upcoming": t >= now - 3600})
    up = [e for e in out if e["upcoming"]]
    return (up or out)[:limit]


def news(pair, n=4):
    q = f"{pair[:3]}/{pair[3:]} forex news today"
    res, backend = web.search(q, n)
    return [{"title": r["title"], "url": r["url"], "snippet": r["snippet"][:200]} for r in res], backend


# ------------------------------------------------------------------ backtesting
def _signals(strategy, cs, p):
    closes = [c["c"] for c in cs]
    n = len(cs)
    sig = [0] * n          # +1 enter long, -1 enter short, 2 = exit (mean reversion)
    if strategy == "ema_cross":
        f, s = ema(closes, p.get("fast", 20)), ema(closes, p.get("slow", 50))
        for i in range(1, n):
            if None in (f[i], s[i], f[i - 1], s[i - 1]):
                continue
            if f[i - 1] <= s[i - 1] and f[i] > s[i]:
                sig[i] = 1
            elif f[i - 1] >= s[i - 1] and f[i] < s[i]:
                sig[i] = -1
    elif strategy == "rsi_reversion":
        r = rsi(closes, p.get("period", 14))
        lo, hi = p.get("low", 30), p.get("high", 70)
        for i in range(1, n):
            if r[i] is None or r[i - 1] is None:
                continue
            if r[i - 1] >= lo > r[i] or (r[i] < lo and r[i - 1] < lo and False):
                sig[i] = 1
            elif r[i - 1] <= hi < r[i]:
                sig[i] = -1
    elif strategy == "mtf_trend":
        sig = mtf_signals(cs, p)
    else:
        raise FXError("unknown strategy (use ema_cross, rsi_reversion or mtf_trend)")
    return sig


def mtf_signals(cs, p=None):
    """Multi-timeframe trend + momentum on hourly candles: the DAILY trend (EMA fast/slow of daily closes, using only the previous
    completed day) must agree with the hourly EMA20/EMA50 trend, MACD histogram direction/rising, RSI in a healthy band and price
    within one ATR of the hourly EMA20 (pullback, not chasing). A signal fires only when the setup newly becomes true.
    Optional p['session'] = (start_hour, end_hour) UTC."""
    p = p or {}
    n = len(cs)
    closes = [c["c"] for c in cs]
    day_of = [c["t"] // 86400 for c in cs]
    daily, last_day, dclose = [], None, []
    for i in range(n):
        if day_of[i] != last_day:
            if last_day is not None:
                dclose.append(closes[i - 1])
            last_day = day_of[i]
        daily.append(len(dclose))                      # number of completed days before bar i
    df, ds = ema(dclose, p.get("d_fast", 20)), ema(dclose, p.get("d_slow", 50))
    e20, e50 = ema(closes, p.get("fast", 20)), ema(closes, p.get("slow", 50))
    _, _, hist = macd(closes)
    rs, at = rsi(closes), atr(cs)
    sess = p.get("session")
    sig, prev_ok = [0] * n, 0
    for i in range(1, n):
        k = daily[i] - 1
        if k < 0 or None in (df[k], ds[k], e20[i], e50[i], hist[i], hist[i - 1], rs[i], at[i]):
            continue
        d_up, d_dn = df[k] > ds[k] and dclose[k] > ds[k], df[k] < ds[k] and dclose[k] < ds[k]
        near = abs(closes[i] - e20[i]) <= p.get("near_atr", 1.0) * at[i]
        long_ok = d_up and e20[i] > e50[i] and hist[i] > 0 and hist[i] > hist[i - 1] and 50 < rs[i] < 68 and near and closes[i] >= e20[i]
        short_ok = d_dn and e20[i] < e50[i] and hist[i] < 0 and hist[i] < hist[i - 1] and 32 < rs[i] < 50 and near and closes[i] <= e20[i]
        cur = 1 if long_ok else -1 if short_ok else 0
        if cur and cur != prev_ok and (not sess or sess[0] <= (cs[i]["t"] // 3600) % 24 < sess[1]):
            sig[i] = cur
        prev_ok = cur
    return sig


def backtest(pair, strategy="ema_cross", interval="1d", bars=500, sl_atr=1.5, tp_atr=3.0, risk_pct=1.0, spread_pips=1.0,
             params=None, cs=None, skip_bars=0):
    """Bar-by-bar test: enter at the next bar's open after a signal; exit at SL/TP (SL checked first when both hit in one bar)
    or at the opposite signal / end of data. Equity compounds risk_pct per trade (R-multiples). Costs: spread_pips per trade."""
    pair = norm_pair(pair)
    src = "supplied"
    if cs is None:
        cs, src = candles(pair, interval, bars)
    params = params or {}
    sig = _signals(strategy, cs, params)
    for i in range(min(skip_bars, len(sig))):
        sig[i] = 0
    at = atr(cs)
    pip = pip_size(pair)
    trades, pos = [], None
    for i in range(1, len(cs)):
        c = cs[i]
        if pos:
            hit = None
            if pos["dir"] == 1:
                if c["l"] <= pos["sl"]: hit = pos["sl"]
                elif c["h"] >= pos["tp"]: hit = pos["tp"]
            else:
                if c["h"] >= pos["sl"]: hit = pos["sl"]
                elif c["l"] <= pos["tp"]: hit = pos["tp"]
            flip = sig[i] not in (0, pos["dir"]) and sig[i] in (1, -1)
            if hit is None and (flip or i == len(cs) - 1):
                hit = c["c"]
            if hit is not None:
                r = ((hit - pos["entry"]) * pos["dir"] - spread_pips * pip) / pos["risk"]
                trades.append({"dir": pos["dir"], "entry": pos["entry"], "exit": hit, "r": r, "bars": i - pos["i"], "t": c["t"]})
                pos = None
        if pos is None and sig[i] in (1, -1) and i + 1 < len(cs) and at[i]:
            entry = cs[i + 1]["o"]
            risk = sl_atr * at[i]
            pos = {"dir": sig[i], "entry": entry, "sl": entry - sig[i] * risk, "tp": entry + sig[i] * tp_atr * at[i], "risk": risk, "i": i + 1}
    eq, peak, mdd, curve = 1.0, 1.0, 0.0, [1.0]
    for t in trades:
        eq *= max(0.0, 1 + risk_pct / 100 * t["r"])
        curve.append(eq)
        peak = max(peak, eq)
        mdd = max(mdd, (peak - eq) / peak)
    wins = [t for t in trades if t["r"] > 0]
    gp, gl = sum(t["r"] for t in wins), -sum(t["r"] for t in trades if t["r"] <= 0)
    bh = (cs[-1]["c"] / cs[0]["c"] - 1) * 100
    return {"pair": pair, "strategy": strategy, "interval": interval, "bars": len(cs), "source": src, "params": params,
            "trades": len(trades), "win_rate": round(len(wins) / len(trades) * 100, 1) if trades else 0.0,
            "profit_factor": round(gp / gl, 2) if gl > 0 else (None if not trades else float("inf")),
            "avg_r": round(sum(t["r"] for t in trades) / len(trades), 2) if trades else 0.0,
            "return_pct": round((eq - 1) * 100, 2), "max_drawdown_pct": round(mdd * 100, 2), "buy_hold_pct": round(bh, 2),
            "risk_pct": risk_pct, "spread_pips": spread_pips, "equity": curve[-200:], "r_list": [round(t["r"], 3) for t in trades],
            "note": "Back-tested results are not predictive; costs besides the spread (slippage, swaps) are ignored."}


def backtest_text(b):
    pf = "n/a" if b["profit_factor"] is None else ("inf" if b["profit_factor"] == float("inf") else b["profit_factor"])
    return (f"{b['pair']} {b['strategy']} on {b['bars']} {b['interval']} bars ({b['source']}): {b['trades']} trades, win rate {b['win_rate']}%, "
            f"profit factor {pf}, avg {b['avg_r']}R, return {b['return_pct']}% at {b['risk_pct']}% risk/trade, max drawdown "
            f"{b['max_drawdown_pct']}% (buy&hold {b['buy_hold_pct']}%).")


# ------------------------------------------------------------------ paper account
_PLOCK = threading.RLock()


def _ppath():
    return os.path.join(config.data_dir("forex"), "paper.json")


def paper_load():
    try:
        with open(_ppath(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"currency": "USD", "start_balance": 10000.0, "balance": 10000.0, "risk_pct": 1.0, "positions": [], "history": [], "seq": 0}


def paper_save(a):
    with open(_ppath() + ".tmp", "w", encoding="utf-8") as f:
        json.dump(a, f, indent=1)
    os.replace(_ppath() + ".tmp", _ppath())


def paper_reset(balance=10000.0, currency="USD", risk_pct=1.0):
    with _PLOCK:
        a = {"currency": currency, "start_balance": float(balance), "balance": float(balance), "risk_pct": float(risk_pct),
             "positions": [], "history": [], "seq": 0}
        paper_save(a)
        return a


def _pnl(pair, direction, entry, exit_, units, account_ccy):
    pnl_q = (exit_ - entry) * (1 if direction == "long" else -1) * units          # in quote currency
    try:
        return pnl_q / _to_quote_ccy_rate(account_ccy, pair[3:])
    except Exception:
        return pnl_q if pair[3:] == account_ccy else 0.0


def paper_open(idea):
    if idea.get("direction") not in ("long", "short"):
        raise FXError("this idea has no trade (direction none)")
    with _PLOCK:
        a = paper_load()
        a["seq"] += 1
        pos = {"id": a["seq"], "pair": idea["pair"], "direction": idea["direction"], "entry": idea["entry"], "sl": idea["stop_loss"],
               "tp": idea["take_profit"], "units": idea["size"]["units"], "opened": int(time.time()), "risk_amount": idea["size"]["risk_amount"]}
        if pos["units"] <= 0:
            raise FXError("position size is zero")
        a["positions"].append(pos)
        paper_save(a)
        return pos


def _close(a, pos, price, reason):
    pnl = _pnl(pos["pair"], pos["direction"], pos["entry"], price, pos["units"], a["currency"])
    a["balance"] = round(a["balance"] + pnl, 2)
    a["history"].append({**pos, "exit": price, "pnl": round(pnl, 2), "reason": reason, "closed": int(time.time())})
    a["positions"] = [p for p in a["positions"] if p["id"] != pos["id"]]
    return pnl


def paper_close(pos_id):
    with _PLOCK:
        a = paper_load()
        pos = next((p for p in a["positions"] if p["id"] == pos_id), None)
        if not pos:
            raise FXError("no such open paper position")
        pnl = _close(a, pos, quote(pos["pair"])["price"], "manual")
        paper_save(a)
        return round(pnl, 2)


def paper_status(refresh=True):
    """Marks open positions to market; closes any whose SL/TP was touched since opening (daily/hourly candle high-low)."""
    with _PLOCK:
        a = paper_load()
        open_view, changed = [], False
        for pos in list(a["positions"]):
            try:
                cs, _ = candles(pos["pair"], "1h", 400) if refresh else ([], "")
                recent = [c for c in cs if c["t"] >= pos["opened"]]
                hit = None
                for c in recent:
                    lo, hi = c["l"], c["h"]
                    if pos["direction"] == "long":
                        if lo <= pos["sl"]: hit = (pos["sl"], "stop-loss"); break
                        if hi >= pos["tp"]: hit = (pos["tp"], "take-profit"); break
                    else:
                        if hi >= pos["sl"]: hit = (pos["sl"], "stop-loss"); break
                        if lo <= pos["tp"]: hit = (pos["tp"], "take-profit"); break
                if hit:
                    _close(a, pos, hit[0], hit[1])
                    changed = True
                    continue
                px = cs[-1]["c"] if cs else pos["entry"]
            except Exception:
                px = pos["entry"]
            open_view.append({**pos, "price": px, "pnl": round(_pnl(pos["pair"], pos["direction"], pos["entry"], px, pos["units"], a["currency"]), 2)})
        if changed:
            paper_save(a)
        eq = a["balance"] + sum(p["pnl"] for p in open_view)
        wins = [h for h in a["history"] if h["pnl"] > 0]
        return {"currency": a["currency"], "balance": a["balance"], "equity": round(eq, 2), "start_balance": a["start_balance"],
                "risk_pct": a["risk_pct"], "open": open_view, "closed": a["history"][-20:],
                "stats": {"trades": len(a["history"]), "win_rate": round(len(wins) / len(a["history"]) * 100, 1) if a["history"] else 0.0}}


# ------------------------------------------------------------------ walk-forward
GRIDS = {"ema_cross": [{"fast": f, "slow": sl} for f in (10, 20) for sl in (50, 100)],
         "rsi_reversion": [{"low": lo, "high": 100 - lo} for lo in (25, 30, 35)],
         "mtf_trend": [{"near_atr": a, "d_fast": 20, "d_slow": sl} for a in (0.7, 1.0, 1.5) for sl in (50,)]}


def _stats_from_r(rs, risk_pct):
    eq, peak, mdd = 1.0, 1.0, 0.0
    for r in rs:
        eq *= max(0.0, 1 + risk_pct / 100 * r)
        peak = max(peak, eq)
        mdd = max(mdd, (peak - eq) / peak)
    gp, gl = sum(r for r in rs if r > 0), -sum(r for r in rs if r <= 0)
    return {"trades": len(rs), "win_rate": round(sum(1 for r in rs if r > 0) / len(rs) * 100, 1) if rs else 0.0,
            "profit_factor": round(gp / gl, 2) if gl > 0 else (None if not rs else float("inf")),
            "return_pct": round((eq - 1) * 100, 2), "max_drawdown_pct": round(mdd * 100, 2)}


def walk_forward(pair, strategy="mtf_trend", interval="1h", bars=1500, folds=4, cs=None, risk_pct=1.0, session=None, **kw):
    """Anchored walk-forward: for each fold pick the best parameter set on all data before it (profit factor, min 3 trades), then
    trade ONLY the next unseen segment with those parameters. The aggregate out-of-sample numbers are the honest ones."""
    pair = norm_pair(pair)
    src = "supplied"
    if cs is None:
        cs, src = candles(pair, interval, bars)
    n, seg = len(cs), len(cs) // (folds + 1)
    if seg < 80:
        raise FXError("not enough history for walk-forward")
    warm = 250 if strategy != "ema_cross" else 120
    oos, rows = [], []
    for k in range(1, folds + 1):
        tr_end, te_end = seg * k, seg * (k + 1) if k < folds else n
        best, best_sc = None, -1
        for params in GRIDS.get(strategy, [{}]):
            pp = dict(params, **({"session": session} if session else {}))
            b = backtest(pair, strategy, interval, cs=cs[:tr_end], params=pp, risk_pct=risk_pct, **kw)
            pf = b["profit_factor"] if b["profit_factor"] not in (None, float("inf")) else (3.0 if b["trades"] else 0)
            sc = pf * math.sqrt(b["trades"]) if b["trades"] >= 3 else 0
            if sc > best_sc:
                best, best_sc = pp, sc
        best = best or dict(GRIDS.get(strategy, [{}])[0], **({"session": session} if session else {}))
        lo = max(0, tr_end - warm)
        b = backtest(pair, strategy, interval, cs=cs[lo:te_end], params=best, risk_pct=risk_pct, skip_bars=tr_end - lo, **kw)
        oos += b["r_list"]
        rows.append({"fold": k, "params": {a: v for a, v in best.items() if a != "session"}, "oos_trades": b["trades"],
                     "oos_win_rate": b["win_rate"], "oos_profit_factor": b["profit_factor"], "oos_return_pct": b["return_pct"]})
    agg = _stats_from_r(oos, risk_pct)
    return {"pair": pair, "strategy": strategy, "interval": interval, "bars": n, "source": src, "folds": rows, "oos": agg,
            "note": "Out-of-sample (walk-forward) results; still not predictive of future performance."}


def walk_forward_text(w):
    o = w["oos"]
    pf = "n/a" if o["profit_factor"] is None else ("inf" if o["profit_factor"] == float("inf") else o["profit_factor"])
    return (f"{w['pair']} {w['strategy']} walk-forward ({len(w['folds'])} folds, {w['bars']} {w['interval']} bars, {w['source']}): out-of-sample "
            f"{o['trades']} trades, win rate {o['win_rate']}%, profit factor {pf}, return {o['return_pct']}%, max drawdown {o['max_drawdown_pct']}%.")
