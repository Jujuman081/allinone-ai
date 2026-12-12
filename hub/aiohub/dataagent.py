"""Data Analyst agent (v2.9): CSV / TSV / XLSX / JSON -> profile, group-by tables, SVG charts and plain-English insights.
All numbers are computed in code (stdlib only); the language model only writes the commentary from those numbers."""
import csv, io, json, os, re, statistics, zipfile
import xml.etree.ElementTree as ET
from . import agentkit, llm

AGG_RE = re.compile(r"\b(sum|total|average|avg|mean|count|number|max|maximum|highest|min|minimum|lowest)\b(?: of)?\s+(?:the\s+)?([\w %/.-]+?)\s+(?:by|per|for each|grouped by)\s+([\w %/.-]+?)(?:\s+(?:in|from|as|and)\b|[?.!,]|$)", re.I)
AGG = {"sum": "sum", "total": "sum", "average": "mean", "avg": "mean", "mean": "mean", "count": "count", "number": "count",
       "max": "max", "maximum": "max", "highest": "max", "min": "min", "minimum": "min", "lowest": "min"}


class DataError(Exception):
    pass


def _xlsx(path):
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(path) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns):
                shared.append("".join(t.text or "" for t in si.iter("{%s}t" % ns["m"])))
        sheet = sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
        if not sheet:
            raise DataError("no worksheet in that file")
        rows = []
        for r in ET.fromstring(z.read(sheet[0])).iter("{%s}row" % ns["m"]):
            row = {}
            for c in r.findall("m:c", ns):
                ref = re.match(r"([A-Z]+)", c.get("r", "A")).group(1)
                col = 0
                for ch in ref:
                    col = col * 26 + ord(ch) - 64
                v = c.find("m:v", ns)
                isv = c.find("m:is", ns)
                val = (shared[int(v.text)] if c.get("t") == "s" and v is not None else v.text if v is not None else
                       "".join(t.text or "" for t in isv.iter("{%s}t" % ns["m"])) if isv is not None else "")
                row[col - 1] = val or ""
            if row:
                rows.append([row.get(i, "") for i in range(max(row) + 1)])
    return rows


def load(path):
    """-> (headers, rows) with rows as lists of strings."""
    ext = path.rsplit(".", 1)[-1].lower()
    if ext == "xlsx":
        raw = _xlsx(path)
    elif ext == "json":
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
        d = d.get("data", d) if isinstance(d, dict) else d
        if not isinstance(d, list) or not d or not isinstance(d[0], dict):
            raise DataError("JSON must be a list of records")
        hdr = list(dict.fromkeys(k for r in d for k in r))
        return hdr, [[("" if r.get(k) is None else str(r.get(k))) for k in hdr] for r in d]
    else:
        with open(path, encoding="utf-8-sig", errors="replace") as fh:
            txt = fh.read()
        try:
            dia = csv.Sniffer().sniff(txt[:4096], delimiters=",;\t|")
        except csv.Error:
            dia = csv.excel_tab if ext == "tsv" else csv.excel
        raw = [r for r in csv.reader(io.StringIO(txt), dia) if any(x.strip() for x in r)]
    if not raw:
        raise DataError("the file is empty")
    hdr = [h.strip() or f"col{i + 1}" for i, h in enumerate(raw[0])]
    rows = [(r + [""] * len(hdr))[:len(hdr)] for r in raw[1:]]
    return hdr, rows


def num(s):
    s = str(s).strip().replace("\u20a6", "").replace("$", "").replace("\u00a3", "").replace("\u20ac", "").replace(",", "").replace("NGN", "").strip()
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()%")
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


DATE_RE = re.compile(r"^\d{4}-\d{1,2}-\d{1,2}|^\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}$")


def profile(hdr, rows):
    cols = []
    for i, h in enumerate(hdr):
        vals = [r[i] for r in rows if str(r[i]).strip()]
        nums = [v for v in (num(x) for x in vals) if v is not None]
        c = {"name": h, "missing": len(rows) - len(vals)}
        if vals and len(nums) >= 0.8 * len(vals):
            c.update(type="number", sum=round(sum(nums), 4), mean=round(statistics.fmean(nums), 4), median=statistics.median(nums), min=min(nums), max=max(nums))
        elif vals and sum(1 for v in vals if DATE_RE.match(v.strip())) >= 0.8 * len(vals):
            c.update(type="date", first=min(vals), last=max(vals))
        else:
            cnt = {}
            for v in vals:
                cnt[v] = cnt.get(v, 0) + 1
            c.update(type="text", unique=len(cnt), top=sorted(cnt.items(), key=lambda kv: -kv[1])[:5])
        cols.append(c)
    return {"rows": len(rows), "columns": cols}


def _col(hdr, name):
    n = (name or "").strip().lower()
    for h in hdr:
        if h.lower() == n:
            return h
    for h in hdr:
        if n and (n in h.lower() or h.lower() in n):
            return h
    return None


def group(hdr, rows, by, value, agg="sum"):
    bi = hdr.index(by)
    vi = hdr.index(value) if value in hdr else None
    acc = {}
    for r in rows:
        k = r[bi].strip() or "(blank)"
        v = num(r[vi]) if vi is not None else 1.0
        if v is None and agg != "count":
            continue
        acc.setdefault(k, []).append(v if v is not None else 1.0)
    f = {"sum": sum, "mean": statistics.fmean, "count": len, "max": max, "min": min}[agg]
    out = sorted(((k, round(f(v), 4)) for k, v in acc.items()), key=lambda kv: -kv[1])
    return out


def pick_plan(hdr, prof, task):
    m = AGG_RE.search(task or "")
    if m:
        by, val = _col(hdr, m.group(3)), _col(hdr, m.group(2))
        agg = AGG[m.group(1).lower()]
        if by and (val or agg == "count"):
            return {"by": by, "value": val or by, "agg": agg}
    types = {c["name"]: c["type"] for c in prof["columns"]}
    numc = [h for h in hdr if types[h] == "number"]
    textc = [h for h in hdr if types[h] == "text" and 1 < dict((c["name"], c.get("unique", 0)) for c in prof["columns"])[h] <= 50]
    datec = [h for h in hdr if types[h] == "date"]
    for h in hdr:                                         # a column the user named
        if re.search(r"\b" + re.escape(h.lower()) + r"\b", (task or "").lower()) and h in textc and numc:
            return {"by": h, "value": numc[0], "agg": "sum"}
    if datec and numc:
        return {"by": datec[0], "value": numc[0], "agg": "sum", "chart": "line", "sort": "key"}
    if textc and numc:
        return {"by": textc[0], "value": numc[0], "agg": "sum"}
    if textc:
        return {"by": textc[0], "value": textc[0], "agg": "count"}
    return None


def analyse(cfg, path, task="", insights=True):
    hdr, rows = load(path)
    prof = profile(hdr, rows)
    plan = pick_plan(hdr, prof, task)
    res = {"file": os.path.basename(path), "profile": prof, "plan": plan, "table": [], "chart": None, "table_file": None}
    if plan:
        tab = group(hdr, rows, plan["by"], plan["value"], plan["agg"])
        if plan.get("sort") == "key":
            tab = sorted(tab)
        res["table"] = tab
        title = f"{plan['agg']} of {plan['value']} by {plan['by']}" if plan["agg"] != "count" else f"count by {plan['by']}"
        res["chart"] = agentkit.svg_chart(title, [k for k, _ in tab[:30]], [v for _, v in tab[:30]], plan.get("chart", "bar"))
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow([plan["by"], title])
        w.writerows(tab)
        res["table_file"] = agentkit.save_text("table", "csv", buf.getvalue())
    if insights:
        facts = json.dumps({"profile": prof, "plan": plan, "table_top": res["table"][:15]}, default=str)[:6000]
        try:
            r = llm.complete(cfg, "data", [{"role": "system", "content": "You are a careful data analyst. Using ONLY the computed numbers given, write 3-5 short "
                                                                          "bullet insights for the user (trends, biggest/smallest groups, data-quality issues). Never invent numbers."},
                                           {"role": "user", "content": f"Request: {task}\nComputed facts: {facts}"}], max_tokens=400)
            res["insights"], res["via"], res["model"] = r["text"].strip(), r.get("via", "local"), r.get("model", "-")
        except Exception as e:
            res["insights"], res["via"], res["model"] = "", "local", "-"
            res["note"] = "no model for commentary (" + type(e).__name__ + "); numbers below are computed directly"
    return res


def report_text(res):
    p = res["profile"]
    lines = [f"**{res['file']}**: {p['rows']} rows, {len(p['columns'])} columns."]
    for c in p["columns"][:12]:
        if c["type"] == "number":
            lines.append(f"- {c['name']} (number): sum {agentkit._fmt(c['sum'])}, mean {agentkit._fmt(c['mean'])}, min {agentkit._fmt(c['min'])}, max {agentkit._fmt(c['max'])}" + (f", {c['missing']} missing" if c["missing"] else ""))
        elif c["type"] == "date":
            lines.append(f"- {c['name']} (date): {c['first']} to {c['last']}")
        else:
            lines.append(f"- {c['name']} (text): {c['unique']} distinct" + (f", top: {c['top'][0][0]} ({c['top'][0][1]})" if c.get("top") else ""))
    if res["table"]:
        pl = res["plan"]
        lines.append(f"\n{pl['agg']} of {pl['value']} by {pl['by']}:")
        lines += [f"| {k} | {agentkit._fmt(v)} |" for k, v in res["table"][:10]]
        lines.append(f"\nFull table: {res['table_file']} · chart: {res['chart']}")
    if res.get("insights"):
        lines.append("\nInsights:\n" + res["insights"])
    if res.get("note"):
        lines.append("\n(" + res["note"] + ")")
    return "\n".join(lines)


def run(cfg, task, session, skill=None, req=None):
    paths = agentkit.find_files(task, {"csv", "tsv", "xlsx", "json"})
    if not paths:
        return {"text": "Which file should I analyse? Name a CSV, Excel (.xlsx) or JSON file, e.g. \"analyse sales.csv: total amount by region\". "
                        "Put it in your workspace, Documents or Downloads folder, or give the full path.", "via": "-", "model": "-"}
    try:
        res = analyse(cfg, paths[0], task)
    except (DataError, OSError, ValueError, zipfile.BadZipFile) as e:
        return {"text": f"I couldn't read {os.path.basename(paths[0])}: {e}", "via": "error", "model": "-"}
    return {"text": report_text(res), "via": res.get("via", "local"), "model": res.get("model", "-"),
            "images_out": [res["chart"]] if res["chart"] else [], "files_out": [res["table_file"]] if res["table_file"] else []}
