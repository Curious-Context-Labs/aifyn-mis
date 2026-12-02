#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MIS engine (v2) - turns the cached Tally data into management numbers.

Reads ONLY local files written by the connector (tally_exports\\...):
  * ledger masters with opening + closing balances (always available)
  * bank/cash voucher lines           (snapshot "cashflow_entries", if pulled)
  * P&L ledger statements             (snapshot "ledger_txns", if pulled)
  * optional Day Book XML exports     (tally_exports\\daybook\\*.xml)
  * optional pipeline.csv             (orders / tenders not yet billed)

Nothing here talks to the internet. Standard library only.
Tally sign convention everywhere: negative = Debit, positive = Credit.
"""
import os, re, csv, json, datetime as dt
from collections import defaultdict

import mis_legacy as mis  # parsing + bucket rules (same folder)

HERE = os.path.dirname(os.path.abspath(__file__))
EXPORT_DIR = mis.EXPORT_DIR
COMPANIES_DIR = mis.COMPANIES_DIR
DAYBOOK_DIR = os.path.join(EXPORT_DIR, "daybook")
PIPELINE_FILE = os.path.join(HERE, "pipeline.csv")

SPINE = ("bank", "cash", "deposits")
PNL_BUCKETS = ("sales", "purchases", "expenses", "other_income")


# ------------------------------------------------------------------ formatting
def inr_full(n):
    """1234567.8 -> '12,34,568' (Indian grouping, no symbol)."""
    n = int(round(n or 0))
    neg = n < 0
    s = str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return ("-" if neg else "") + s


def inr(n, symbol=True):
    """THE money format for every screen, Telegram, briefs and the log: '₹12.34 crore' / '₹5.60 lakh' /
    '₹45,000' (Indian grouping). Units are always written out - never 'Cr' (reads as Credit), 'L', 'Lac' or 'K'."""
    v = float(n or 0)
    neg = v < 0
    a = abs(v)
    s = inr_unit(a)
    return ("-" if neg else "") + ("\u20b9" if symbol else "") + s


def inr_unit(a, dp_crore=2, dp_lakh=2):
    """Positive amount without the ₹ sign: '12.34 crore', '5.60 lakh', '45,000'."""
    if a >= 1e7:
        return f"{a/1e7:,.{dp_crore}f} crore"
    if a >= 1e5:
        return f"{a/1e5:,.{dp_lakh}f} lakh"
    return inr_full(a)


def amount_unit(vmax):
    """Common unit for a set of chart figures: (divisor, word) - (1e7, 'crore'), (1e5, 'lakh') or (1, '')."""
    vmax = abs(vmax or 0)
    return (1e7, "crore") if vmax >= 1e7 else (1e5, "lakh") if vmax >= 1e5 else (1, "")


def d8(s):
    """'20250401' / '2025-04-01' -> date or None."""
    s = re.sub(r"[^0-9]", "", str(s or ""))
    if len(s) != 8:
        return None
    try:
        return dt.date(int(s[:4]), int(s[4:6]), int(s[6:8]))
    except ValueError:
        return None


def ds(d):
    return d.strftime("%Y%m%d")


def nice_date(d):
    return d.strftime("%d %b %Y").lstrip("0") if d else ""


def fy_of(d):
    y = d.year if d.month >= 4 else d.year - 1
    return dt.date(y, 4, 1), dt.date(y + 1, 3, 31)


def fy_label(d):
    a, b = fy_of(d)
    return f"FY {a.year}-{str(b.year)[2:]}"


# ------------------------------------------------------------------ loading
def _company_sources(company_file=None):
    """Return dict with raw data for one company (snapshot or main cache)."""
    if company_file:
        path = os.path.join(COMPANIES_DIR, os.path.basename(company_file))
        if not os.path.exists(path):
            return None
        d = json.load(open(path, encoding="utf-8"))
        return {"company": d.get("company", company_file), "pulled": d.get("pulled", ""),
                "from": d.get("from", ""), "to": d.get("to", ""),
                "groups_xml": d.get("groups_xml", ""), "ledgers_xml": d.get("ledgers_xml", ""),
                "cashflow_entries": d.get("cashflow_entries", []) or [],
                "ledger_txns": d.get("ledger_txns", []) or [], "file": company_file}
    gx, lx, company, pulled, frm, to = mis.load_company_data(None)
    return {"company": company, "pulled": pulled, "from": frm, "to": to,
            "groups_xml": gx, "ledgers_xml": lx,
            "cashflow_entries": mis.load_cashflow_entries(None) or [],
            "ledger_txns": _load_json(os.path.join(EXPORT_DIR, "_ledger_txns.json"), []),
            "file": ""}


def _load_json(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return default


def _norm(s):
    s = (s or "").lower().replace("&", " and ")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


# ------------------------------------------------------------------ day book (optional)
def _parse_daybook_text(text):
    """Full vouchers from a Tally Day Book / Vouchers XML export.
    Returns [{date, vtype, vno, narration, entries:[{ledger, amount}]}]."""
    root = mis._root(text)
    out = []
    for v in root.iter("VOUCHER"):
        if (v.findtext("ISCANCELLED") or "").strip().lower() == "yes":
            continue
        if (v.findtext("ISOPTIONAL") or "").strip().lower() == "yes":
            continue
        date = mis.clean(v.findtext("DATE"))
        vtype = mis.clean(v.findtext("VOUCHERTYPENAME") or v.get("VCHTYPE") or "")
        vno = mis.clean(v.findtext("VOUCHERNUMBER"))
        narr = mis.clean(v.findtext("NARRATION"))
        entries = []
        for el in v.iter():
            if el.tag in ("ALLLEDGERENTRIES.LIST", "LEDGERENTRIES.LIST", "ACCOUNTINGALLOCATIONS.LIST"):
                ln = mis.clean(el.findtext("LEDGERNAME"))
                amt = mis._num(el.findtext("AMOUNT"))
                if ln and amt:
                    entries.append({"ledger": ln, "amount": amt})
        if date and entries:
            out.append({"date": re.sub(r"[^0-9]", "", date)[:8], "vtype": vtype, "vno": vno,
                        "narration": narr, "entries": entries})
    return out


_DAYBOOK_CACHE = {}


def load_daybooks():
    """{normalised company hint or '' : [vouchers]} from tally_exports/daybook/*.xml.
    File name should start with (part of) the company name; with a single
    company any file is used."""
    out = defaultdict(list)
    if not os.path.isdir(DAYBOOK_DIR):
        return out
    for fn in sorted(os.listdir(DAYBOOK_DIR)):
        if not fn.lower().endswith(".xml"):
            continue
        p = os.path.join(DAYBOOK_DIR, fn)
        key = (p, os.path.getmtime(p), os.path.getsize(p))
        if key not in _DAYBOOK_CACHE:
            raw = open(p, "rb").read()
            if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
                txt = raw.decode("utf-16", "replace")
            else:
                txt = raw.decode("utf-8", "replace")
            try:
                _DAYBOOK_CACHE[key] = _parse_daybook_text(txt)
            except Exception:
                _DAYBOOK_CACHE[key] = []
        out[_norm(os.path.splitext(fn)[0])].extend(_DAYBOOK_CACHE[key])
    return out


def _daybook_for(company, n_companies):
    books = load_daybooks()
    if not books:
        return []
    cn = _norm(company)
    got = []
    for hint, vs in books.items():
        h = hint.replace("daybook", "").strip()
        if (h and (h in cn or cn.startswith(h[:12]))) or (n_companies == 1):
            got.extend(vs)
    return got


# ------------------------------------------------------------------ model
def build_model(company_file=None, files=None):
    """Load one company (company_file / main cache) or several (files=list)."""
    if files:
        srcs = [_company_sources(f) for f in files]
    else:
        srcs = [_company_sources(company_file)]
    srcs = [s for s in srcs if s and s.get("ledgers_xml")]
    if not srcs:
        return {"error": "No data yet. Fetch a company from the Connector Panel first."}

    ledgers, lines = [], []
    froms, tos, pulled = [], [], []
    for s in srcs:
        gmap = mis.parse_groups(s["groups_xml"])
        led = mis.parse_ledgers(s["ledgers_xml"])
        bmap = {}
        for l in led:
            b = mis.bucket_of_ledger(l, gmap)
            bmap[l["name"]] = b
            ledgers.append({"company": s["company"], "name": l["name"], "parent": l["parent"],
                            "bucket": b, "opening": l["opening"], "closing": l["closing"]})
        spine = {n for n, b in bmap.items() if b in SPINE}
        if d8(s["from"]): froms.append(d8(s["from"]))
        if d8(s["to"]): tos.append(d8(s["to"]))
        if s["pulled"]: pulled.append(s["pulled"])

        seen = set()

        def add(line):
            k = (line["date"], line["vtype"], line["vno"], line["ledger"], round(line["amount"]))
            if k in seen:
                return
            seen.add(k)
            line["company"] = s["company"]
            lines.append(line)

        daybook = _daybook_for(s["company"], len(srcs))
        if daybook:
            for v in daybook:
                ents = v["entries"]
                has_spine = any(e["ledger"] in spine for e in ents)
                nonsp = [e for e in ents if e["ledger"] not in spine]
                for e in ents:
                    if e["ledger"] in spine:
                        continue
                    opp = [x for x in ents if (x["amount"] > 0) != (e["amount"] > 0)]
                    counter = max(opp, key=lambda x: abs(x["amount"]))["ledger"] if opp else ""
                    add({"date": v["date"], "vtype": v["vtype"], "vno": v["vno"],
                         "ledger": e["ledger"], "bucket": bmap.get(e["ledger"], "other"),
                         "amount": e["amount"], "cash": bool(has_spine and nonsp),
                         "counter": counter, "narration": v["narration"]})
        else:
            for e in s["cashflow_entries"]:
                add({"date": str(e.get("date", "")), "vtype": e.get("vtype", ""), "vno": e.get("vno", ""),
                     "ledger": e.get("party", ""), "bucket": bmap.get(e.get("party", ""), e.get("bucket") or "other"),
                     "amount": float(e.get("amount", 0)), "cash": True, "counter": "Bank / Cash",
                     "narration": e.get("narration", "")})
            for e in s["ledger_txns"]:
                cp = e.get("party", "")
                add({"date": str(e.get("date", "")), "vtype": e.get("vtype", ""), "vno": e.get("vno", ""),
                     "ledger": e.get("ledger", ""), "bucket": bmap.get(e.get("ledger", ""), "other"),
                     "amount": float(e.get("amount", 0)), "cash": cp in spine, "counter": cp,
                     "narration": e.get("narration", "")})

    lines = [l for l in lines if d8(l["date"])]
    lines.sort(key=lambda l: l["date"])
    book_from = min(froms) if froms else None
    book_to = max(tos) if tos else None
    last_txn = d8(lines[-1]["date"]) if lines else None
    return {
        "companies": [s["company"] for s in srcs],
        "company": " + ".join(s["company"] for s in srcs),
        "pulled": max(pulled) if pulled else "",
        "book_from": book_from, "book_to": book_to,
        "last_txn": last_txn, "first_txn": d8(lines[0]["date"]) if lines else None,
        "ledgers": ledgers, "lines": lines,
        "has_cash_txns": any(l["cash"] for l in lines),
        "has_pnl_txns": any(l["bucket"] in PNL_BUCKETS for l in lines),
        "has_party_txns": any(l["bucket"] in ("receivables", "payables") and not l["cash"] for l in lines),
        "has_daybook": any(_daybook_for(s["company"], len(srcs)) for s in srcs),
    }


# ------------------------------------------------------------------ balances
def _dr(l):
    return -l["closing"]


def is_fd(name):
    return bool(re.search(r"\bf\.?\s?d\b|fixed deposit|\bfdr\b", name.lower()))


def is_emd(name):
    return bool(re.search(r"\bemd\b|earnest|security deposit|tender|retention", name.lower()))


def positions(m):
    L = m["ledgers"]

    def rows(bucket, sign=1, pred=None):
        out = []
        for l in L:
            if l["bucket"] != bucket or (pred and not pred(l)):
                continue
            v = _dr(l) * sign
            if abs(v) >= 1:
                out.append({"name": l["name"], "amount": round(v), "company": l["company"],
                            "group": l["parent"]})
        out.sort(key=lambda x: -x["amount"])
        return out

    banks = rows("bank")
    cash = rows("cash")
    deps = rows("deposits")
    fds = [x for x in deps if is_fd(x["name"])]
    emd = [x for x in deps if not is_fd(x["name"]) and is_emd(x["name"])]
    other_dep = [x for x in deps if not is_fd(x["name"]) and not is_emd(x["name"])]

    deb = rows("receivables")
    debtors = [x for x in deb if x["amount"] > 0]
    cust_adv = [dict(x, amount=-x["amount"]) for x in deb if x["amount"] < 0]
    cust_adv.sort(key=lambda x: -x["amount"])
    cred = rows("payables", -1)
    creditors = [x for x in cred if x["amount"] > 0]
    sup_adv = [dict(x, amount=-x["amount"]) for x in cred if x["amount"] < 0]
    sup_adv.sort(key=lambda x: -x["amount"])
    loans_taken = rows("loans_received", -1)
    loans_given = rows("loans_given")
    invest = rows("investments")
    taxes = rows("taxes", -1)  # +ve = payable to govt
    fixed = rows("fixed_assets")
    other_assets = rows("other_assets")
    other_liab = rows("other_liabilities", -1)

    S = lambda arr: round(sum(x["amount"] for x in arr))
    bank_pos = sum(x["amount"] for x in banks if x["amount"] > 0)
    bank_od = -sum(x["amount"] for x in banks if x["amount"] < 0)

    def pnl_total(bucket, sign):
        return round(sum((l["closing"] - l["opening"]) * sign for l in L if l["bucket"] == bucket))

    def pnl_rows(bucket, sign):
        out = [{"name": l["name"], "amount": round((l["closing"] - l["opening"]) * sign)}
               for l in L if l["bucket"] == bucket and abs(l["closing"] - l["opening"]) >= 1]
        out.sort(key=lambda x: -x["amount"])
        return out

    sales = pnl_total("sales", 1)
    purchases = pnl_total("purchases", -1)
    expenses = pnl_total("expenses", -1)
    other_income = pnl_total("other_income", 1)
    liquid = S(banks) + S(cash)

    # spine (bank+cash+all deposits) opening vs closing for the cash bridge
    open_sp = round(sum(-l["opening"] for l in L if l["bucket"] in SPINE))
    close_sp = round(sum(-l["closing"] for l in L if l["bucket"] in SPINE))
    bridge = []
    groups = [
        ("Profit for the period", PNL_BUCKETS + ("__pl__",)),
        ("Customers (debtors)", ("receivables",)),
        ("Suppliers (creditors)", ("payables",)),
        ("GST / taxes", ("taxes",)),
        ("Loans taken", ("loans_received",)),
        ("Loans & advances given", ("loans_given",)),
        ("Investments", ("investments",)),
        ("Fixed assets", ("fixed_assets",)),
        ("Capital / owners", ("capital",)),
    ]
    used = set()
    for label, bks in groups:
        v = 0.0
        for l in L:
            b = l["bucket"]
            is_pl_ledger = l["name"].strip().lower() == "profit & loss a/c"
            if is_pl_ledger:
                continue  # profit is already counted through the P&L ledgers
            if b in bks:
                v += l["closing"] - l["opening"]
                used.add(b)
        bridge.append({"label": label, "amount": round(v)})
    other = 0.0
    for l in L:
        if l["bucket"] in SPINE or l["bucket"] in used or l["name"].strip().lower() == "profit & loss a/c":
            continue
        other += l["closing"] - l["opening"]
    bridge.append({"label": "Other assets / liabilities", "amount": round(other)})
    bridge = [b for b in bridge if b["amount"]]
    bridge_diff = close_sp - open_sp - sum(b["amount"] for b in bridge)

    neg_fds = [x for x in fds if x["amount"] < 0]
    return {
        "banks": banks, "cash": cash, "fds": fds, "emd": emd, "other_deposits": other_dep,
        "debtors": debtors, "customer_advances": cust_adv,
        "creditors": creditors, "supplier_advances": sup_adv,
        "loans_taken": loans_taken, "loans_given": loans_given, "investments": invest,
        "taxes": taxes, "fixed_assets": fixed, "other_assets": other_assets,
        "other_liabilities": other_liab,
        "sales_rows": pnl_rows("sales", 1), "purchase_rows": pnl_rows("purchases", -1),
        "expense_rows": pnl_rows("expenses", -1), "other_income_rows": pnl_rows("other_income", 1),
        "t": {
            "bank": S(banks), "bank_positive": round(bank_pos), "bank_od": round(bank_od),
            "cash": S(cash), "liquid": liquid,
            "fds": S(fds), "emd": S(emd), "other_deposits": S(other_dep),
            "liquid_plus_fd": liquid + S(fds),
            "receivables": S(debtors), "customer_advances": S(cust_adv),
            "receivables_net": S(debtors) - S(cust_adv),
            "payables": S(creditors), "supplier_advances": S(sup_adv),
            "payables_net": S(creditors) - S(sup_adv),
            "loans_taken": S(loans_taken), "loans_given": S(loans_given),
            "investments": S(invest), "fixed_assets": S(fixed),
            "tax_payable": round(sum(x["amount"] for x in taxes if x["amount"] > 0)),
            "tax_credit": round(-sum(x["amount"] for x in taxes if x["amount"] < 0)),
            "tax_net": S(taxes),
            "sales": sales, "purchases": purchases, "expenses": expenses,
            "other_income": other_income,
            "gross_margin": sales - purchases,
            "profit": sales + other_income - purchases - expenses,
            "spine_open": open_sp, "spine_close": close_sp,
        },
        "bridge": bridge, "bridge_diff": round(bridge_diff),
        "health": {
            "negative_fds": neg_fds,
            "suspense": [x for x in other_assets if "suspense" in x["name"].lower()],
        },
    }


# ------------------------------------------------------------------ flows over a period
FLOW_KINDS = {
    # kind: (description, needs)
    "sales": "pnl", "purchases": "pnl", "expenses": "pnl", "other_income": "pnl",
    "collections": "cash", "payments": "cash", "receipts": "cash", "outflows": "cash",
}


def flow(m, kind, d1, d2):
    """Total for a flow kind between dates (inclusive).
    Returns dict {ok, total, rows, count, source, reason}."""
    bf, bt = m["book_from"], m["book_to"]
    cov_to = max([x for x in (bt, m["last_txn"]) if x], default=None)
    need = FLOW_KINDS[kind]
    full_book = bf and bt and d1 <= bf and d2 >= bt
    if need == "pnl" and full_book:
        bucket = kind
        sign = 1 if kind in ("sales", "other_income") else -1
        rows = [{"name": l["name"], "amount": round((l["closing"] - l["opening"]) * sign)}
                for l in m["ledgers"] if l["bucket"] == bucket and abs(l["closing"] - l["opening"]) >= 1]
        rows.sort(key=lambda x: -x["amount"])
        return {"ok": True, "total": round(sum(r["amount"] for r in rows)), "rows": rows,
                "count": None, "source": "ledger totals for the books period"}
    if bf and cov_to and (d2 < bf or d1 > cov_to):
        return {"ok": False, "reason": "outside",
                "cover": (bf, cov_to)}
    has = m["has_pnl_txns"] if need == "pnl" else m["has_cash_txns"]
    if not has:
        return {"ok": False, "reason": "no_txns", "need": need, "cover": (bf, cov_to)}
    a, b = ds(d1), ds(d2)
    sel = [l for l in m["lines"] if a <= l["date"] <= b]
    agg = defaultdict(float)
    cnt = 0
    for l in sel:
        v = None
        if kind in ("sales", "other_income") and l["bucket"] == kind:
            v = l["amount"]
        elif kind in ("purchases", "expenses") and l["bucket"] == kind:
            v = -l["amount"]
        elif kind == "collections" and l["cash"] and l["bucket"] == "receivables" and l["amount"] > 0:
            v = l["amount"]
        elif kind == "payments" and l["cash"] and l["bucket"] == "payables" and l["amount"] < 0:
            v = -l["amount"]
        elif kind == "receipts" and l["cash"] and l["amount"] > 0:
            v = l["amount"]
        elif kind == "outflows" and l["cash"] and l["amount"] < 0:
            v = -l["amount"]
        if v is None:
            continue
        key = l["ledger"] if kind in ("collections", "payments") or kind in PNL_BUCKETS else (
            mis._label_for(l["bucket"]) if l["bucket"] else l["ledger"])
        if kind in ("receipts", "outflows"):
            key = l["ledger"]
        agg[key] += v
        cnt += 1
    rows = sorted([{"name": k, "amount": round(v)} for k, v in agg.items() if round(v)],
                  key=lambda x: -x["amount"])
    clip = ""
    if bf and d1 < bf:
        clip = f"data starts {nice_date(bf)}"
    if cov_to and d2 > cov_to:
        clip = (clip + "; " if clip else "") + f"data ends {nice_date(cov_to)}"
    return {"ok": True, "total": round(sum(agg.values())), "rows": rows, "count": cnt,
            "source": "voucher-level data", "clip": clip}


def monthly(m, kind, months=12):
    """[{month:'Apr 25', total}] for the most recent `months` months with data."""
    if (FLOW_KINDS[kind] == "pnl" and not m["has_pnl_txns"]) or \
       (FLOW_KINDS[kind] == "cash" and not m["has_cash_txns"]):
        return []
    end = m["last_txn"] or m["book_to"]
    start = m["book_from"] or end
    out = []
    y, mo = end.year, end.month
    for _ in range(months):
        d1 = dt.date(y, mo, 1)
        if d1 < dt.date(start.year, start.month, 1):
            break
        nxt = dt.date(y + (mo == 12), mo % 12 + 1, 1)
        r = flow(m, kind, d1, nxt - dt.timedelta(days=1))
        out.insert(0, {"month": d1.strftime("%b %y"), "total": r.get("total", 0) if r.get("ok") else 0})
        y, mo = (y - 1, 12) if mo == 1 else (y, mo - 1)
    return out


# ------------------------------------------------------------------ aging (FIFO from vouchers)
def aging(m, as_on=None):
    """Debtor/creditor aging. Uses bill-wise data if ever present, else FIFO
    over invoice lines from the Day Book. Returns None when not possible."""
    if not m["has_party_txns"]:
        return None
    as_on = as_on or m["last_txn"] or m["book_to"]
    buckets = [("0-30 days", 30), ("31-60 days", 60), ("61-90 days", 90),
               ("91-180 days", 180), ("Over 180 days", 10 ** 6)]
    res = {}
    for nat, sign in (("receivables", 1), ("payables", -1)):
        tot = {b[0]: 0.0 for b in buckets}
        tot["Opening / older"] = 0.0
        parties = []
        for l in m["ledgers"]:
            if l["bucket"] != nat:
                continue
            bal = -l["closing"] * sign  # outstanding in our favour/against
            if bal < 1:
                continue
            inv = [x for x in m["lines"] if x["ledger"] == l["name"] and x["company"] == l["company"]
                   and (-x["amount"] * sign) > 0]
            inv.sort(key=lambda x: x["date"], reverse=True)
            left = bal
            row = {b[0]: 0.0 for b in buckets}
            row["Opening / older"] = 0.0
            for x in inv:
                if left <= 0:
                    break
                take = min(left, -x["amount"] * sign)
                age = (as_on - d8(x["date"])).days
                for name, lim in buckets:
                    if age <= lim:
                        row[name] += take
                        break
                left -= take
            if left > 0:
                row["Opening / older"] += left
            for k in row:
                tot[k] += row[k]
            overdue = sum(v for k, v in row.items() if k not in ("0-30 days",))
            parties.append({"name": l["name"], "total": round(bal), "overdue": round(overdue),
                            "buckets": {k: round(v) for k, v in row.items()}})
        parties.sort(key=lambda x: -x["total"])
        res[nat] = {"buckets": {k: round(v) for k, v in tot.items()}, "parties": parties,
                    "overdue": round(sum(v for k, v in tot.items() if k != "0-30 days"))}
    res["as_on"] = nice_date(as_on)
    res["method"] = "FIFO: latest invoices assumed unpaid; payments settle oldest first"
    return res


# ------------------------------------------------------------------ pipeline
def pipeline():
    """Optional pipeline.csv: project,client,value,stage,expected_date,probability"""
    if not os.path.exists(PIPELINE_FILE):
        return None
    rows = []
    try:
        with open(PIPELINE_FILE, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                r = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
                val = mis._num(r.get("value") or r.get("amount") or "0")
                if not val:
                    continue
                prob = r.get("probability") or r.get("probability %") or ""
                try:
                    p = float(prob.replace("%", "")) / 100 if prob else 1.0
                except ValueError:
                    p = 1.0
                rows.append({"name": r.get("project") or r.get("name") or "(unnamed)",
                             "client": r.get("client") or r.get("party") or "",
                             "stage": r.get("stage") or "", "expected": r.get("expected_date") or "",
                             "amount": round(val), "weighted": round(val * p)})
    except Exception:
        return None
    if not rows:
        return {"rows": [], "total": 0, "weighted": 0}
    rows.sort(key=lambda x: -x["amount"])
    return {"rows": rows, "total": sum(r["amount"] for r in rows),
            "weighted": sum(r["weighted"] for r in rows)}


# ------------------------------------------------------------------ dashboard payload
def dashboard(m, today=None):
    today = today or dt.date.today()
    p = positions(m)
    t = p["t"]
    bf, bt = m["book_from"], m["book_to"]
    ref = m["last_txn"] or bt or today
    # periods relative to the latest data date (so a stale snapshot still shows something)
    mstart = dt.date(ref.year, ref.month, 1)
    lm_end = mstart - dt.timedelta(days=1)
    lm_start = dt.date(lm_end.year, lm_end.month, 1)
    wk_start = ref - dt.timedelta(days=ref.weekday())

    def f(kind, a, b):
        r = flow(m, kind, a, b)
        return r["total"] if r.get("ok") else None

    time_kpis = {
        "ref_date": nice_date(ref),
        "sales_this_month": f("sales", mstart, ref), "sales_last_month": f("sales", lm_start, lm_end),
        "collections_today": f("collections", ref, ref), "collections_week": f("collections", wk_start, ref),
        "collections_month": f("collections", mstart, ref),
        "payments_month": f("payments", mstart, ref),
        "month_label": mstart.strftime("%b %Y"), "last_month_label": lm_start.strftime("%b %Y"),
    }
    stale_days = None
    try:
        pulled_dt = dt.datetime.strptime(m["pulled"], "%d-%b-%Y %H:%M").date()
        stale_days = (today - pulled_dt).days
    except Exception:
        pass
    health = []
    if not m["has_cash_txns"] and not m["has_pnl_txns"]:
        health.append("Only ledger balances are loaded (no voucher dates). Day-wise and month-wise figures "
                      "- today's collection, last month's sales, trends, aging - need transaction data. "
                      "See README_NEW.txt, section 'Unlock day-wise figures'.")
    if p["customer_advances"]:
        health.append(f"{len(p['customer_advances'])} customer ledger(s) have a CREDIT balance totalling "
                      f"{inr(t['customer_advances'])} (advance received / excess billing / wrong posting). "
                      "Shown separately, not netted against receivables.")
    if p["health"]["negative_fds"]:
        n = p["health"]["negative_fds"]
        health.append(f"{len(n)} FD ledger(s) show a credit balance totalling "
                      f"{inr(-sum(x['amount'] for x in n))} - usually an FD closed in a different ledger. "
                      "Worth cleaning up in Tally.")
    if p["health"]["suspense"]:
        health.append(f"Suspense account balance {inr(sum(x['amount'] for x in p['health']['suspense']))} - to be cleared.")
    if t["bank_od"]:
        health.append(f"Bank overdraft / negative bank balance: {inr(t['bank_od'])}.")
    if stale_days is not None and stale_days > 7:
        health.append(f"Data was last pulled from Tally {stale_days} days ago ({m['pulled']}). "
                      "Re-fetch for current figures.")

    return {
        "company": m["company"], "companies": m["companies"], "pulled": m["pulled"],
        "book_from": nice_date(bf), "book_to": nice_date(bt),
        "fy_label": fy_label(bf) if bf else "",
        "last_txn": nice_date(m["last_txn"]), "stale_days": stale_days,
        "has_cash_txns": m["has_cash_txns"], "has_pnl_txns": m["has_pnl_txns"],
        "has_daybook": m["has_daybook"],
        "totals": t, "time": time_kpis,
        "lists": {k: p[k][:60] for k in ("banks", "cash", "fds", "emd", "other_deposits", "debtors",
                                          "customer_advances", "creditors", "supplier_advances",
                                          "loans_taken", "loans_given", "investments", "taxes",
                                          "expense_rows", "sales_rows", "purchase_rows")},
        "counts": {"debtors": len(p["debtors"]), "creditors": len(p["creditors"]),
                   "fds": len(p["fds"]), "ledgers": len(m["ledgers"])},
        "bridge": p["bridge"], "bridge_diff": p["bridge_diff"],
        "trend": {"sales": monthly(m, "sales"), "collections": monthly(m, "collections"),
                  "payments": monthly(m, "payments"), "expenses": monthly(m, "expenses")},
        "aging": aging(m), "pipeline": pipeline(), "health": health,
    }
