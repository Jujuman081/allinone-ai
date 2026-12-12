"""Budget & Expense tracker agent (v2.9): log spending and income in plain English (naira by default), monthly budgets,
reports with charts, CSV export. Local file only (data/budget/ledger.json); never connects to a bank. Removing an entry needs approval."""
import csv, io, json, os, re, datetime as dt
from . import agentkit, config

NAIRA = "\u20a6"
CATS = {"food": r"food|lunch|dinner|breakfast|groceries|grocery|restaurant|chop|rice|bread|market|suya|eat",
        "transport": r"fuel|petrol|diesel|transport|bus|uber|bolt|taxi|keke|okada|fare|danfo|car|mechanic",
        "data & airtime": r"data|airtime|recharge|subscription|internet|wifi|mtn|glo|airtel|9mobile|dstv|gotv|netflix|showmax",
        "bills": r"rent|electricity|nepa|light bill|prepaid|water|gas|bill|tokens?",
        "health": r"hospital|drugs?|medicine|pharmacy|clinic|doctor|health",
        "school": r"school|fees|tuition|books?|course|exam",
        "family": r"family|mum|mom|dad|wife|husband|kids?|children|sister|brother|gift|church|mosque|offering|tithe",
        "business": r"business|stock|inventory|supplier|shop|server|hosting|domain|ads?|marketing",
        "savings": r"savings?|invest\w*|piggyvest|cowrywise",
        "fun": r"movie|cinema|party|club|game|outing|drinks?|beer"}
AMT = r"(?:\u20a6|ngn|\$|usd)?\s*(\d[\d,]*(?:\.\d+)?)\s*(k|m|million|thousand)?\b\s*(naira|ngn|dollars?|usd)?"


def _path():
    return os.path.join(config.root(), "data", "budget", "ledger.json")


def load():
    try:
        return json.load(open(_path(), encoding="utf-8"))
    except (OSError, ValueError):
        return {"entries": [], "budgets": {}, "next": 1}


def save(d):
    os.makedirs(os.path.dirname(_path()), exist_ok=True)
    tmp = _path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, _path())


def amount(text):
    m = re.search(AMT, text, re.I)
    if not m:
        return None, "NGN"
    v = float(m.group(1).replace(",", ""))
    mult = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6}.get((m.group(2) or "").lower(), 1)
    ccy = "USD" if re.search(r"\$|usd|dollar", m.group(0), re.I) else "NGN"
    return v * mult, ccy


def category(text):
    for c, rx in CATS.items():
        if re.search(r"\b(" + rx + r")\b", text, re.I):
            return c
    return "other"


def _date(text, today=None):
    today = today or dt.date.today()
    if re.search(r"\byesterday\b", text, re.I):
        return (today - dt.timedelta(days=1)).isoformat()
    m = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", text)
    return m.group(1) if m else today.isoformat()


def add(text, today=None):
    v, ccy = amount(text)
    if not v:
        raise ValueError("no amount found")
    d = load()
    kind = "income" if re.search(r"\b(received|got paid|earned|income|salary|sold|profit|was paid)\b", text, re.I) else "expense"
    note = re.sub(r"\s+", " ", re.sub(AMT, "", text, count=1, flags=re.I)).strip(" .")[:120]
    e = {"id": d["next"], "date": _date(text, today), "amount": round(v, 2), "currency": ccy, "type": kind,
         "category": "income" if kind == "income" else category(text), "note": note}
    d["entries"].append(e)
    d["next"] += 1
    save(d)
    return e


def report(month=None, chart=True):
    d = load()
    month = month or dt.date.today().strftime("%Y-%m")
    es = [e for e in d["entries"] if e["date"].startswith(month)]
    spent, inc, by = 0.0, 0.0, {}
    for e in es:
        if e["currency"] != "NGN":
            continue
        if e["type"] == "income":
            inc += e["amount"]
        else:
            spent += e["amount"]
            by[e["category"]] = by.get(e["category"], 0) + e["amount"]
    lines = [f"**{month}**: spent {NAIRA}{spent:,.0f}, income {NAIRA}{inc:,.0f}, balance {NAIRA}{inc - spent:,.0f} ({len(es)} entries)."]
    for c, v in sorted(by.items(), key=lambda kv: -kv[1]):
        b = d["budgets"].get(c)
        extra = ""
        if b:
            extra = f" of {NAIRA}{b:,.0f} budget" + (" **OVER**" if v > b else f" ({v / b * 100:.0f}%)")
        lines.append(f"- {c}: {NAIRA}{v:,.0f}{extra}")
    usd_spent = sum(e["amount"] for e in es if e["currency"] == "USD" and e["type"] == "expense")
    if usd_spent:
        lines.append(f"(plus USD {usd_spent:,.2f} spent, not converted)")
    img = agentkit.svg_chart(f"Spending by category {month} (NGN)", list(by), list(by.values())) if chart and by else None
    return "\n".join(lines), img, {"spent": spent, "income": inc, "by": by}


def export_csv():
    d = load()
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["id", "date", "type", "category", "amount", "currency", "note"])
    w.writeheader()
    w.writerows(d["entries"])
    return agentkit.save_text("budget", "csv", buf.getvalue())


def remove_entry(eid):
    d = load()
    before = len(d["entries"])
    d["entries"] = [e for e in d["entries"] if e["id"] != eid]
    save(d)
    return before != len(d["entries"])


def run(cfg, task, session, skill=None, req=None):
    t = (task or "").strip()
    low = t.lower()
    if re.search(r"\b(bank login|bvn|card number|cvv|internet banking password|connect (my )?bank)\b", low):
        return {"text": "The budget tracker never connects to banks and doesn't need card numbers, BVN or passwords. Just tell me what you spent or received.", "via": "guard", "model": "-"}
    m = re.search(r"\b(?:remove|delete|undo)\b.{0,20}?(?:entry\s*#?\s*(\d+)|(last)\b)", low)
    if m:
        d = load()
        e = next((x for x in d["entries"] if x["id"] == int(m.group(1))), None) if m.group(1) else (d["entries"][-1] if d["entries"] else None)
        if not e:
            return {"text": "I couldn't find that entry.", "via": "local", "model": "-"}
        s = f"#{e['id']} {e['date']} {e['type']} {e['currency']} {e['amount']:,.2f} {e['category']} - {e['note']}"
        return {"text": f"Remove this entry from your budget?\n{s}\nUse Approve or Deny below. Nothing has been removed yet.", "via": "local", "model": "-",
                "confirm": agentkit.confirm_card("budget_remove", {"id": e["id"]}, s, "removes a budget entry")}
    if re.search(r"\b(budget|limit)\b", low) and re.search(r"\b(set|budget (of|for)|limit (of|for)|\w+ budget (to|is|of))\b", low) and amount(t)[0]:
        v, _ = amount(t)
        cat = category(t)
        d = load()
        d["budgets"][cat] = v
        save(d)
        return {"text": f"Monthly budget for {cat}: {NAIRA}{v:,.0f}. I'll show progress in your report.", "via": "local", "model": "-"}
    if re.search(r"\b(export|csv|spreadsheet)\b", low):
        n = export_csv()
        return {"text": f"Exported {len(load()['entries'])} entries to {n}. Open it in Excel or ask the Data Analyst to chart it.", "via": "local",
                "model": "-", "files_out": [n]}
    if re.search(r"\b(report|summary|how much|total|spending|overview|breakdown|balance)\b", low) and not re.search(r"\b(spent|paid|bought)\s+\S*\d", low):
        mm = re.search(r"\b(\d{4}-\d{2})\b", low)
        month = mm.group(1) if mm else ((dt.date.today().replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m") if "last month" in low else None)
        txt, img, _ = report(month)
        return {"text": txt, "via": "local", "model": "-", "images_out": [img] if img else []}
    try:
        e = add(t)
    except ValueError:
        return {"text": f"Tell me what you spent or received, e.g. \"spent 5k on fuel\", \"paid {NAIRA}12,500 for data yesterday\", \"received 200k salary\", "
                        "or ask \"budget report\", \"set food budget to 60k\", \"export budget\".", "via": "-", "model": "-"}
    sym = NAIRA if e["currency"] == "NGN" else "USD "
    return {"text": f"Logged #{e['id']}: {e['type']} {sym}{e['amount']:,.2f} · {e['category']} · {e['date']}"
                    + (f" ({e['note']})" if e["note"] else "") + ". Say \"undo last entry\" if that's wrong.", "via": "local", "model": "-"}
