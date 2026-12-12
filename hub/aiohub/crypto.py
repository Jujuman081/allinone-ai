"""Crypto Watcher agent (v2.9). READ-ONLY: public prices (CoinGecko, Binance fallback), 24h change, RSI/SMA from daily closes,
and a holdings tracker that stores amounts only. It never trades, never connects to an exchange or wallet, and refuses
private keys / seed phrases. Commentary is information, not financial advice."""
import json, os, re, time, urllib.parse, urllib.request
from . import config, llm

COINS = {"btc": "bitcoin", "eth": "ethereum", "usdt": "tether", "usdc": "usd-coin", "bnb": "binancecoin", "sol": "solana", "xrp": "ripple",
         "ada": "cardano", "doge": "dogecoin", "trx": "tron", "ton": "the-open-network", "dot": "polkadot", "ltc": "litecoin", "shib": "shiba-inu",
         "avax": "avalanche-2", "link": "chainlink", "xlm": "stellar", "near": "near", "pepe": "pepe", "sui": "sui", "pol": "polygon-ecosystem-token",
         "matic": "polygon-ecosystem-token", "bch": "bitcoin-cash", "atom": "cosmos", "arb": "arbitrum", "op": "optimism", "apt": "aptos"}
NAMES = {v: k for k, v in COINS.items()}
for _n in ("bitcoin", "ethereum", "solana", "cardano", "dogecoin", "litecoin", "polkadot", "chainlink", "stellar", "tron", "tether", "ripple"):
    COINS.setdefault(_n, _n)
AMBIG = ("op", "near", "link", "pol", "ton", "dot", "sui", "atom")
SECRET_RE = re.compile(r"\b(seed ?phrase|recovery phrase|mnemonic|private key|secret key|wallet password|api secret)\b|\b(0x)?[0-9a-f]{64}\b", re.I)
TRADE_RE = re.compile(r"\b(buy|sell|trade|place (an? )?order|swap|transfer|send|withdraw|stake)\b.{0,40}\b(for me|on my (account|behalf|exchange|wallet)|automatically)\b|"
                      r"\b(auto[- ]?trad\w*|trading bot|connect (my )?(binance|bybit|exchange|wallet|metamask|api key))\b", re.I)
_CACHE = {}


class CryptoError(Exception):
    pass


def _http(url, timeout=15):
    if os.environ.get("AIO_CRYPTO_FAKE"):                           # tests: JSON file keyed by URL substring
        fake = json.load(open(os.environ["AIO_CRYPTO_FAKE"]))
        for k, v in fake.items():
            if k in url:
                return v
        raise CryptoError("offline")
    if url in _CACHE and time.time() - _CACHE[url][0] < 60:
        return _CACHE[url][1]
    rq = urllib.request.Request(url, headers={"User-Agent": "AIO-Hub/2.7", "Accept": "application/json"})
    with urllib.request.urlopen(rq, timeout=timeout) as r:
        d = json.loads(r.read().decode())
    _CACHE[url] = (time.time(), d)
    return d


def find_coins(text):
    t = (text or "").lower()
    out = []
    for w in re.findall(r"[a-z][a-z0-9-]{1,20}", t):
        if w in COINS and COINS[w] not in out and (w not in AMBIG or re.search(r"\b" + w + r"\b\s*(coin|token|price|usd)", t)):
            out.append(COINS[w])
    return out


def prices(ids, vs=("usd", "ngn")):
    try:
        d = _http("https://api.coingecko.com/api/v3/simple/price?ids=" + urllib.parse.quote(",".join(ids)) + "&vs_currencies=" + ",".join(vs) +
                  "&include_24hr_change=true")
        out = {i: {"usd": d[i].get("usd"), "ngn": d[i].get("ngn"), "chg24": d[i].get("usd_24h_change"), "source": "CoinGecko"} for i in ids if i in d}
        if out:
            return out
    except Exception:
        pass
    out = {}
    for i in ids:
        sym = NAMES.get(i, "").upper()
        if not sym or sym == "USDT":
            continue
        try:
            d = _http(f"https://api.binance.com/api/v3/ticker/24hr?symbol={sym}USDT")
            out[i] = {"usd": float(d["lastPrice"]), "ngn": None, "chg24": float(d["priceChangePercent"]), "source": "Binance (USDT)"}
        except Exception:
            pass
    if not out:
        raise CryptoError("couldn't reach CoinGecko or Binance (offline?)")
    return out


def closes(cid, days=90):
    d = _http(f"https://api.coingecko.com/api/v3/coins/{cid}/market_chart?vs_currency=usd&days={days}&interval=daily")
    return [p[1] for p in d.get("prices", [])]


def technicals(cs):
    from . import forex
    if len(cs) < 31:
        return {}
    r = forex.rsi(cs, 14)[-1]
    s20 = forex.sma(cs, 20)[-1]
    s50 = forex.sma(cs, 50)[-1] if len(cs) >= 50 else None
    return {"rsi14": round(r, 1) if r is not None else None, "sma20": s20, "sma50": s50, "chg30d_pct": round((cs[-1] / cs[-31] - 1) * 100, 2),
            "high90": max(cs), "low90": min(cs), "trend": ("up" if s20 > s50 else "down") if s50 else "-"}


def _pf_path():
    return os.path.join(config.root(), "data", "crypto", "portfolio.json")


def portfolio():
    try:
        return json.load(open(_pf_path()))
    except (OSError, ValueError):
        return {}


def set_holding(cid, amount):
    pf = portfolio()
    if amount <= 0:
        pf.pop(cid, None)
    else:
        pf[cid] = amount
    os.makedirs(os.path.dirname(_pf_path()), exist_ok=True)
    json.dump(pf, open(_pf_path(), "w"), indent=1)
    return pf


def money(v, ccy="usd"):
    if v is None:
        return "-"
    sym = {"usd": "$", "ngn": "\u20a6"}[ccy]
    return f"{sym}{v:,.2f}" if v >= 1 else f"{sym}{v:.6f}"


def run(cfg, task, session, skill=None, req=None):
    t = task or ""
    if SECRET_RE.search(t):
        return {"text": "Never share a seed phrase, private key or API secret with anyone, including me. I don't store or use them. "
                        "If you pasted a real one anywhere, move your funds to a new wallet now. To track holdings, just tell me amounts, e.g. \"I hold 0.5 BTC\".",
                "via": "guard", "model": "-"}
    if TRADE_RE.search(t):
        return {"text": "The Crypto Watcher is read-only: it shows prices, technicals and your holdings, but it never buys, sells, swaps or transfers "
                        "and never connects to an exchange or wallet. Place trades yourself on your exchange.", "via": "guard", "model": "-"}
    low = t.lower()
    notes = []
    pairs = re.findall(r"(\d[\d.,]*)\s*([a-z]{2,10})\b", low) if re.search(r"\b(i (have|hold|own|bought)|add|holding|set)\b", low) else []
    for amt, sym in pairs:
        if sym in COINS:
            set_holding(COINS[sym], float(amt.replace(",", "")))
            notes.append(f"saved: {amt} {sym.upper()}")
    for sym in re.findall(r"(?:remove|clear)\s+(?:my\s+)?([a-z]{2,10})\s+(?:from|holding)", low):
        if sym in COINS and COINS[sym] in portfolio():
            set_holding(COINS[sym], 0)
            notes.append(f"removed {sym.upper()} from the tracker (amount only; nothing was sold)")
    try:
        if notes or re.search(r"\b(portfolio|my holdings|my (coins|crypto|bag)|worth)\b", low):
            pf = portfolio()
            if not pf:
                return {"text": "No holdings saved yet. Tell me amounts, e.g. \"I hold 0.25 BTC and 3 ETH\".", "via": "local", "model": "-"}
            pr = prices(list(pf))
            tot_u = sum((pr.get(c, {}).get("usd") or 0) * a for c, a in pf.items())
            tot_n = sum((pr.get(c, {}).get("ngn") or 0) * a for c, a in pf.items())
            rows = [f"| {NAMES.get(c, c).upper()} | {a:g} | {money(pr.get(c, {}).get('usd'))} | {money((pr.get(c, {}).get('usd') or 0) * a)} | "
                    f"{(pr.get(c, {}).get('chg24') or 0):+.2f}% |" for c, a in pf.items()]
            txt = ("\n".join(notes) + "\n\n" if notes else "") + "| Coin | Amount | Price | Value | 24h |\n|---|---|---|---|---|\n" + "\n".join(rows) + \
                f"\n\nTotal: **{money(tot_u)}**" + (f" (about {money(tot_n, 'ngn')})" if tot_n else "") + "\nRead-only tracker: amounts are stored on this PC only."
            return {"text": txt, "via": "local", "model": "-", "notes": notes}
        ids = find_coins(t) or ["bitcoin", "ethereum"]
        pr = prices(ids[:6])
    except CryptoError as e:
        return {"text": "Crypto prices are unavailable right now: " + str(e), "via": "error", "model": "-"}
    lines, facts = [], {}
    for c in ids[:6]:
        p = pr.get(c)
        if not p:
            continue
        lines.append(f"**{NAMES.get(c, c).upper()}** {money(p['usd'])}" + (f" · {money(p['ngn'], 'ngn')}" if p.get("ngn") else "") +
                     (f" · 24h {p['chg24']:+.2f}%" if p.get("chg24") is not None else "") + f"  ({p['source']})")
        facts[c] = dict(p)
    txt, via, model = "\n".join(lines), "local", "-"
    if re.search(r"\b(analy[sz]\w*|technical\w*|rsi|trend|chart|outlook|support|resistance|should i)\b", low):
        for c in list(facts)[:2]:
            try:
                ta = technicals(closes(c))
                facts[c]["technicals"] = ta
                if ta:
                    txt += f"\n{NAMES.get(c, c).upper()}: RSI14 {ta['rsi14']}, 30-day {ta['chg30d_pct']:+.2f}%, 90-day range {money(ta['low90'])}-{money(ta['high90'])}, trend {ta['trend']}"
            except Exception:
                pass
        try:
            r = llm.complete(cfg, "crypto", [{"role": "system", "content": "You explain crypto market data in plain English using ONLY the numbers given. "
                                                                            "3-5 sentences. No certain predictions; no buy/sell instructions. End with: Not financial advice."},
                                             {"role": "user", "content": f"Question: {t}\nData: {json.dumps(facts, default=str)[:4000]}"}], max_tokens=350)
            txt += "\n\n" + r["text"].strip()
            via, model = r.get("via", "local"), r.get("model", "-")
        except Exception:
            txt += "\n\n(Not financial advice.)"
    if re.search(r"\b(guaranteed|double (my|your) money|signal group|investment platform|ponzi|recovery agent)\b", low):
        txt += "\n\nWarning: promises of guaranteed or doubled returns, paid signal groups and \"fund recovery agents\" are common crypto scams."
    return {"text": txt or "No price found for that coin. Try its ticker, e.g. BTC, ETH, SOL.", "via": via, "model": model}
