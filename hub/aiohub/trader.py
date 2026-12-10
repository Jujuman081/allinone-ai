"""Forex auto-trader: brokers (paper simulator, OANDA v20 practice/live, MetaTrader 5), hard risk limits, live-mode gating, kill
switch, audit trail and the agent loop. The LLM never places orders: it only (optionally) vetoes a signal that the rule-based
strategy already produced. WARNING: live mode trades real money and can lose all of it; no profit is guaranteed."""
import json, math, os, threading, time, urllib.error, urllib.request
from . import config, forex, llm

PHRASE = "I ACCEPT THE RISK OF LIVE TRADING WITH MY OWN MONEY"
_SLOCK = threading.RLock()


class TraderError(Exception):
    pass


# ------------------------------------------------------------------ state, audit, trade log
def _p(name):
    return os.path.join(config.data_dir("forex"), name)


def load_state():
    try:
        with open(_p("live_state.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"live_enabled": False, "killed": False, "backtests": {}, "demo": {"trades": 0, "pnl": 0.0, "since": None},
                "hwm": None, "day": None, "day_start_equity": None, "halted_until": None, "disabled_reason": "", "last_candle": {}}


def save_state(st):
    with _SLOCK:
        with open(_p("live_state.json") + ".tmp", "w", encoding="utf-8") as f:
            json.dump(st, f, indent=1)
        os.replace(_p("live_state.json") + ".tmp", _p("live_state.json"))
    try:
        os.chmod(_p("live_state.json"), 0o600)
    except OSError:
        pass


def audit(event, **data):
    """Append-only audit trail of every decision, block, order and state change (credentials are never included)."""
    rec = {"ts": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()) + "Z", "event": event, **data}
    try:
        from . import activity
        activity.emit("forex", event=event, **{k: v for k, v in data.items() if k != "event"})
    except Exception:
        pass
    line = config.redact(json.dumps(rec, default=str))
    with _SLOCK:
        with open(_p("audit.jsonl"), "a", encoding="utf-8") as f:
            f.write(line + "\n")


def audit_tail(n=60):
    try:
        with open(_p("audit.jsonl"), encoding="utf-8") as f:
            return [json.loads(l) for l in f.readlines()[-n:]]
    except (OSError, ValueError):
        return []


def log_trade(rec):
    with _SLOCK:
        with open(_p("trades.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")


def trades(mode=None):
    out = []
    try:
        with open(_p("trades.jsonl"), encoding="utf-8") as f:
            for l in f:
                try:
                    r = json.loads(l)
                except ValueError:
                    continue
                if mode is None or r.get("mode") == mode:
                    out.append(r)
    except OSError:
        pass
    return out


def L(cfg):
    return cfg["engines"]["forex"]["live"]


# ------------------------------------------------------------------ brokers
class Broker:
    name, mode = "base", "paper"          # mode: paper | demo | live

    def account(self): raise NotImplementedError
    def positions(self): raise NotImplementedError
    def price(self, pair): raise NotImplementedError          # -> (bid, ask)
    def open(self, pair, direction, units, sl, tp): raise NotImplementedError
    def set_sl(self, pos_id, sl): raise NotImplementedError
    def close(self, pos_id): raise NotImplementedError
    def closed_since(self, ts): return []

    def close_all(self):
        n = 0
        for p in self.positions():
            try:
                self.close(p["id"])
                n += 1
            except Exception as e:
                audit("close_failed", broker=self.name, id=p["id"], error=str(e)[:200])
        return n


class SimBroker(Broker):
    """Paper account stored in data/forex/paper.json (same file the 'forex' engine's paper commands use)."""
    name, mode = "paper", "paper"

    def __init__(self, spread_pips=0.8):
        self.spread = spread_pips

    def account(self):
        s = forex.paper_status()
        return {"balance": s["balance"], "equity": s["equity"], "currency": s["currency"]}

    def positions(self):
        s = forex.paper_status()
        return [{"id": str(p["id"]), "pair": p["pair"], "direction": p["direction"], "units": p["units"], "entry": p["entry"],
                 "sl": p["sl"], "tp": p["tp"], "pnl": p["pnl"], "opened": p["opened"]} for p in s["open"]]

    def price(self, pair):
        px = forex.quote(pair)["price"]
        h = self.spread * forex.pip_size(pair) / 2
        return px - h, px + h

    def open(self, pair, direction, units, sl, tp):
        bid, ask = self.price(pair)
        with forex._PLOCK:
            a = forex.paper_load()
            a["seq"] += 1
            pos = {"id": a["seq"], "pair": pair, "direction": direction, "entry": ask if direction == "long" else bid, "sl": sl, "tp": tp,
                   "units": units, "opened": int(time.time()), "risk_amount": 0.0}
            a["positions"].append(pos)
            forex.paper_save(a)
        return str(pos["id"])

    def set_sl(self, pos_id, sl):
        with forex._PLOCK:
            a = forex.paper_load()
            for p in a["positions"]:
                if str(p["id"]) == str(pos_id):
                    p["sl"] = sl
            forex.paper_save(a)

    def close(self, pos_id):
        forex.paper_close(int(pos_id))

    def closed_since(self, ts):
        return [{"id": str(h["id"]), "pair": h["pair"], "pnl": h["pnl"], "time": h["closed"], "reason": h.get("reason", ""),
                 "units": h["units"]} for h in forex.paper_load()["history"] if h["closed"] >= ts]


class OandaBroker(Broker):
    """OANDA v20 REST. AIO_OANDA_ENV=practice (default) or live. Key/account id come only from api.env / process env."""
    name = "oanda"

    def __init__(self, env=None, host=None):
        k = forex._keys()
        self.key, self.acct = k.get("AIO_OANDA_API_KEY"), k.get("AIO_OANDA_ACCOUNT_ID")
        if not self.key or not self.acct:
            raise TraderError("OANDA not configured: set AIO_OANDA_API_KEY and AIO_OANDA_ACCOUNT_ID in data/config/api.env")
        env = (env or os.environ.get("AIO_OANDA_ENV") or config._parse_env(os.path.join(config.root(), "data", "config", "api.env")).get("AIO_OANDA_ENV") or "practice").lower()
        self.mode = "live" if env == "live" else "demo"
        self.host = host or ("https://api-fxtrade.oanda.com" if env == "live" else "https://api-fxpractice.oanda.com")

    def _call(self, method, path, body=None):
        req = urllib.request.Request(self.host + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                                     headers={"Authorization": "Bearer " + self.key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            raise TraderError(f"OANDA HTTP {e.code}: {config.redact(e.read().decode('utf-8', 'replace')[:250])}") from None
        except Exception as e:
            raise TraderError(f"OANDA request failed: {type(e).__name__}") from None

    @staticmethod
    def _ins(pair): return pair[:3] + "_" + pair[3:]

    def account(self):
        a = self._call("GET", f"/v3/accounts/{self.acct}/summary")["account"]
        return {"balance": float(a["balance"]), "equity": float(a["NAV"]), "currency": a["currency"]}

    def positions(self):
        out = []
        for t in self._call("GET", f"/v3/accounts/{self.acct}/openTrades").get("trades", []):
            u = float(t["currentUnits"])
            out.append({"id": t["id"], "pair": t["instrument"].replace("_", ""), "direction": "long" if u > 0 else "short", "units": abs(int(u)),
                        "entry": float(t["price"]), "sl": float(t["stopLossOrder"]["price"]) if t.get("stopLossOrder") else None,
                        "tp": float(t["takeProfitOrder"]["price"]) if t.get("takeProfitOrder") else None,
                        "pnl": float(t.get("unrealizedPL", 0)), "opened": t.get("openTime", "")})
        return out

    def price(self, pair):
        pr = self._call("GET", f"/v3/accounts/{self.acct}/pricing?instruments={self._ins(pair)}")["prices"][0]
        return float(pr["bids"][0]["price"]), float(pr["asks"][0]["price"])

    def open(self, pair, direction, units, sl, tp):
        nd = 3 if pair.endswith("JPY") else 5
        o = {"order": {"type": "MARKET", "instrument": self._ins(pair), "units": str(units if direction == "long" else -units),
                       "timeInForce": "FOK", "positionFill": "DEFAULT", "stopLossOnFill": {"price": f"{sl:.{nd}f}"},
                       "takeProfitOnFill": {"price": f"{tp:.{nd}f}"}}}
        r = self._call("POST", f"/v3/accounts/{self.acct}/orders", o)
        fill = r.get("orderFillTransaction")
        if not fill or "tradeOpened" not in fill:
            raise TraderError("order not filled: " + config.redact(json.dumps(r.get("orderCancelTransaction") or r)[:200]))
        return fill["tradeOpened"]["tradeID"]

    def set_sl(self, pos_id, sl):
        pos = next((p for p in self.positions() if p["id"] == str(pos_id)), None)
        nd = 3 if pos and pos["pair"].endswith("JPY") else 5
        self._call("PUT", f"/v3/accounts/{self.acct}/trades/{pos_id}/orders", {"stopLoss": {"price": f"{sl:.{nd}f}"}})

    def close(self, pos_id):
        self._call("PUT", f"/v3/accounts/{self.acct}/trades/{pos_id}/close", {"units": "ALL"})

    def closed_since(self, ts):
        out = []
        for t in self._call("GET", f"/v3/accounts/{self.acct}/trades?state=CLOSED&count=30").get("trades", []):
            try:
                ct = time.mktime(time.strptime(t["closeTime"][:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
            except (KeyError, ValueError):
                continue
            if ct >= ts - 5:
                out.append({"id": t["id"], "pair": t["instrument"].replace("_", ""), "pnl": float(t.get("realizedPL", 0)),
                            "time": int(ct), "units": abs(int(float(t.get("initialUnits", 0))))})
        return out


class MT5Broker(Broker):
    """MetaTrader 5 through the official `MetaTrader5` Python package (Windows). Uses the already logged-in terminal unless
    AIO_MT5_LOGIN / AIO_MT5_PASSWORD / AIO_MT5_SERVER are set. Live vs demo is read from the account itself."""
    name = "mt5"
    MAGIC = 20261210

    def __init__(self, module=None, suffix=""):
        if module is None:
            try:
                import MetaTrader5 as module            # noqa: N813
            except ImportError:
                raise TraderError("MetaTrader5 package not installed (Windows only: pip install MetaTrader5) or terminal missing") from None
        self.m, self.suffix = module, suffix
        k = forex._keys()
        cfgenv = config._parse_env(os.path.join(config.root(), "data", "config", "api.env"))
        login = os.environ.get("AIO_MT5_LOGIN") or cfgenv.get("AIO_MT5_LOGIN")
        ok = self.m.initialize()
        if not ok:
            raise TraderError("MT5 terminal not available: " + str(self.m.last_error()))
        if login:
            pw = os.environ.get("AIO_MT5_PASSWORD") or cfgenv.get("AIO_MT5_PASSWORD") or ""
            srv = os.environ.get("AIO_MT5_SERVER") or cfgenv.get("AIO_MT5_SERVER") or ""
            if not self.m.login(int(login), password=pw, server=srv):
                raise TraderError("MT5 login failed: " + str(self.m.last_error()))
        info = self.m.account_info()
        if info is None:
            raise TraderError("MT5 account info unavailable")
        self.mode = "live" if info.trade_mode == getattr(self.m, "ACCOUNT_TRADE_MODE_REAL", 2) else "demo"

    def _sym(self, pair): return pair + self.suffix

    def account(self):
        i = self.m.account_info()
        return {"balance": float(i.balance), "equity": float(i.equity), "currency": i.currency}

    def positions(self):
        out = []
        for p in self.m.positions_get() or []:
            if p.magic != self.MAGIC:
                continue
            si = self.m.symbol_info(p.symbol)
            cs = getattr(si, "trade_contract_size", 100000) or 100000
            out.append({"id": str(p.ticket), "pair": p.symbol[:6], "direction": "long" if p.type == 0 else "short", "units": int(p.volume * cs),
                        "entry": p.price_open, "sl": p.sl or None, "tp": p.tp or None, "pnl": float(p.profit), "opened": int(p.time)})
        return out

    def price(self, pair):
        t = self.m.symbol_info_tick(self._sym(pair))
        if t is None:
            raise TraderError("no tick for " + pair)
        return float(t.bid), float(t.ask)

    def _lots(self, sym, units):
        si = self.m.symbol_info(sym)
        step = si.volume_step or 0.01
        lots = round(math.floor(units / (si.trade_contract_size or 100000) / step) * step, 2)
        return max(si.volume_min, min(si.volume_max, lots))

    def open(self, pair, direction, units, sl, tp):
        sym = self._sym(pair)
        self.m.symbol_select(sym, True)
        bid, ask = self.price(pair)
        req = {"action": self.m.TRADE_ACTION_DEAL, "symbol": sym, "volume": self._lots(sym, units),
               "type": self.m.ORDER_TYPE_BUY if direction == "long" else self.m.ORDER_TYPE_SELL,
               "price": ask if direction == "long" else bid, "sl": float(sl), "tp": float(tp), "deviation": 20, "magic": self.MAGIC,
               "comment": "aiohub", "type_time": self.m.ORDER_TIME_GTC, "type_filling": self.m.ORDER_FILLING_IOC}
        r = self.m.order_send(req)
        if r is None or r.retcode != self.m.TRADE_RETCODE_DONE:
            raise TraderError("MT5 order rejected: " + str(getattr(r, "retcode", self.m.last_error())))
        return str(r.order)

    def set_sl(self, pos_id, sl):
        pos = next((p for p in (self.m.positions_get(ticket=int(pos_id)) or [])), None)
        if not pos:
            raise TraderError("position not found")
        r = self.m.order_send({"action": self.m.TRADE_ACTION_SLTP, "position": int(pos_id), "symbol": pos.symbol, "sl": float(sl), "tp": float(pos.tp)})
        if r is None or r.retcode != self.m.TRADE_RETCODE_DONE:
            raise TraderError("MT5 SL modify rejected")

    def close(self, pos_id):
        pos = next((p for p in (self.m.positions_get(ticket=int(pos_id)) or [])), None)
        if not pos:
            return
        t = self.m.symbol_info_tick(pos.symbol)
        buy = pos.type == 0
        r = self.m.order_send({"action": self.m.TRADE_ACTION_DEAL, "symbol": pos.symbol, "volume": pos.volume, "position": int(pos_id),
                               "type": self.m.ORDER_TYPE_SELL if buy else self.m.ORDER_TYPE_BUY, "price": t.bid if buy else t.ask,
                               "deviation": 20, "magic": self.MAGIC, "comment": "aiohub close", "type_time": self.m.ORDER_TIME_GTC,
                               "type_filling": self.m.ORDER_FILLING_IOC})
        if r is None or r.retcode != self.m.TRADE_RETCODE_DONE:
            raise TraderError("MT5 close rejected")

    def closed_since(self, ts):
        out = []
        for d in self.m.history_deals_get(ts - 5, time.time() + 60) or []:
            if d.magic == self.MAGIC and d.entry == getattr(self.m, "DEAL_ENTRY_OUT", 1):
                out.append({"id": str(d.position_id), "pair": d.symbol[:6], "pnl": float(d.profit + d.commission + d.swap), "time": int(d.time),
                            "units": int(d.volume * 100000)})
        return out


def make_broker(kind, cfg):
    kind = (kind or "paper").lower()
    if kind == "paper":
        return SimBroker()
    if kind == "oanda":
        return OandaBroker()
    if kind == "mt5":
        return MT5Broker(suffix=L(cfg).get("mt5_symbol_suffix", ""))
    raise TraderError("unknown broker (paper | oanda | mt5)")


# ------------------------------------------------------------------ gating
def record_backtest(cfg, result, walk=None):
    """Store a completed backtest so the live gate can see it (per pair)."""
    st = load_state()
    st["backtests"][result["pair"]] = {"ts": time.time(), "strategy": result["strategy"], "trades": result["trades"],
        "profit_factor": result["profit_factor"], "win_rate": result["win_rate"], "max_drawdown_pct": result["max_drawdown_pct"],
        "return_pct": result["return_pct"], "walk_forward_oos_pf": (walk or {}).get("oos", {}).get("profit_factor") if walk else None}
    save_state(st)
    audit("backtest_recorded", pair=result["pair"], strategy=result["strategy"], trades=result["trades"], pf=result["profit_factor"])


def approved_pairs(cfg):
    lim, st = L(cfg), load_state()
    ok = []
    for pair, b in st["backtests"].items():
        pf = b["profit_factor"]
        pf = 99 if pf == float("inf") or pf is None and b["trades"] else (pf or 0)
        if b["strategy"] == "mtf_trend" and b["trades"] >= lim.get("min_backtest_trades", 15) and pf >= lim.get("min_backtest_pf", 1.0) \
                and b["max_drawdown_pct"] < lim.get("max_drawdown_pct", 10.0):
            ok.append(pair)
    return ok


def gate(cfg):
    lim, st = L(cfg), load_state()
    ap = approved_pairs(cfg)
    demo = st["demo"]
    checks = [
        {"name": "Backtest passed", "ok": bool(ap), "detail": ("approved pairs: " + ", ".join(ap)) if ap else
         f"run a backtest of mtf_trend (>= {lim['min_backtest_trades']} trades, profit factor >= {lim.get('min_backtest_pf', 1.0)}, "
         f"drawdown < {lim['max_drawdown_pct']}%) for the pair"},
        {"name": "Paper/demo run completed", "ok": demo["trades"] >= lim["min_demo_trades"],
         "detail": f"{demo['trades']} of {lim['min_demo_trades']} closed paper/demo trades (PnL {demo['pnl']:+.2f})"},
        {"name": "Kill switch clear", "ok": not st["killed"], "detail": "kill switch engaged - reset it first" if st["killed"] else "clear"},
    ]
    return {"ok": all(c["ok"] for c in checks), "checks": checks, "phrase": PHRASE, "approved_pairs": ap,
            "live_enabled": st["live_enabled"], "disabled_reason": st.get("disabled_reason", "")}


def enable_live(cfg, phrase):
    g = gate(cfg)
    if (phrase or "").strip() != PHRASE:
        audit("live_enable_refused", reason="wrong confirmation phrase")
        raise TraderError("confirmation phrase does not match")
    if not g["ok"]:
        audit("live_enable_refused", reason="gate not satisfied")
        raise TraderError("gate not satisfied: " + "; ".join(c["name"] for c in g["checks"] if not c["ok"]))
    st = load_state()
    st.update(live_enabled=True, disabled_reason="", hwm=None, day=None, enabled_at=time.time())
    save_state(st)
    audit("live_enabled", by="user via launcher settings")
    return True


def disable_live(reason):
    st = load_state()
    st.update(live_enabled=False, disabled_reason=reason)
    save_state(st)
    audit("live_disabled", reason=reason)


# ------------------------------------------------------------------ risk manager
def in_session(cfg, now=None):
    t = time.gmtime(now or time.time())
    lo, hi = L(cfg).get("session_utc", [7, 20])
    wd = t.tm_wday
    if wd >= 5 or (wd == 4 and t.tm_hour >= 21):
        return False
    return lo <= t.tm_hour < hi


def news_blocked(cfg, pair, now=None):
    """Title of a high-impact event for either currency within +-news_blackout_min minutes of now (UTC), else None."""
    mins = L(cfg).get("news_blackout_min", 30)
    now = now or time.time()
    for e in forex.calendar_for(pair, limit=60):
        if e["impact"] == "High" and abs(now - e["ts"]) <= mins * 60:
            return e["title"]
    return None


def check_new_trade(cfg, broker, st, pair, direction, units, entry, sl, tp, spread_pips, positions, acct, now=None):
    """Hard limits. Returns (ok, [reasons]). Every order must pass ALL of them."""
    lim, why = L(cfg), []
    now = now or time.time()
    if st.get("killed"):
        why.append("kill switch engaged")
    if sl is None or tp is None or (direction == "long" and sl >= entry) or (direction == "short" and sl <= entry):
        why.append("order has no valid stop-loss")
    if st.get("halted_until") and now < st["halted_until"]:
        why.append("daily loss limit hit: trading halted until next UTC day")
    if len(positions) >= int(lim["max_positions"]):
        why.append(f"max {lim['max_positions']} open positions reached")
    if any(p["pair"] == pair for p in positions):
        why.append("a position in this pair is already open (no averaging / grid / adding)")
    lots = units / 100000
    if lots > float(lim["max_lots"]):
        why.append(f"{lots:.2f} lots exceeds cap {lim['max_lots']}")
    if units <= 0:
        why.append("position size is zero")
    if why and (sl is None or tp is None):
        return False, why
    # risk per trade from the stop distance
    try:
        rate = forex._to_quote_ccy_rate(acct["currency"], pair[3:])
    except Exception:
        rate = 1.0 if acct["currency"] == pair[3:] else None
    if rate:
        risk_amt = units * abs(entry - sl) / rate
        if risk_amt > acct["balance"] * float(lim["risk_pct"]) / 100 * 1.05:
            why.append(f"risk {risk_amt:.2f} exceeds {lim['risk_pct']}% of balance")
        try:
            base_rate = forex._to_quote_ccy_rate(acct["currency"], pair[:3])
            notional = sum(p["units"] / base_rate for p in positions) + units / base_rate
            if notional > acct["equity"] * float(lim["max_leverage"]):
                why.append(f"leverage {notional / acct['equity']:.1f}x exceeds cap {lim['max_leverage']}x")
        except Exception:
            pass
    else:
        why.append("cannot convert risk to account currency")
    if spread_pips > float(lim["max_spread_pips"]):
        why.append(f"spread {spread_pips:.1f} pips exceeds {lim['max_spread_pips']}")
    if not in_session(cfg, now):
        why.append("outside the allowed trading session / weekend")
    nb = news_blocked(cfg, pair, now)
    if nb:
        why.append(f"high-impact news window: {nb}")
    last = st.get("last_trade", {}).get(pair)          # anti-martingale: never size up after a loss
    if last and last["pnl"] < 0 and units > last["units"] and acct["balance"] <= last.get("balance", 1e18):
        why.append("no martingale: size would grow after a loss")
    return (not why), why


# ------------------------------------------------------------------ dashboard
def dashboard(cfg, broker=None):
    rows = [r for r in trades()]
    live = [r for r in rows if r.get("mode") == "live"]
    def stats(rs):
        pnls = [r["pnl"] for r in rs]
        gp, gl = sum(x for x in pnls if x > 0), -sum(x for x in pnls if x <= 0)
        eq, peak, mdd = 0.0, 0.0, 0.0
        for x in pnls:
            eq += x
            peak = max(peak, eq)
            mdd = max(mdd, peak - eq)
        return {"trades": len(rs), "pnl": round(sum(pnls), 2), "win_rate": round(sum(1 for x in pnls if x > 0) / len(pnls) * 100, 1) if pnls else 0.0,
                "profit_factor": round(gp / gl, 2) if gl > 0 else None, "max_drawdown": round(mdd, 2)}
    today = time.strftime("%Y-%m-%d", time.gmtime())
    t_rows = [r for r in rows if time.strftime("%Y-%m-%d", time.gmtime(r["time"])) == today]
    st = load_state()
    return {"all": stats(rows), "live": stats(live), "today": stats(t_rows), "state": {k: st.get(k) for k in
            ("live_enabled", "killed", "halted_until", "disabled_reason", "hwm", "day_start_equity")},
            "limits": L(cfg), "gate": gate(cfg), "agent": AGENT.status(), "audit": audit_tail(25),
            "account": getattr(AGENT, "last_account", None), "positions": getattr(AGENT, "last_positions", [])}


# ------------------------------------------------------------------ the agent loop
class Agent:
    def __init__(self):
        self.thread, self.stop_ev, self.broker, self.cfg = None, threading.Event(), None, None
        self.pairs, self.ticks, self.last_error, self.last_account, self.last_positions = [], 0, "", None, []
        self.known = {}
        self.started = 0

    def status(self):
        return {"running": bool(self.thread and self.thread.is_alive()), "broker": getattr(self.broker, "name", None),
                "mode": getattr(self.broker, "mode", None), "pairs": self.pairs, "ticks": self.ticks, "last_error": self.last_error}

    def start(self, cfg, kind="paper", pairs=None, veto=None):
        if self.thread and self.thread.is_alive():
            raise TraderError("agent already running")
        st = load_state()
        if st["killed"]:
            raise TraderError("kill switch engaged - reset it first")
        broker = make_broker(kind, cfg)
        if broker.mode == "live" and not st["live_enabled"]:
            audit("start_refused", broker=broker.name, reason="live account but live mode is off")
            raise TraderError("this is a LIVE account and live mode is OFF. Use a paper/demo account, or enable live mode in settings")
        if broker.mode == "live" and not gate(cfg)["ok"]:
            raise TraderError("live gate no longer satisfied")
        self.broker, self.cfg, self.stop_ev = broker, cfg, threading.Event()
        want = pairs or cfg["engines"]["forex"]["pairs"]
        if broker.mode == "live":
            want = [p for p in want if p in approved_pairs(cfg)]
            if not want:
                raise TraderError("none of the selected pairs has an approved backtest")
        self.pairs, self.ticks, self.last_error, self.started = [forex.norm_pair(p) for p in want], 0, "", time.time()
        self.known = {p["id"]: p for p in broker.positions()}
        self.veto = veto
        audit("agent_start", broker=broker.name, mode=broker.mode, pairs=self.pairs)
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def stop(self, reason="user"):
        self.stop_ev.set()
        audit("agent_stop", reason=reason)

    def _loop(self):
        while not self.stop_ev.is_set():
            try:
                self.tick()
                self.last_error = ""
            except Exception as e:
                self.last_error = config.redact(f"{type(e).__name__}: {e}")[:200]
                audit("tick_error", error=self.last_error)
            self.stop_ev.wait(float(L(self.cfg).get("tick_seconds", 60)))

    # one decision cycle; public so tests can drive it deterministically
    def tick(self, now=None):
        cfg, b = self.cfg, self.broker
        now = now or time.time()
        lim, st = L(cfg), load_state()
        if st["killed"]:
            self.stop("killed")
            return
        acct = b.account()
        self.last_account = acct
        positions = b.positions()
        self.last_positions = positions
        day = time.strftime("%Y-%m-%d", time.gmtime(now))
        if st.get("day") != day:
            st.update(day=day, day_start_equity=acct["equity"])
            if st.get("halted_until") and now >= st["halted_until"]:
                st["halted_until"] = None
                audit("daily_halt_cleared")
        st["hwm"] = max(st.get("hwm") or acct["equity"], acct["equity"])
        # record closed trades
        ids_now = {p["id"] for p in positions}
        closed = [i for i in self.known if i not in ids_now]
        if closed:
            for r in b.closed_since(self.started - 5):
                if r["id"] in closed:
                    rec = {**r, "mode": b.mode, "broker": b.name}
                    log_trade(rec)
                    st.setdefault("last_trade", {})[r["pair"]] = {"pnl": r["pnl"], "units": r.get("units", 0), "balance": acct["balance"]}
                    if b.mode != "live":
                        st["demo"]["trades"] += 1
                        st["demo"]["pnl"] = round(st["demo"]["pnl"] + r["pnl"], 2)
                        st["demo"]["since"] = st["demo"]["since"] or time.time()
                    audit("trade_closed", **{k: rec[k] for k in ("id", "pair", "pnl", "mode")})
        self.known = {p["id"]: p for p in positions}
        # drawdown kill / daily loss halt (live and demo alike so the behaviour is rehearsed before going live)
        dd = (st["hwm"] - acct["equity"]) / st["hwm"] * 100 if st["hwm"] else 0
        day_loss = (st["day_start_equity"] - acct["equity"]) / st["day_start_equity"] * 100 if st.get("day_start_equity") else 0
        if dd >= float(lim["max_drawdown_pct"]):
            audit("max_drawdown_kill", drawdown_pct=round(dd, 2))
            n = b.close_all()
            save_state(st)
            disable_live(f"max drawdown {dd:.1f}% reached; closed {n} positions")
            self.stop("max drawdown")
            return
        if day_loss >= float(lim["daily_loss_pct"]) and not st.get("halted_until"):
            nxt = (int(now // 86400) + 1) * 86400
            st["halted_until"] = nxt
            audit("daily_loss_halt", loss_pct=round(day_loss, 2), until=nxt)
        save_state(st)
        # manage open positions: move SL to breakeven after +1R
        for p in positions:
            if p["sl"] is None:
                audit("position_without_sl", id=p["id"], pair=p["pair"])
                continue
            r = abs(p["entry"] - p["sl"])
            bid, ask = b.price(p["pair"])
            px = bid if p["direction"] == "long" else ask
            moved = (px - p["entry"]) if p["direction"] == "long" else (p["entry"] - px)
            at_be = (p["sl"] >= p["entry"]) if p["direction"] == "long" else (p["sl"] <= p["entry"])
            if not at_be and r > 0 and moved >= float(lim.get("breakeven_at_r", 1.0)) * r:
                new = p["entry"] + (forex.pip_size(p["pair"]) if p["direction"] == "long" else -forex.pip_size(p["pair"]))
                try:
                    b.set_sl(p["id"], new)
                    audit("breakeven", id=p["id"], pair=p["pair"], new_sl=new)
                except Exception as e:
                    audit("breakeven_failed", id=p["id"], error=str(e)[:150])
        if st.get("halted_until") and now < st["halted_until"]:
            return
        # look for new entries once per new closed hourly candle
        for pair in self.pairs:
            cs, _ = forex.candles(pair, "1h", 700)
            closed_cs = cs[:-1]                                  # last bar is still forming
            if len(closed_cs) < 300 or st["last_candle"].get(pair) == closed_cs[-1]["t"]:
                continue
            st["last_candle"][pair] = closed_cs[-1]["t"]
            save_state(st)
            sig = forex._signals("mtf_trend", closed_cs, {})[-1]
            if sig == 0:
                audit("decision", pair=pair, action="no signal")
                continue
            direction = "long" if sig == 1 else "short"
            ind = forex.indicators(closed_cs)
            a = ind["atr14"]
            bid, ask = b.price(pair)
            entry = ask if direction == "long" else bid
            slm, tpm = cfg["engines"]["forex"]["sl_atr"], cfg["engines"]["forex"]["tp_atr"]
            sl = entry - (1 if sig == 1 else -1) * slm * a
            tp = entry + (1 if sig == 1 else -1) * tpm * a
            size = forex.position_size(pair, acct["balance"], float(lim["risk_pct"]), entry, sl, acct["currency"])
            spread = (ask - bid) / forex.pip_size(pair)
            ok, why = check_new_trade(cfg, b, st, pair, direction, size["units"], entry, sl, tp, spread, positions, acct, now)
            if ok and lim.get("llm_veto") and self.veto:
                try:
                    v = self.veto(pair, direction)
                except Exception as e:
                    v = (True, f"veto check failed ({str(e)[:80]}); skipping trade")
                if v and v[0]:
                    ok, why = False, ["LLM news veto: " + v[1]]
            if not ok:
                audit("decision", pair=pair, action="blocked", direction=direction, reasons=why)
                continue
            if b.mode == "live" and cfg.get("phone", {}).get("confirm_live_trades"):         # every live order waits for an OK on the Full-control phone
                from . import phone
                desc = f"{direction.upper()} {size['units']} units {pair} at about {entry:.5f}, stop {sl:.5f}, target {tp:.5f}"
                if not phone.request_live_approval(desc):
                    audit("order_skipped", pair=pair, direction=direction, reason="not approved on the phone (denied, timed out or no phone)")
                    continue
                audit("order_approved_on_phone", pair=pair, direction=direction)
            try:
                oid = b.open(pair, direction, size["units"], sl, tp)
                audit("order_placed", pair=pair, direction=direction, units=size["units"], entry=entry, sl=sl, tp=tp, id=oid,
                      broker=b.name, mode=b.mode, risk_pct=lim["risk_pct"])
                positions = b.positions()
                self.known = {p["id"]: p for p in positions}
            except Exception as e:
                audit("order_failed", pair=pair, direction=direction, error=config.redact(str(e))[:200])


AGENT = Agent()


def kill(cfg, reason="kill switch"):
    """One click: close every position, stop the agent, disable live mode and latch the kill flag."""
    AGENT.stop(reason)
    n, err = 0, ""
    b = AGENT.broker
    try:
        if b is None:
            for kind in ("oanda", "mt5"):
                try:
                    bb = make_broker(kind, cfg)
                    n += bb.close_all()
                except Exception:
                    pass
        else:
            n = b.close_all()
    except Exception as e:
        err = str(e)[:150]
    st = load_state()
    st.update(killed=True, live_enabled=False, disabled_reason="kill switch")
    save_state(st)
    audit("KILL_SWITCH", closed=n, error=err)
    return {"closed": n, "error": err}


def reset_kill():
    st = load_state()
    st["killed"] = False
    save_state(st)
    audit("kill_reset")
