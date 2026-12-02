#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Group Management MIS  -  balances bird's-eye view.

This tool does NOT talk to Tally directly. It uses tally_connector.py (the
universal connector) to fetch the open company's data, then reads the cached
files and presents the management view. Opening the dashboard or clicking
Refresh asks the connector to pull live from whichever company is open in Tally.

100% local. Standard library only.
Tally sign convention: negative closing = debit (assets/expenses),
positive = credit (liabilities/income).
"""
import os, sys, json, re, codecs, threading, webbrowser, datetime as dt
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import tally_connector as TC   # the universal connector (same folder)

HERE = os.path.dirname(os.path.abspath(__file__))
EXPORT_DIR = TC.EXPORT_DIR
GROUPS_FILE, LEDGERS_FILE, BILLS_FILE = TC.GROUPS_FILE, TC.LEDGERS_FILE, TC.BILLS_FILE
META_FILE = TC.META_FILE


def load_config():
    try:
        with open(os.path.join(HERE, "config.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


# ---------------------------------------------------------------- sanitise
_REF_DEC = re.compile(r"&#(\d+);")
_REF_HEX = re.compile(r"&#x([0-9a-fA-F]+);")
_CTRL_DEL = {c: None for c in range(32) if c not in (9, 10, 13)}


def _cp_ok(cp):
    return cp in (9, 10, 13) or (32 <= cp <= 0x10FFFF and not 0xD800 <= cp <= 0xDFFF)


def sanitize_xml(s):
    s = _REF_DEC.sub(lambda m: m.group(0) if _cp_ok(int(m.group(1))) else "", s)
    s = _REF_HEX.sub(lambda m: m.group(0) if _cp_ok(int(m.group(1), 16)) else "", s)
    return s.translate(_CTRL_DEL)


def clean(s):
    return (s or "").replace("&#4;", "").strip()


def _root(text):
    text = sanitize_xml(text)
    try:
        return ET.fromstring(text)
    except ET.ParseError:
        return ET.fromstring("<ROOT>" + text + "</ROOT>")


def _num(s):
    try:
        return float((s or "0").replace(",", "").strip())
    except ValueError:
        return 0.0


def parse_groups(text):
    gmap = {}
    for g in _root(text).iter("GROUP"):
        nm = clean(g.get("NAME") or g.findtext("NAME"))
        if nm:
            gmap[nm] = clean(g.findtext("PARENT"))
    return gmap


def parse_ledgers(text):
    out = []
    for le in _root(text).iter("LEDGER"):
        nm = clean(le.get("NAME") or le.findtext("NAME"))
        if not nm:
            continue
        out.append({"name": nm, "parent": clean(le.findtext("PARENT")),
                    "reserved": clean(le.get("RESERVEDNAME") or ""),
                    "closing": _num(le.findtext("CLOSINGBALANCE")),
                    "opening": _num(le.findtext("OPENINGBALANCE"))})
    return out


def parse_bills(text):
    out = []
    for b in _root(text).iter("BILL"):
        party = clean(b.findtext("PARENT"))
        amt = _num(b.findtext("CLOSINGBALANCE"))
        if not party or amt == 0:
            continue
        out.append({"party": party, "date": clean(b.findtext("BILLDATE")), "amount": amt,
                    "advance": (b.findtext("ISADVANCE") or "").strip().lower() == "yes"})
    return out


# ---------------------------------------------------------------- buckets
BUCKET_RULES = [
    ("sundry debtor", "receivables"),
    ("sundry creditor", "payables"),
    ("bank od", "loans_received"),
    ("bank occ", "loans_received"),
    ("bank", "bank"),
    ("cash-in-hand", "cash"),
    ("cash in hand", "cash"),
    ("deposits (asset)", "deposits"),
    ("fixed deposit", "deposits"),
    ("duties & taxes", "taxes"),
    ("duties and taxes", "taxes"),
    ("secured loan", "loans_received"),
    ("unsecured loan", "loans_received"),
    ("loans (liability)", "loans_received"),
    ("loans & advances", "loans_given"),
    ("loans and advances", "loans_given"),
    ("sales account", "sales"),
    ("purchase account", "purchases"),
    ("salary", "expenses"),
    ("direct expense", "expenses"),
    ("indirect expense", "expenses"),
    ("misc. expense", "expenses"),
    ("direct income", "other_income"),
    ("indirect income", "other_income"),
    ("reserves & surplus", "capital"),
    ("capital account", "capital"),
    ("machinery", "fixed_assets"),
    ("computer", "fixed_assets"),
    ("furniture", "fixed_assets"),
    ("plant", "fixed_assets"),
    ("fixed asset", "fixed_assets"),
    ("investment", "investments"),
    ("provision", "other_liabilities"),
    ("stock-in-hand", "stock"),
    ("stock", "stock"),
    ("branch", "intercompany"),
    ("current liabilit", "other_liabilities"),
    ("current asset", "other_assets"),
    ("suspense", "other_assets"),
]


def bucket_of(parent, gmap):
    cur, seen = parent, set()
    while cur and cur.lower() not in seen:
        low = cur.lower()
        seen.add(low)
        for kw, b in BUCKET_RULES:
            if kw in low:
                return b
        cur = gmap.get(cur, "")
    # Unclassified — don't hide it in a generic "Other" bucket. Use the
    # ledger's own group name so the user can see exactly which Tally
    # group it came from (e.g. "Advance From Customers", "Statutory Dues").
    label = (parent or "").strip()
    return ("grp:" + label) if label else "other"


def bucket_of_ledger(l, gmap):
    """Bucket a parsed ledger dict. Special-cases Tally's auto-generated
    'Profit & Loss A/c' rollup ledger (identified by RESERVEDNAME, which is
    language/rename independent) as retained earnings/capital — it always
    sits directly under the invisible 'Primary' group, so group-keyword
    matching alone can never classify it, and it used to dump straight into
    the unlabeled Other bucket (and get skipped from Balance overview's
    Capital figure too)."""
    if (l.get("reserved") or "").strip().lower() == "profit & loss a/c" \
       or (l.get("name") or "").strip().lower() == "profit & loss a/c":
        return "capital"
    return bucket_of(l["parent"], gmap)


def _label_for(bucket_key):
    if bucket_key.startswith("grp:"):
        return bucket_key[4:]
    return BUCKET_LABEL.get(bucket_key, bucket_key.title())


def _empty_age():
    return {"d0_30": 0.0, "d31_60": 0.0, "d61_90": 0.0, "d90": 0.0, "total": 0.0}


def compute_aging(gmap, ledgers, as_on):
    led_parent = {l["name"]: l["parent"] for l in ledgers}
    res = {"receivables": _empty_age(), "payables": _empty_age()}
    pp = {"receivables": {}, "payables": {}}
    if os.path.exists(BILLS_FILE):
        for b in parse_bills(open(BILLS_FILE, encoding="utf-8", errors="replace").read()):
            nat = bucket_of(led_parent.get(b["party"], ""), gmap)
            if nat not in ("receivables", "payables") or b["advance"]:
                continue
            amt = b["amount"]
            if nat == "receivables":
                if amt >= 0:
                    continue
                v = -amt
            else:
                if amt <= 0:
                    continue
                v = amt
            d = (b["date"] or "").replace("-", "")
            try:
                days = (as_on - dt.date(int(d[:4]), int(d[4:6]), int(d[6:8]))).days
            except Exception:
                days = 0
            k = "d0_30" if days <= 30 else "d31_60" if days <= 60 else "d61_90" if days <= 90 else "d90"
            res[nat][k] += v; res[nat]["total"] += v
            row = pp[nat].setdefault(b["party"], _empty_age())
            row[k] += v; row["total"] += v
    out = {}
    for nat in ("receivables", "payables"):
        out[nat] = {k: round(v) for k, v in res[nat].items()}
        rows = []
        for nm, r in pp[nat].items():
            rr = {k: round(v) for k, v in r.items()}; rr["name"] = nm
            rows.append(rr)
        rows.sort(key=lambda x: -x["total"])
        out[nat + "_parties"] = rows[:40]
    return out


SPINE_BUCKETS = ("bank", "cash", "deposits")
BUCKET_LABEL = {
    "receivables": "Debtors (receivables)", "payables": "Creditors (payables)",
    "loans_received": "Loans / borrowings", "loans_given": "Loans & advances given",
    "capital": "Owner capital & reserves", "sales": "Sales / operations",
    "purchases": "Purchases", "expenses": "Expenses", "other_income": "Other income",
    "taxes": "Taxes / GST / TDS", "fixed_assets": "Fixed assets (capex)",
    "investments": "Investments", "deposits": "Deposits / FDs", "stock": "Stock / inventory",
    "other_assets": "Other current assets", "other_liabilities": "Other liabilities / provisions",
    "intercompany": "Inter-company", "other": "Other",
}


def compute_flow(gmap, ledgers):
    """Fund-flow movement for the period = closing - opening per ledger.
    Tally sign: +ve move = a SOURCE of funds, -ve move = a USE of funds.
    Net (sources - uses) = the change in bank+cash+FD over the period."""
    src, use = {}, {}
    open_cash = close_cash = 0.0
    has_open = any(abs(l.get("opening", 0)) > 0 for l in ledgers)
    for l in ledgers:
        b = bucket_of_ledger(l, gmap)
        op, cl = l.get("opening", 0.0), l.get("closing", 0.0)
        mv = cl - op
        if b in SPINE_BUCKETS:
            open_cash += -op
            close_cash += -cl
            continue
        if abs(mv) < 1:
            continue
        if mv > 0:
            src[b] = src.get(b, 0) + mv
        else:
            use[b] = use.get(b, 0) + (-mv)

    def lst(d):
        return sorted([{"bucket": k, "label": _label_for(k), "amount": round(v)}
                       for k, v in d.items() if round(v) != 0], key=lambda x: -x["amount"])

    sources, uses = lst(src), lst(use)
    ts = sum(x["amount"] for x in sources)
    tu = sum(x["amount"] for x in uses)
    return {"sources": sources, "uses": uses,
            "total_sources": round(ts), "total_uses": round(tu),
            "opening_cash": round(open_cash), "closing_cash": round(close_cash),
            "net": round(close_cash - open_cash),
            "has_opening": has_open}


def read_meta():
    try:
        return json.load(open(META_FILE))
    except Exception:
        return {"from": "", "to": "", "pulled": "", "company": ""}


COMPANIES_DIR = os.path.join(HERE, "tally_exports", "companies")


def list_saved_companies():
    out = []
    if not os.path.isdir(COMPANIES_DIR):
        return out
    for fn in sorted(os.listdir(COMPANIES_DIR)):
        if not fn.endswith(".json"):
            continue
        try:
            d = json.load(open(os.path.join(COMPANIES_DIR, fn), encoding="utf-8"))
            out.append({
                "company": d.get("company", fn),
                "pulled":  d.get("pulled", ""),
                "from":    d.get("from", ""),
                "to":      d.get("to", ""),
                "file":    fn,
            })
        except Exception:
            continue
    return out


def load_company_data(company_file=None):
    """Load groups+ledgers XML. Returns (gx, lx, company, pulled, frm, to)."""
    if company_file:
        path = os.path.join(COMPANIES_DIR, company_file)
        if os.path.exists(path):
            d = json.load(open(path, encoding="utf-8"))
            return (d.get("groups_xml", ""), d.get("ledgers_xml", ""),
                    d.get("company", ""), d.get("pulled", ""),
                    d.get("from", ""), d.get("to", ""))
    # Default: load from main cache files
    gx = open(GROUPS_FILE, encoding="utf-8", errors="replace").read() if os.path.exists(GROUPS_FILE) else ""
    lx = open(LEDGERS_FILE, encoding="utf-8", errors="replace").read() if os.path.exists(LEDGERS_FILE) else ""
    meta = read_meta()
    return gx, lx, meta.get("company", ""), meta.get("pulled", ""), meta.get("from", ""), meta.get("to", "")


# ---------------------------------------------------------------- real cash flow
# (transaction-level, from actual bank/cash/FD vouchers — see connector_panel.py)
CASHFLOW_FILE = os.path.join(EXPORT_DIR, "_cashflow.json")


def load_cashflow_entries(company_file=None):
    """Each entry is one non-spine ledger line from a bank/cash/FD voucher:
    {date, vtype, vno, party, narration, bucket, amount}. amount follows the
    same sign convention as everywhere else in this file (positive = credit,
    negative = debit) — so amount>0 on the counter-party line means a
    receipt (source), amount<0 means a payment (use)."""
    if company_file:
        path = os.path.join(COMPANIES_DIR, company_file)
        if os.path.exists(path):
            try:
                return json.load(open(path, encoding="utf-8")).get("cashflow_entries", [])
            except Exception:
                return []
        return []
    try:
        return json.load(open(CASHFLOW_FILE, encoding="utf-8"))
    except Exception:
        return []


def compute_cashflow(entries):
    """Head-wise real cash flow from voucher-level entries. Returns None if
    no transaction data has been pulled yet (older snapshot / pre-upgrade)."""
    if not entries:
        return None
    src, use, src_cnt, use_cnt = {}, {}, {}, {}
    for e in entries:
        b = e.get("bucket") or "other"
        amt = e.get("amount", 0)
        if amt > 0:
            src[b] = src.get(b, 0) + amt
            src_cnt[b] = src_cnt.get(b, 0) + 1
        elif amt < 0:
            use[b] = use.get(b, 0) + (-amt)
            use_cnt[b] = use_cnt.get(b, 0) + 1

    def lst(d, cnt):
        return sorted([{"bucket": k, "label": _label_for(k), "amount": round(v), "count": cnt.get(k, 0)}
                        for k, v in d.items() if round(v) != 0], key=lambda x: -x["amount"])

    sources, uses = lst(src, src_cnt), lst(use, use_cnt)
    return {
        "sources": sources, "uses": uses,
        "total_sources": round(sum(x["amount"] for x in sources)),
        "total_uses": round(sum(x["amount"] for x in uses)),
        "voucher_lines": len(entries),
    }


def cashflow_detail(files, bucket, side):
    """Itemised drill-down (date/voucher/party/amount/narration) behind one
    head-wise row of the real cash flow view. files=None means the legacy
    single cached-file fallback; otherwise a list of snapshot filenames."""
    entries = []
    if files:
        for f in files:
            entries.extend(load_cashflow_entries(f))
    else:
        entries.extend(load_cashflow_entries(None))

    rows = []
    for e in entries:
        if (e.get("bucket") or "other") != bucket:
            continue
        amt = e.get("amount", 0)
        if side == "sources" and amt > 0:
            rows.append({"date": e.get("date", ""), "vtype": e.get("vtype", ""),
                         "vno": e.get("vno", ""), "party": e.get("party", ""),
                         "narration": e.get("narration", ""), "amount": round(amt)})
        elif side == "uses" and amt < 0:
            rows.append({"date": e.get("date", ""), "vtype": e.get("vtype", ""),
                         "vno": e.get("vno", ""), "party": e.get("party", ""),
                         "narration": e.get("narration", ""), "amount": round(-amt)})
    rows.sort(key=lambda r: r["date"])   # YYYYMMDD sorts chronologically as a string
    return {"label": _label_for(bucket), "bucket": bucket, "side": side,
            "rows": rows, "total": round(sum(r["amount"] for r in rows)), "count": len(rows)}


# ---------------------------------------------------------------- compute
def compute(company_file=None):
    gx, lx, company, pulled, frm, to = load_company_data(company_file)
    if not gx or not lx:
        return {"error": "No data yet. Fetch a company first."}
    gmap = parse_groups(gx)
    ledgers = parse_ledgers(lx)
    if not ledgers:
        return {"error": "No ledgers in cache yet."}

    buckets = {}
    party_buckets = ("receivables", "payables", "loans_received", "loans_given",
                     "taxes", "bank", "cash", "deposits")
    parties = {b: [] for b in party_buckets}
    debit_buckets = ("receivables", "loans_given", "bank", "cash", "deposits")
    for l in ledgers:
        b = bucket_of_ledger(l, gmap)
        c = l["closing"]
        buckets[b] = buckets.get(b, 0.0) + c
        disp = -c if b in debit_buckets else c
        if b in parties and abs(disp) >= 1:
            parties[b].append({"name": l["name"], "amount": round(disp), "group": l["parent"]})
    for b in parties:
        parties[b].sort(key=lambda x: -abs(x["amount"]))

    def tot(b, flip=False):
        v = buckets.get(b, 0.0)
        return round(-v if flip else v)

    receivables = tot("receivables", flip=True)
    payables = tot("payables")
    loans_recv = tot("loans_received")
    loans_given = tot("loans_given", flip=True)
    bank = tot("bank", flip=True)
    cash = tot("cash", flip=True)
    deposits = tot("deposits", flip=True)
    taxes_net = tot("taxes")
    sales = tot("sales")
    purchases = tot("purchases", flip=True)
    expenses = tot("expenses", flip=True)
    other_income = tot("other_income")
    capital = tot("capital")
    fixed_assets = tot("fixed_assets", flip=True)

    tax_payable = sum(p["amount"] for p in parties["taxes"] if p["amount"] > 0)
    tax_receivable = -sum(p["amount"] for p in parties["taxes"] if p["amount"] < 0)
    net_pl = sales + other_income - purchases - expenses

    _aod = (to or "").replace("-", "")
    try:
        as_on = dt.date(int(_aod[:4]), int(_aod[4:6]), int(_aod[6:8])) if len(_aod) == 8 else dt.date.today()
    except Exception:
        as_on = dt.date.today()
    aging = compute_aging(gmap, ledgers, as_on)
    flow = compute_flow(gmap, ledgers)

    cashflow = compute_cashflow(load_cashflow_entries(company_file))
    if cashflow:
        # Sanity check: real receipts - payments should equal the net change
        # in bank+cash+FD that we already derived from ledger balances
        # (flow["net"]). A nonzero diff usually means a bank/cash ledger's
        # voucher pull failed partway through — surfaced so it's never
        # silently wrong.
        diff = flow["net"] - (cashflow["total_sources"] - cashflow["total_uses"])
        cashflow["reconcile_diff"] = round(diff)
        cashflow["reconciled"] = abs(diff) <= 1

    return {
        "company": company,
        "cashflow": cashflow,
        "period": {"from": frm, "to": to},
        "pulled": pulled,
        "ledger_count": len(ledgers),
        "aging": aging,
        "flow": flow,
        "cards": {
            "receivables": receivables, "payables": payables,
            "bank": bank, "cash": cash, "deposits": deposits,
            "loans_received": loans_recv, "loans_given": loans_given,
            "taxes_net": taxes_net, "sales": sales, "purchases": purchases,
        },
        "receivables": parties["receivables"],
        "payables": parties["payables"],
        "loans_received": parties["loans_received"],
        "loans_given": parties["loans_given"],
        "banks": parties["bank"],
        "cash_accounts": parties["cash"],
        "deposit_accounts": parties["deposits"],
        "taxes": parties["taxes"],
        "tax_payable": round(tax_payable), "tax_receivable": round(tax_receivable),
        "pnl": {"sales": sales, "other_income": other_income, "purchases": purchases,
                "expenses": expenses, "net": round(net_pl)},
        "balance_overview": [
            {"label": "Receivables", "amount": receivables, "side": "asset"},
            {"label": "Bank", "amount": bank, "side": "asset"},
            {"label": "Cash", "amount": cash, "side": "asset"},
            {"label": "Deposits / FDs", "amount": deposits, "side": "asset"},
            {"label": "Loans given", "amount": loans_given, "side": "asset"},
            {"label": "Fixed assets", "amount": fixed_assets, "side": "asset"},
            {"label": "Payables", "amount": payables, "side": "liability"},
            {"label": "Loans received", "amount": loans_recv, "side": "liability"},
            {"label": "Taxes payable", "amount": max(taxes_net, 0), "side": "liability"},
            {"label": "Capital", "amount": capital, "side": "liability"},
        ],
    }


def compute_combined(files=None):
    """Aggregate multiple company snapshots into one combined result."""
    companies = list_saved_companies()
    if files:
        companies = [c for c in companies if c["file"] in files]
    if not companies:
        return {"error": "No company snapshots found. Fetch companies first."}

    results = [compute(c["file"]) for c in companies]
    results = [r for r in results if "error" not in r]
    if not results:
        return {"error": "No valid data in selected snapshots."}

    card_keys = ["receivables", "payables", "bank", "cash", "deposits",
                 "loans_received", "loans_given", "taxes_net", "sales", "purchases"]
    combined_cards = {k: sum(r["cards"].get(k, 0) for r in results) for k in card_keys}

    def merge_lists(*keys):
        merged = []
        for r in results:
            merged.extend(r.get(keys[0], []))
        merged.sort(key=lambda x: -abs(x.get("amount", 0)))
        return merged[:50]

    pnl_keys = ["sales", "other_income", "purchases", "expenses"]
    cpnl = {k: sum(r["pnl"].get(k, 0) for r in results) for k in pnl_keys}
    cpnl["net"] = cpnl["sales"] + cpnl["other_income"] - cpnl["purchases"] - cpnl["expenses"]

    overview_map = {}
    for r in results:
        for item in r.get("balance_overview", []):
            lbl = item["label"]
            if lbl not in overview_map:
                overview_map[lbl] = {"label": lbl, "amount": 0, "side": item["side"]}
            overview_map[lbl]["amount"] += item["amount"]

    # merge period fund-flow across companies
    fsrc, fuse, oc, cc = {}, {}, 0, 0
    for r in results:
        fl = r.get("flow", {})
        for x in fl.get("sources", []):
            fsrc[x["bucket"]] = fsrc.get(x["bucket"], 0) + x["amount"]
        for x in fl.get("uses", []):
            fuse[x["bucket"]] = fuse.get(x["bucket"], 0) + x["amount"]
        oc += fl.get("opening_cash", 0); cc += fl.get("closing_cash", 0)

    def _flst(d):
        return sorted([{"bucket": k, "label": _label_for(k), "amount": v}
                       for k, v in d.items() if v], key=lambda x: -x["amount"])

    combined_flow = {"sources": _flst(fsrc), "uses": _flst(fuse),
                     "total_sources": sum(fsrc.values()), "total_uses": sum(fuse.values()),
                     "opening_cash": oc, "closing_cash": cc, "net": cc - oc,
                     "has_opening": any(r.get("flow", {}).get("has_opening") for r in results)}

    # merge real (voucher-level) cash flow across companies, same as above
    all_cf_entries = []
    for c in companies:
        all_cf_entries.extend(load_cashflow_entries(c["file"]))
    combined_cashflow = compute_cashflow(all_cf_entries)
    if combined_cashflow:
        diff = combined_flow["net"] - (combined_cashflow["total_sources"] - combined_cashflow["total_uses"])
        combined_cashflow["reconcile_diff"] = round(diff)
        combined_cashflow["reconciled"] = abs(diff) <= 1

    names = [r["company"] for r in results]
    return {
        "company": " + ".join(names),
        "combined": True,
        "flow": combined_flow,
        "cashflow": combined_cashflow,
        "company_list": names,
        "period": results[0]["period"],
        "pulled": max((r["pulled"] for r in results), default=""),
        "ledger_count": sum(r["ledger_count"] for r in results),
        "cards": combined_cards,
        "receivables":     merge_lists("receivables"),
        "payables":        merge_lists("payables"),
        "loans_received":  merge_lists("loans_received"),
        "loans_given":     merge_lists("loans_given"),
        "banks":           merge_lists("banks"),
        "cash_accounts":   merge_lists("cash_accounts"),
        "deposit_accounts":merge_lists("deposit_accounts"),
        "taxes":           merge_lists("taxes"),
        "tax_payable":    sum(r.get("tax_payable", 0) for r in results),
        "tax_receivable": sum(r.get("tax_receivable", 0) for r in results),
        "pnl": cpnl,
        "aging": {"receivables": _empty_age(), "payables": _empty_age(),
                  "receivables_parties": [], "payables_parties": []},
        "balance_overview": list(overview_map.values()),
    }


# ---------------------------------------------------------------- server
class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json"):
        b = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urlparse(self.path)
        qs = parse_qs(u.query)

        if u.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "mis_dashboard.html"), encoding="utf-8") as f:
                self._send(200, f.read(), "text/html; charset=utf-8")

        elif u.path == "/cashflow-detail":
            with open(os.path.join(HERE, "cashflow_detail.html"), encoding="utf-8") as f:
                self._send(200, f.read(), "text/html; charset=utf-8")

        elif u.path == "/api/companies":
            self._send(200, json.dumps({"companies": list_saved_companies()}))

        elif u.path == "/api/data":
            companies_param = qs.get("companies", [""])[0]
            company_file    = qs.get("company",   [""])[0] or None
            if companies_param == "all":
                data = compute_combined()
            elif companies_param:
                data = compute_combined(companies_param.split(","))
            else:
                data = compute(company_file)
            data["saved_companies"] = list_saved_companies()
            self._send(200, json.dumps(data))

        elif u.path == "/api/cashflow-detail":
            companies_param = qs.get("companies", [""])[0]
            company_file    = qs.get("company",   [""])[0] or None
            bucket          = qs.get("bucket",    [""])[0]
            side            = qs.get("side",      [""])[0]
            if companies_param == "all":
                files = [c["file"] for c in list_saved_companies()]
            elif companies_param:
                files = companies_param.split(",")
            elif company_file:
                files = [company_file]
            else:
                files = None
            self._send(200, json.dumps(cashflow_detail(files, bucket, side)))

        elif u.path in ("/api/exec", "/api/ask", "/api/assistant"):
            # v2: executive dashboard payload + local Q&A (see mis_engine.py / mis_qa.py)
            import mis_engine as ENG, mis_qa as QA
            companies_param = qs.get("companies", [""])[0]
            company_file    = qs.get("company",   [""])[0] or None
            if companies_param == "all":
                files = [c["file"] for c in list_saved_companies()]
            elif companies_param:
                files = companies_param.split(",")
            else:
                files = None
            try:
                model = ENG.build_model(company_file, files)
                if "error" in model:
                    self._send(200, json.dumps(model)); return
                if u.path == "/api/exec":
                    out = ENG.dashboard(model)
                    out["saved_companies"] = list_saved_companies()
                    out["suggestions"] = QA.SUGGESTIONS
                    out["ollama"] = QA.ollama_status(load_config())
                elif u.path == "/api/ask":
                    out = QA.answer(qs.get("q", [""])[0], model, cfg=load_config())
                else:
                    out = {"ollama": QA.ollama_status(load_config()), "suggestions": QA.SUGGESTIONS}
                self._send(200, json.dumps(out, default=str))
            except Exception as ex:
                import traceback; traceback.print_exc()
                self._send(200, json.dumps({"error": f"{type(ex).__name__}: {ex}"}))

        elif u.path == "/old":
            p = os.path.join(HERE, "_misc", "mis_dashboard_old.html")
            if os.path.exists(p):
                self._send(200, open(p, encoding="utf-8").read(), "text/html; charset=utf-8")
            else:
                self._send(404, "not found", "text/plain")

        elif u.path == "/api/mis":
            # Legacy endpoint kept for backward compat — just returns cached data
            data = compute()
            data["status"] = TC.read_status()
            data["saved_companies"] = list_saved_companies()
            self._send(200, json.dumps(data))

        else:
            self._send(404, "not found", "text/plain")


def main():
    cfg = load_config()
    base = int(cfg.get("server_port", 8766))
    httpd, port = None, base
    for p in range(base, base + 12):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", p), Handler)
            port = p
            break
        except OSError:
            continue
    if httpd is None:
        print("[mis] no free port"); return
    url = f"http://127.0.0.1:{port}/"
    print("[mis] Management MIS ready at", url, flush=True)
    threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
