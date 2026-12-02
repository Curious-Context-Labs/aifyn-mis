#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Management MIS v3 - local server
================================
Start with "OPEN MIS.bat" in the folder above (or:  python mis.py).  Opens http://127.0.0.1:8766/

* Data lives in data/mis_warehouse.db (SQLite) on this PC only.
* A background thread keeps it in sync with Tally (read-only, port 9000).
* The dashboard asks small JSON questions (/api/...) - no data is embedded
  in the page and nothing leaves this computer.
"""
import os, sys, json, re, threading, webbrowser, datetime as dt, traceback, time, socket, subprocess, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import warehouse as W
import tally_sync as S
import analytics as A
import qa3
import access as AC
import telegram_bot as TGB
import whatsapp as WA
import mgmt as MG
import ux as UXmod
import v2api as V2API
import ops as OPS
import ratios as RA

DEFAULTS = {
    "server_port": 8766, "tally_default_host": "localhost", "tally_default_port": 9000,
    "db_path": "data/mis_warehouse.db", "auto_sync_minutes": 15, "deep_check_every_hours": 24,
    "sync_companies": [], "sync_request_timeout_s": 120, "sync_slow_chunk_s": 20, "sync_big_chunk_mb": 20,
    "sync_pause_s": 0.15, "sync_single_request_below": 50000, "ollama": "off", "today_override": "",
    "display_name": "", "voice": "auto", "stop_old_versions": True, "whisper_model": "small", "whisper_model_dir": "models",
}


def load_config():
    cfg = dict(DEFAULTS)
    p = os.path.join(HERE, "config.json")
    if os.path.exists(p):
        try:
            cfg.update(json.load(open(p, encoding="utf-8")))
        except Exception as e:
            print("[mis] config.json could not be read:", e)
    return cfg


CFG = load_config()
WH = W.Warehouse(os.path.join(HERE, CFG["db_path"]))


def _ledger_fix_once():
    """One-time repair of the local database (Tally itself is only read): merge a ledger stored twice
    after a rename in Tally, and re-run the CC / OD rule (CC kept under Bank Accounts)."""
    if WH.kv_get("ledger_fix") == "cc-dedupe-1":
        return
    for c in WH.companies():
        try:
            n = WH.dedupe_ledgers(c["id"]); WH.reclassify(c["id"])
            if n:
                print(f"[mis] {c['name']}: merged {n} ledger(s) stored twice after a rename in Tally", flush=True)
        except Exception as e:
            print("[mis] ledger repair skipped:", c.get("name"), e, flush=True)
    WH.kv_set("ledger_fix", "cc-dedupe-1"); WH.kv_set("data_version", repr(time.time()))


_ledger_fix_once()
AN = A.Analytics(WH)
MGM = MG.Mgmt(AN)
RAT = RA.Ratios(MGM)
UXM = UXmod.UX(AN, MGM, RAT, WH); UXM.names = CFG.get("company_display_names")
import parties as PTmod
PTY = PTmod.Parties(AN, MGM, UXM)
ENGINE = S.SyncEngine(WH, CFG, log=lambda m: print("[sync]", m, flush=True))


def today():
    t = CFG.get("today_override")
    return dt.date.fromisoformat(t) if t else dt.date.today()


def tally_reachable():
    try:
        with socket.create_connection((CFG["tally_default_host"], int(CFG["tally_default_port"])), timeout=1.5):
            return True
    except OSError:
        return False


# ---------------------------------------------------------------- helpers
def tag_companies(obj, cids):
    """When 2+ companies are selected, add "co" (company short name) to every
    row in an API answer that refers to a ledger/party (by ledger id), so the
    dashboard can show which company each account belongs to. Rows are never
    merged across companies (ledger ids are unique per company)."""
    if len(cids) < 2:
        return obj
    cm = {c["id"]: qa3.co_short(c.get("short") or c["name"]) for c in WH.companies()}
    L = AN.ledgers(cids)

    def walk(o):
        if isinstance(o, dict):
            lid = o.get("id")
            if isinstance(lid, int) and lid in L and ("name" in o or "label" in o) and "co" not in o:
                o["co"] = cm.get(L[lid]["company_id"], "")
            elif isinstance(o.get("company_id"), int) and ("name" in o or "label" in o) and "co" not in o:
                o["co"] = cm.get(o["company_id"], "")
            for v in o.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(obj)
    return obj


def co_suffix(cids, company_id):
    if len(cids) < 2:
        return ""
    for c in WH.companies():
        if c["id"] == company_id:
            return f" ({qa3.co_short(c.get('short') or c['name'])})"
    return ""


def cids_from(qs):
    v = (qs.get("c", [""])[0] or "").strip()
    allc = [c["id"] for c in WH.companies()]
    if not v or v == "all":
        return allc
    ids = [int(x) for x in v.split(",") if x.strip().isdigit()]
    return [i for i in ids if i in allc] or allc[:1]


def period_from(qs):
    t = today()
    f = qs.get("from", [""])[0]
    to = qs.get("to", [""])[0]
    d1 = dt.date.fromisoformat(f) if f else A.fy_start(t)
    d2 = dt.date.fromisoformat(to) if to else t
    return d1, d2


def ask_default_period(qs):
    """Dashboard period for /api/ask. Used only when the question names no date.
    WhatsApp and other callers omit from/to, so this returns None and Q&A
    keeps its usual defaults (today for balances, this FY for sales, etc.)."""
    f = (qs.get("from", [""])[0] or "").strip()
    to = (qs.get("to", [""])[0] or "").strip()
    if not f or not to:
        return None
    try:
        d1 = dt.date.fromisoformat(f)
        d2 = dt.date.fromisoformat(to)
    except ValueError:
        return None
    if d2 < d1:
        return None
    d2 = min(d2, today())
    key = (qs.get("period", [""])[0] or "").strip()
    t = today()
    if key in ("fy", "mtd", "qtd") and d2 < dt.date(t.year if t.month >= 4 else t.year - 1, 4, 1):
        # The dashboard moved "This FY / month / quarter" back to where the selected companies' books end.
        if key == "fy":
            label, kind = f"{qa3.fy_label(d1)} (books till {qa3.nice_date(d2)})", "fy"
        elif key == "mtd":
            label, kind = d1.strftime("%B %Y"), "month"
        else:
            label, kind = f"{qa3.nice_date(d1)} to {qa3.nice_date(d2)}", "range"
        return qa3.Period(d1, d2, label, kind)
    # Every label names its dates ("FY 2025-26", not "last FY") so an answer read later still says which year.
    if key == "lfy":
        label, kind = qa3.fy_label(d1), "fy"
    elif key == "fy":
        label, kind = f"{qa3.fy_label(d1)} (till {qa3.nice_date(d2)})", "fy"
    elif key == "mtd":
        label, kind = f"{d1:%B %Y} (till {qa3.nice_date(d2)})", "month"
    elif key == "lm":
        label, kind = f"{d1:%B %Y}", "month"
    elif key == "qtd":
        label, kind = f"Q{(d1.month - 4) % 12 // 3 + 1} {qa3.fy_label(d1)} ({qa3.nice_date(d1)} to {qa3.nice_date(d2)})", "range"
    elif d1.month == 4 and d1.day == 1 and d2.month == 3 and d2.day == 31:
        label, kind = qa3.fy_label(d1), "fy"
    elif d1.day == 1 and d2 == A.month_end(d1):
        label, kind = d1.strftime("%B %Y"), "month"
    elif d1 == d2:
        label, kind = ("today" if d1 == today() else qa3.nice_date(d1)), "day"
    else:
        label, kind = f"{qa3.nice_date(d1)} to {qa3.nice_date(d2)}", "range"
    return qa3.Period(d1, d2, label, kind)



def prev_of(d1, d2):
    if d1.day == 1 and d2 == A.month_end(d2) and d1.year * 12 + d1.month == d2.year * 12 + d2.month:
        a = A.add_months(d1, -1)
        return a, A.month_end(a)
    if d1.day == 1 and d1.month == 4 and (d2 - d1).days > 31:   # FY / YTD -> same span last year
        try:
            return dt.date(d1.year - 1, 4, 1), d2.replace(year=d2.year - 1)
        except ValueError:
            return dt.date(d1.year - 1, 4, 1), d2.replace(year=d2.year - 1, day=28)
    n = (d2 - d1).days + 1
    b = d1 - dt.timedelta(days=1)
    return b - dt.timedelta(days=n - 1), b


def profit_stock(cids, d1, d2):
    """Net profit with the change in closing stock, from the one stock store both views edit
    (Mgmt.pl_best: entered > fetched from Tally > ledger). basis = after_stock (whole period),
    after_stock_upto (to the latest month-end with stock, see 'to') or before_stock.
    The comparison is shown only like for like (after stock vs after stock)."""
    b = MGM.pl_best(cids, d1, d2)
    if b["adjusted"] or b["upto"]:
        pl, to = (b["pl"], d2) if b["adjusted"] else (b["upto"], b["upto_to"])
        p1, p2 = prev_of(d1, to)
        pp = MGM.pl(cids, p1, p2)
        return {"basis": "after_stock" if b["adjusted"] else "after_stock_upto", "value": pl["net_profit"],
                "prev": pp["net_profit"] if pp["gp_adjusted"] else None, "from": d1.isoformat(), "to": to.isoformat(),
                "stock_change": pl["stock"]["change"]}
    p1, p2 = prev_of(d1, d2)
    return {"basis": "before_stock", "value": b["pl"]["net_profit_before_stock"],
            "prev": AN.pl(cids, p1, p2)["net_profit_before_stock"], "from": d1.isoformat(), "to": d2.isoformat(), "stock_change": None}


def kpi_block(cids, d1, d2):
    p1, p2 = prev_of(d1, d2)
    pl, plp = AN.pl(cids, d1, d2), AN.pl(cids, p1, p2)
    col, colp = AN.collections(cids, d1, d2)[0], AN.collections(cids, p1, p2)[0]
    cf, cfp = AN.cash_totals(cids, d1, d2), AN.cash_totals(cids, p1, p2)
    sp, spp = AN.supplier_payments(cids, d1, d2)[0], AN.supplier_payments(cids, p1, p2)[0]
    return {
        "sales": [pl["sales"], plp["sales"]], "purchases": [pl["purchases"], plp["purchases"]],
        "expenses": [pl["direct_expenses"] + pl["indirect_expenses"], plp["direct_expenses"] + plp["indirect_expenses"]],
        "other_income": [pl["other_income"] + pl["direct_income"], plp["other_income"] + plp["direct_income"]],
        "profit": [pl["net_profit_before_stock"], plp["net_profit_before_stock"]],
        "collections": [col, colp], "supplier_payments": [sp, spp],
        "cash_in": [cf["total_in"], cfp["total_in"]], "cash_out": [cf["total_out"], cfp["total_out"]],
        "net_cash": [cf["net_change"], cfp["net_change"]], "prev": [p1.isoformat(), p2.isoformat()],
        "profit_stock": profit_stock(cids, d1, d2),
    }


def overview(qs):
    cids = cids_from(qs)
    if not cids:
        return {"empty": True}
    d1, d2 = period_from(qs)
    t = today()
    asof = min(d2, t)
    pos = AN.positions(cids, asof)
    first, last = AN.data_range(cids)
    s_from = max(A.month_start(first or d1), A.add_months(A.month_start(asof), -17))
    months = AN.monthly(cids, min(s_from, A.month_start(d1)), A.month_end(max(asof, d2) if d2 <= t else t))
    if months:      # + profit after closing stock for months whose opening and closing stock are known (same store as Management)
        mm = {x["ym"]: x for x in MGM.monthly(cids, dt.date(months[0]["ym"] // 100, months[0]["ym"] % 100, 1),
                                               A.month_end(dt.date(months[-1]["ym"] // 100, months[-1]["ym"] % 100, 1)))}
        months = [dict(x, profit=(mm[x["ym"]]["net_profit"] if x["ym"] in mm and mm[x["ym"]]["stock_adj"] else x.get("profit_before_stock")),
                       profit_stock_adj=bool(x["ym"] in mm and mm[x["ym"]]["stock_adj"])) for x in months]
    lite = lambda x, n=8: {"total": x["total"], "count": x.get("count", len(x["items"])), "items": x["items"][:n],
                           "neg_count": sum(1 for i in x["items"] if i["bal"] < -0.5),
                           "neg_total": -sum(i["bal"] for i in x["items"] if i["bal"] < -0.5),
                           **{k: x[k] for k in ("cash_in_hand", "bank", "note", "lien_total", "lien_count", "credit_total") if k in x}}
    out = {
        "period": {"from": d1.isoformat(), "to": d2.isoformat(), "asof": asof.isoformat()},
        "kpi": kpi_block(cids, d1, d2),
        "positions": {k: lite(pos[k]) for k in ("cash_bank", "od", "receivables", "customer_advances", "payables",
                                                 "supplier_advances", "loans_taken", "loans_advances_given", "taxes",
                                                 "fixed_assets", "investments", "capital", "fixed_deposits")},
        "cash_bank_fd": pos["cash_bank_fd"],      # cash & bank + fixed deposits (FDs beside cash, never inside it)
        "net_liquidity": pos["net_liquidity"], "net_working": pos["net_working"],
        "monthly": months,
        "bridge": AN.cash_flow(cids, d1, d2),
        "top_expense_groups": AN.group_totals(cids, ("dexp", "iexp"), 1, d1, d2)[:8],
        "top_customers": qa3.party_billing(qa3.Ctx(AN, cids, t), qa3.Period(d1, d2, ""), "sales", 8),
        "last_entry": (AN.last_entry_date(cids, t) or t).isoformat(),
    }
    if not qs.get("lite"):       # the classic (/old) page wants ageing in the same call
        out["aging"] = aging_block(cids, asof)
    return out


# ---------------------------------------------------------------- management dashboard (MoM / QTD / YTD / TTM)
DEFS = {
    "revenue": "Sales Accounts in Tally, net of returns, excluding GST.",
    "gross_profit": "Revenue + direct incomes − purchases − direct expenses, ± change in stock only where the closing stock is known "
                    "at both ends of the period (entered under Stock values, fetched from Tally, or Tally's own Stock-in-hand ledger value). "
                    "Otherwise it is shown as ‘before stock adjustment’.",
    "ebitda": "Net profit + interest + depreciation/amortisation + income tax, taking only Indirect-expense ledgers whose name "
              "(or Tally group) says interest, depreciation/amortisation or income/deferred tax. The ledgers used are listed.",
    "net_profit": "Book profit: gross profit + indirect incomes − indirect expenses (same stock rule).",
    "cash": "Cash in hand + bank accounts in credit at the end of the period (today if the period is still running). CC / OD drawn and loans are shown separately, never deducted.",
}


def mg_args(qs):
    t = today()
    if qs.get("upto"):            # new design only: end periods on the last date in the books
        try:
            t = min(t, dt.date.fromisoformat(qs["upto"][0]))
        except ValueError:
            pass
    mode = (qs.get("mode", ["ytd"])[0] or "ytd").lower()
    if mode not in ("mom", "qtd", "ytd", "ttm"):
        mode = "ytd"
    m = (qs.get("month", [""])[0] or "").strip()
    try:
        month = dt.date.fromisoformat(m + "-01") if len(m) == 7 else dt.date.fromisoformat(m) if m else None
    except ValueError:
        month = None
    cids = cids_from(qs)
    if month is None:
        month = AN.last_entry_date(cids, t) or t
    month = min(A.month_start(month), A.month_start(t))
    return cids, mode, month, t


def mgmt_api(qs):
    cids, mode, month, t = mg_args(qs)
    H = MGM.headline(cids, mode, month, t)
    d1, d2 = MG.mode_periods(mode, month, t)["cur"]
    first, last = AN.data_range(cids)
    t_from = A.add_months(month, -11)
    if first:
        t_from = max(t_from, A.month_start(first))
    trend = MGM.monthly(cids, t_from, A.month_end(month))
    ly = MGM.monthly(cids, A.add_months(t_from, -12), A.month_end(A.add_months(month, -12))) if first and A.add_months(t_from, -12) >= A.month_start(first) else []
    cos = {c["id"]: c for c in WH.companies()}
    fys = []
    if first:
        y = A.fy_start(first).year
        while dt.date(y, 4, 1) <= t:
            fys.append(y); y += 1
    return {"mode": mode, "month": month.isoformat()[:7], "today": t.isoformat(), "headline": H, "trend": trend, "trend_ly": ly,
            "cost_mix": MGM.cost_mix(cids, d1, d2), "definitions": DEFS, "fys": fys,
            "data_from": first.isoformat() if first else None,
            "last_entry": (AN.last_entry_date(cids, t) or t).isoformat(),
            "companies": [{"cid": c, "name": MG.A_short(cos.get(c, {})), "last_entry": (AN.last_entry_date([c], t) or t).isoformat()} for c in cids]}


def _books(cids, d1, d2, flows=True):
    """(no-books text, part text) for a period (flows) or a balance-sheet date (flows=False)."""
    cov = RAT.coverage(cids, d1, d2)
    ok = [c for c in cov if (c["flows"] != "none" if flows else c["close"])]
    miss = [c for c in cov if c not in ok]
    if not ok:
        return "No books in Tally for this " + ("period" if flows else "date") + " – " + RA._miss_text(miss) + ".", None
    notes = []
    if miss:
        notes.append(RA._miss_text(miss) + " – nothing included for it (no books yet).")
    if flows:
        notes += [f"{c['name']}: books start {RA.A_d(c['from'])}, so only part of this period." for c in ok if c["flows"] == "partial"]
        idle = [c for c in ok if c.get("last") and c["last"] < d1.isoformat()]
        if idle:
            notes.append("; ".join(f"{c['name']}: no entries in Tally in this period (last entry {RA.A_d(c['last'])})" for c in idle) + ".")
    return None, " ".join(notes) or None


def mgmt_is(qs):
    cids, mode, month, t = mg_args(qs)
    P = MG.mode_periods(mode, month, t)
    k = "ly" if qs.get("cmp", ["prev"])[0] == "ly" else "prev"
    r = MGM.income_statement(cids, P["cur"], P[k])
    r.update(mode=P["mode"], cmp_kind=k, cur_label=MG.short_label(P["mode"], *P["cur"]), cmp_label=MG.short_label(P["mode"], *P[k]))
    (r["nob_cur"], r["part_cur"]), (r["nob_cmp"], r["part_cmp"]) = _books(cids, *P["cur"]), _books(cids, *P[k])
    return r


def mgmt_bs(qs):
    cids, mode, month, t = mg_args(qs)
    P = MG.mode_periods(mode, month, t)
    k = "ly" if qs.get("cmp", ["prev"])[0] == "ly" else "prev"
    d, dc = min(P["cur"][1], t), min(P[k][1], t)
    r = MGM.balance_sheet(cids, d, dc)
    r.update(cmp_kind=k)
    (r["nob_cur"], r["part_cur"]), (r["nob_cmp"], r["part_cmp"]) = _books(cids, d, d, False), _books(cids, dc, dc, False)
    return r


def mgmt_ratios_v2(qs):
    """New dashboard only: as /api/mgmt/ratios, but day counts beyond 999 are shown as '>999 days' and negative
    multiples (loss periods) as 'negative (loss)' / 'n/a (negative base)' instead of e.g. -43.21×."""
    r = dict(mgmt_ratios(qs))
    rows = []
    for x in r.get("ratios", []):
        x = dict(x)
        if x.get("unit") == "days":
            for w in ("cur", "cmp"):
                v = x.get(w)
                if v is not None and abs(v) > 999 and not x.get("cap_" + w):
                    x["cap_" + w] = (">" if v > 0 else "<−") + "999 days"
        if x.get("unit") == "x":
            for w in ("cur", "cmp"):
                if x.get(w) is not None and x[w] < 0:
                    x["cap_" + w] = V2API.ratio_text(x, w)
        rows.append(x)
    r["ratios"] = rows
    return r


def mgmt_ratios(qs):
    cids, mode, month, t = mg_args(qs)
    P = MG.mode_periods(mode, month, t)
    k = "prev" if qs.get("cmp", ["ly"])[0] == "prev" else "ly"
    labels = (MG.short_label(P["mode"], *P["cur"]), MG.short_label(P["mode"], *P[k]))
    r = dict(RAT.sheet(cids, P["cur"], P[k], labels))
    r.update(mode=P["mode"], cmp_kind=k, sections=RA.SECTIONS)
    return r


# ---------------------------------------------------------------- closing stock store
def stock_dates(fy):
    """Books-style month-ends for FY starting 1 Apr fy: opening (31 Mar fy) + 12 month-ends."""
    out = [dt.date(fy, 3, 31)]
    for i in range(12):
        out.append(A.month_end(A.add_months(dt.date(fy, 4, 1), i)))
    return out


def mgmt_stock(qs):
    cids = cids_from(qs)
    t = today()
    try:
        fy = int(qs.get("fy", [""])[0])
    except ValueError:
        fy = A.fy_start(AN.last_entry_date(cids, t) or t).year
    dates = stock_dates(fy)
    cos = {c["id"]: c for c in WH.companies()}
    out = []
    for c in cids:
        det = MGM.stock_detail(c)
        rows = []
        for d in dates:
            e = det.get(d, {})
            rows.append({"date": d.isoformat(), "opening": d.month == 3 and d.year == fy, "future": d > t,
                         "value": e.get("value"), "source": e.get("source"), "manual": e.get("manual"), "tally": e.get("tally"),
                         "ledger": e.get("ledger"), "note": e.get("manual_note") or e.get("tally_note") or e.get("ledger_what") or "",
                         "updated_at": e.get("manual_at") or e.get("tally_at") or ""})
        extra = sorted(d.isoformat() for d in det if d not in dates)
        out.append({"company_id": c, "name": cos[c]["short"] or cos[c]["name"], "tally_name": cos[c]["name"],
                    "has_stock_ledger": MGM.has_stock_ledger(c), "rows": rows, "other_dates": extra,
                    "fy_adjusted": MGM.stock_change([c], dates[0] + dt.timedelta(days=1), dates[-1])["adjusted"]})
    return {"fy": fy, "fy_label": f"FY {fy % 100:02d}-{(fy + 1) % 100:02d}", "companies": out, "editable": stock_editable(),
            "fetch": STOCK_FETCH.status(), "today": t.isoformat()}


def stock_editable():
    return bool(CFG.get("stock_edit_enabled", True))


def stock_post(d):
    if not stock_editable():
        raise ValueError("Editing stock values is switched off on this computer (config stock_edit_enabled).")
    cid = int(d.get("company_id") or 0)
    if cid not in {c["id"] for c in WH.companies()}:
        raise ValueError("unknown company")
    try:
        as_of = dt.date.fromisoformat(str(d.get("as_of") or ""))
    except ValueError:
        raise ValueError("date must be YYYY-MM-DD")
    if as_of != A.month_end(as_of):
        raise ValueError("stock values are kept at month-ends")
    v = d.get("value")
    if v in ("", None):
        val = None
    else:
        try:
            val = float(str(v).replace(",", "").replace("₹", "").strip())
        except ValueError:
            raise ValueError("value must be a number in rupees")
        if not (abs(val) < 1e13):
            raise ValueError("value out of range")
    WH.stock_set(cid, A.d2i(as_of), val, "manual", (d.get("note") or "")[:200])
    return {"ok": True}


class StockFetch:
    """'Fetch closing stock from Tally' button: one company, its FY month-ends,
    one date at a time, in the background. Never part of the automatic sync."""
    def __init__(self):
        self.lock = threading.Lock()
        self.st = {"running": False, "company": "", "done": 0, "total": 0, "current": "", "results": [], "error": "", "finished": None}

    def status(self):
        return dict(self.st, results=list(self.st["results"]))

    def start(self, cid, fy):
        co = next((c for c in WH.companies() if c["id"] == cid), None)
        if not co:
            raise ValueError("unknown company")
        if ENGINE.status.get("running"):
            raise ValueError("A Tally sync is running - try again when it has finished.")
        if not tally_reachable():
            raise ValueError(f"Tally is not reachable on port {CFG['tally_default_port']}.")
        t = today()
        dates = [d for d in stock_dates(fy) if d <= t]
        with self.lock:
            if self.st["running"]:
                raise ValueError("A stock fetch is already running.")
            self.st = {"running": True, "company": co["short"] or co["name"], "done": 0, "total": len(dates), "current": "",
                       "results": [], "error": "", "finished": None, "stop": False}

        def prog(i, n, d8, res):
            self.st["done"] = i
            self.st["current"] = str(d8)
            if res:
                self.st["results"].append(res)

        def job():
            try:
                S.fetch_closing_stock(co["name"], dates, client=ENGINE.client, wh=WH, cid=cid,
                                      timeout=int(CFG.get("stock_fetch_timeout_s", S.STOCK_TIMEOUT_S)), progress=prog,
                                      stop=lambda: self.st.get("stop"))
            except Exception as ex:
                self.st["error"] = f"{type(ex).__name__}: {ex}"
            finally:
                self.st["running"] = False
                self.st["finished"] = dt.datetime.now().isoformat(timespec="seconds")
        threading.Thread(target=job, daemon=True).start()
        return self.status()


STOCK_FETCH = StockFetch()


def mgmt_forecast_full(qs):
    cids = cids_from(qs)
    return MGM.forecast_full(cids, today())


def mgmt_forecast(qs):
    cids = cids_from(qs)
    return MGM.forecast(cids, today())


def aging_block(cids, asof, top=8):
    return {"receivables": AN.aging(cids, asof, "debtors", top), "payables": AN.aging(cids, asof, "creditors", top)}


def aging_api(qs):
    cids = cids_from(qs)
    d1, d2 = period_from(qs)
    asof = min(d2, today())
    return dict(aging_block(cids, asof, int(qs.get("top", ["8"])[0])), asof=asof.isoformat())


def meta():
    cos = WH.companies()
    t = today()
    first, last = AN.data_range([c["id"] for c in cos]) if cos else (None, None)
    return {"companies": [{"id": c["id"], "name": c["name"], "short": c["short"], "last_sync": c["last_sync"],
                           "last_full_sync": c["last_full_sync"], "last_deep_sync": c["last_deep_sync"],
                           "stats": AN.cached(("stats", c["id"]), lambda c=c: WH.stats(c["id"]))} for c in cos],
            "today": t.isoformat(), "data_from": first.isoformat() if first else None,
            "data_to": min(last, t).isoformat() if last else None,
            "fy_start": A.fy_start(t).isoformat(), "sync": ENGINE.status, "tally_reachable": tally_reachable(),
            "auto_sync_minutes": CFG.get("auto_sync_minutes"), "suggestions": qa3.HELP,
            "checks": AN.checks([c["id"] for c in cos], t) if cos else [], "db": AN.cached(("stats", 0), WH.stats)}


def drill(qs):
    cids = cids_from(qs)
    d1, d2 = period_from(qs)
    m = qs.get("metric", ["sales"])[0]
    t = today()
    months = AN.monthly(cids, A.month_start(d1), A.month_end(min(d2, t)))
    key = {"expenses": "expenses", "sales": "sales", "purchases": "purchases", "collections": "collections",
           "profit": "profit_before_stock", "other_income": "other_income", "supplier_payments": "supplier_payments",
           "cash_in": "cash_in", "cash_out": "cash_out", "net_cash": "net_cash"}.get(m, m)
    series = [{"label": x["label"], "ym": x["ym"], "value": x.get(key, 0)} for x in months]
    top, groups = [], []
    if m in ("sales", "purchases"):
        top = qa3.party_billing(qa3.Ctx(AN, cids, t), qa3.Period(d1, d2, ""), "sales" if m == "sales" else "purchase", 15)
        heads = AN.top_ledgers(cids, ("sales",) if m == "sales" else ("purchase",), -1 if m == "sales" else 1, d1, d2, 10)
        groups = [{"label": h["name"], "value": h["amount"]} for h in heads]
    elif m in ("expenses",):
        top = [{"label": x["name"], "value": x["amount"], "sub": x["group"], "id": x["id"]}
               for x in AN.top_ledgers(cids, ("dexp", "iexp"), 1, d1, d2, 15)]
        groups = [{"label": g["group"], "value": g["amount"]} for g in AN.group_totals(cids, ("dexp", "iexp"), 1, d1, d2)[:12]]
    elif m == "other_income":
        top = [{"label": x["name"], "value": x["amount"], "sub": x["group"], "id": x["id"]}
               for x in AN.top_ledgers(cids, ("dinc", "iinc"), -1, d1, d2, 15)]
    elif m in ("collections",):
        top = [{"label": x["name"], "value": x["amount"], "id": x["id"]} for x in AN.cash_by_party(cids, d1, d2, ("debtors",), "in", 15)]
    elif m in ("supplier_payments",):
        top = [{"label": x["name"], "value": x["amount"], "id": x["id"]} for x in AN.cash_by_party(cids, d1, d2, ("creditors",), "out", 15)]
    elif m in ("cash_out",):
        top = [{"label": x["name"], "value": x["amount"], "id": x["id"], "sub": x["group"]} for x in AN.cash_by_party(cids, d1, d2, None, "out", 15)]
    elif m in ("cash_in",):
        top = [{"label": x["name"], "value": x["amount"], "id": x["id"], "sub": x["group"]} for x in AN.cash_by_party(cids, d1, d2, None, "in", 15)]
    elif m == "profit":
        pl = AN.pl(cids, d1, d2)
        top = [{"label": k.replace("_", " ").capitalize(), "value": v} for k, v in pl.items()]
    extra = {"after_stock": profit_stock(cids, d1, d2)} if m == "profit" else {}
    return {"metric": m, "from": d1.isoformat(), "to": d2.isoformat(), "series": series, "top": top, "groups": groups, **extra}


def listing(qs):
    cids = cids_from(qs)
    kind = qs.get("kind", ["receivables"])[0]
    d = dt.date.fromisoformat(qs["asof"][0]) if qs.get("asof") else today()
    pos = AN.positions(cids, d)
    items = pos.get(kind, {"items": []})["items"]
    f = (qs.get("q", [""])[0] or "").lower()
    if f:
        items = [i for i in items if f in i["name"].lower()]
    off, lim = int(qs.get("offset", ["0"])[0]), int(qs.get("limit", ["50"])[0])
    extra = {}
    if kind in ("receivables", "payables"):
        ag = {p["id"]: p for p in AN.aging(cids, d, "debtors" if kind == "receivables" else "creditors")["parties"]}
        items = [dict(i, aging=ag.get(i["id"], {}).get("buckets"), over_90=ag.get(i["id"], {}).get("over_90")) for i in items]
    if kind in ("cash_bank", "fixed_deposits"):      # FDs sit beside cash & bank: both pages carry the combined total
        fd = pos["fixed_deposits"]
        extra = {"fds": fd["total"], "fd_count": fd["count"], "fd_lien": fd["lien_total"], "cash_bank": pos["cash_bank"]["total"],
                 "cash_bank_fd": pos["cash_bank_fd"]["total"], "fd_credit_count": len(fd["credit_items"]), "fd_credit_total": fd["credit_total"]}
    return dict(kind=kind, asof=d.isoformat(), total=round(sum(i["bal"] for i in items), 2), count=len(items),
                items=items[off:off + lim], offset=off, limit=lim, **extra)


def short_party(n):
    w = [x for x in n.split() if x]
    return " ".join((x[:1].upper() + x[1:].lower() if x.isupper() else x).replace("?", "i") for x in w[:2])


def attention(qs):
    """'Needs your attention' cards. Each rule looks at the data and only
    produces a card when it applies. Sorted: red first, then amber, then info."""
    cids = cids_from(qs)
    if not cids:
        return {"items": []}
    d1, d2 = period_from(qs)
    t = today()
    asof = min(d2, t)
    pos = AN.positions(cids, asof)
    out = []
    add = lambda sev, icon, title, detail, action, score=0: out.append(
        {"sev": sev, "icon": icon, "title": title, "detail": detail, "action": action, "score": score})
    # 1. overdrawn bank accounts / net negative cash
    neg = [i for i in pos["cash_bank"]["items"] + pos["od"]["items"] if i["bal"] < -0.5 and i.get("kind") != "od"]   # not a CC / OD drawn
    if neg:
        tot = -sum(i["bal"] for i in neg)
        names = ", ".join(f"{i['name']}{co_suffix(cids, i['company_id'])} {qa3._fmt(-i['bal'])}" for i in neg[:2]) + (f" and {len(neg) - 2} more" if len(neg) > 2 else "")
        only_cash = all(("cash" in i["name"].lower() and "bank" not in i["name"].lower()) for i in neg)
        title = f"Cash in hand is negative by {qa3._fmt(tot)}" if only_cash else \
            f"Bank overdrawn by {qa3._fmt(tot)}" if len(neg) == 1 else f"{len(neg)} accounts overdrawn by {qa3._fmt(tot)} in all"
        detail = (f"{neg[0]['name']}{co_suffix(cids, neg[0]['company_id'])} is in the red" if len(neg) == 1 else f"Largest: {names}")
        add("red", "!", title,
            detail + (f"; total cash & bank {qa3._fmt(pos['cash_bank']['total'])}" if pos["cash_bank"]["total"] < 0 else
                      f"; cash & bank is still {qa3._fmt(pos['cash_bank']['total'])}" if len(neg) > 1 else ""),
            {"type": "list", "kind": "cash_bank"}, 100)
    elif pos["cash_bank"]["total"] < 0:
        add("red", "!", f"Cash & bank is negative ({qa3._fmt(pos['cash_bank']['total'])})", "Check bank balances",
            {"type": "list", "kind": "cash_bank"}, 95)
    # 2. old receivables
    ag = AN.aging(cids, asof, "debtors")
    o90 = ag["buckets"]["91-180"] + ag["buckets"]["180+"]
    rec = pos["receivables"]["total"]
    if rec > 0 and o90 >= max(1000, 0.15 * rec):
        top = [p for p in ag["parties"] if p["over_90"] > 0.5][:3]
        add("amber", "90", f"{qa3._fmt(o90)} unpaid for 90+ days",
            f"{round(o90 / rec * 100)}% of receivables · " + ", ".join(f"{short_party(p['name'])}{co_suffix(cids, p.get('company_id'))} {qa3._fmt(p['over_90'])}" for p in top[:2]),
            {"type": "list", "kind": "receivables"}, 80 + min(15, o90 / max(rec, 1) * 15))
    # 3. old payables
    agp = AN.aging(cids, asof, "creditors")
    p90 = agp["buckets"]["91-180"] + agp["buckets"]["180+"]
    pay = pos["payables"]["total"]
    if pay > 0 and p90 >= max(1000, 0.25 * pay):
        add("amber", "↗", f"{qa3._fmt(p90)} owed to suppliers for 90+ days",
            f"{round(p90 / pay * 100)}% of payables – check for disputes or missed payments",
            {"type": "list", "kind": "payables"}, 60)
    # month series around the as-of date
    first, last = AN.data_range(cids)
    ms = AN.monthly(cids, A.add_months(A.month_start(asof), -12), A.month_end(asof)) if first else []
    ms = [m for m in ms if first and m["ym"] >= A.ym_of(first)]
    cur_ym = A.ym_of(asof)
    ML = lambda m: dt.date(m["ym"] // 100, m["ym"] % 100, 1).strftime("%b %Y")
    full = [m for m in ms if m["ym"] < cur_ym] if asof != A.month_end(asof) else ms
    # 4. expense spike: latest full month vs the month before
    if len(full) >= 2:
        a, b = full[-1], full[-2]
        if b["expenses"] > 0 and a["expenses"] > 1.4 * b["expenses"] and a["expenses"] - b["expenses"] > 50000:
            add("amber", "↑", f"Expenses up {round((a['expenses'] - b['expenses']) / b['expenses'] * 100)}% in {ML(a)}",
                f"{qa3._fmt(a['expenses'])} vs {qa3._fmt(b['expenses'])} in {ML(b)}",
                {"type": "drill", "metric": "expenses", "from": f"{a['ym']//100}-{a['ym']%100:02d}-01",
                 "to": A.month_end(dt.date(a['ym'] // 100, a['ym'] % 100, 1)).isoformat()}, 70)
    # 5. no billing in recent months
    if ms:
        with_sales = [m for m in ms if m["sales"] > 0.5]
        if with_sales:
            lastm = with_sales[-1]
            gap = [m for m in ms if m["ym"] > lastm["ym"]]
            if len(gap) >= 2 or (len(gap) == 1 and asof.day >= 20):
                add("amber", "₹0", f"No sales billed since {ML(lastm)}",
                    f"{len(gap)} month{'' if len(gap) == 1 else 's'} without a sales invoice – check pending invoicing",
                    {"type": "drill", "metric": "sales"}, 75)
    # 6. no customer receipts in the latest full month while customers owe money
    if full and rec > 0 and full[-1]["collections"] < 0.5:
        add("amber", "⏸", f"No customer receipts in {ML(full[-1])}",
            f"Customers still owe {qa3._fmt(rec)}", {"type": "drill", "metric": "collections"}, 65)
    # 7. loss for the period
    pl = AN.pl(cids, d1, asof)
    ps = profit_stock(cids, d1, asof)
    if pl["sales"] > 0 and ps["basis"] != "before_stock":
        if ps["value"] < 0:
            upto = "" if ps["basis"] == "after_stock" else f" (to {qa3.nice_date(dt.date.fromisoformat(ps['to']))})"
            add("info", "−", f"Loss of {qa3._fmt(-ps['value'])} after closing stock{upto}",
                "Includes the change in the closing stock entered or fetched under Stock values", {"type": "drill", "metric": "profit"}, 40)
    elif pl["sales"] > 0 and pl["net_profit_before_stock"] < 0:
        add("info", "−", f"Loss of {qa3._fmt(-pl['net_profit_before_stock'])} before stock adjustment",
            "Closing stock is not in the books yet – add it for the real profit", {"type": "drill", "metric": "profit"}, 40)
    # 8. customer advances larger than receivables
    ca = pos["customer_advances"]["total"]
    if ca > 0 and ca > rec:
        add("info", "⇄", f"Customers have paid {qa3._fmt(ca)} in advance",
            "More than they owe – goods or services still to be delivered/billed", {"type": "list", "kind": "customer_advances"}, 35)
    # 9. data health: vouchers dated in the future
    fut = WH.q1(f"SELECT COUNT(*) FROM vouchers WHERE company_id IN ({','.join(str(int(c)) for c in cids)}) AND date>? AND cancelled=0",
                (A.d2i(t),))[0]
    if fut:
        add("info", "⏱", f"{fut} voucher(s) dated in the future", "Tally's closing balances include them; this MIS shows today's position",
            {"type": "checks"}, 20)
    rank = {"red": 0, "amber": 1, "info": 2}
    out.sort(key=lambda x: (rank[x["sev"]], -x["score"]))
    return {"asof": asof.isoformat(), "items": out}


# ---------------------------------------------------------------- local voice (optional, offline only)
_WHISPER = {"model": None, "err": None}
_WHISPER_LOCK = threading.Lock()


def voice_status():
    if str(CFG.get("voice", "auto")).lower() == "off":
        return {"available": False, "reason": "Voice input is switched off in config.json"}
    import importlib.util
    if importlib.util.find_spec("faster_whisper") is None:
        return {"available": False, "reason": "Install faster-whisper (pip install faster-whisper) and a model to enable offline voice input"}
    mdir = os.path.join(HERE, CFG.get("whisper_model_dir", "models"))
    return {"available": True, "model": CFG.get("whisper_model", "small"), "model_dir": mdir, "err": _WHISPER["err"]}


def _decode_audio(audio_bytes):
    """Any voice recording (webm, ogg/opus, m4a, mp3, wav) -> 16 kHz mono float32 for Whisper.
    Uses PyAV (installed with faster-whisper; it bundles FFmpeg). Works with old and new PyAV
    versions (faster-whisper's own loader breaks on PyAV 15+)."""
    import io, av, numpy as np
    rs = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=16000)
    buf = io.BytesIO()
    with av.open(io.BytesIO(audio_bytes), mode="r") as c:
        frames = c.decode(audio=0)
        while True:
            try:
                fr = next(frames)
            except StopIteration:
                break
            except av.error.InvalidDataError:
                continue
            fr.pts = None
            for o in rs.resample(fr):
                buf.write(o.to_ndarray().tobytes())
        for o in rs.resample(None):
            buf.write(o.to_ndarray().tobytes())
    return np.frombuffer(buf.getvalue(), dtype=np.int16).astype(np.float32) / 32768.0


def _whisper_model():
    st = voice_status()
    if not st["available"]:
        raise RuntimeError(st["reason"])
    with _WHISPER_LOCK:
        if _WHISPER["model"] is None:
            from faster_whisper import WhisperModel
            name = CFG.get("whisper_model", "small")
            local = os.path.join(st["model_dir"], name)
            # local_files_only: never download anything at run time - audio and models stay on this PC
            _WHISPER["model"] = WhisperModel(local if os.path.isdir(local) else name, device="cpu", compute_type="int8",
                                             download_root=st["model_dir"], local_files_only=True)
    return _WHISPER["model"]


def voice_model_ready():
    """Telegram: faster-whisper installed AND the model files are on this PC."""
    st = voice_status()
    if not st["available"]:
        return False
    name = CFG.get("whisper_model", "small")
    return os.path.isfile(os.path.join(st["model_dir"], name, "model.bin")) or _WHISPER["model"] is not None


def voice_transcribe_tg(audio_bytes, prompt=""):
    """Telegram voice note -> English question text. Whisper 'translate' turns Hindi / Hinglish
    speech into English the Q&A understands ("Alpha ka cash kitna hai" -> "How much is Alpha's cash?");
    English speech comes back as it was said. The prompt (company names + common question words)
    helps it spell names and accounting words right."""
    try:
        m = _whisper_model()
        segs, info = m.transcribe(_decode_audio(audio_bytes), task="translate", beam_size=1, vad_filter=True,
                                  initial_prompt=prompt or None)
        return {"ok": True, "text": " ".join(s.text.strip() for s in segs).strip(), "language": getattr(info, "language", "")}
    except Exception as ex:
        _WHISPER["err"] = f"{type(ex).__name__}: {ex}"
        return {"ok": False, "error": _WHISPER["err"]}


def voice_transcribe(audio_bytes):
    st = voice_status()
    if not st["available"]:
        return {"ok": False, "error": st["reason"]}
    try:
        segs, info = _whisper_model().transcribe(_decode_audio(audio_bytes), beam_size=1, vad_filter=True)
        text = " ".join(s.text.strip() for s in segs).strip()
        return {"ok": True, "text": text, "language": getattr(info, "language", "")}
    except Exception as ex:
        _WHISPER["err"] = f"{type(ex).__name__}: {ex}"
        return {"ok": False, "error": "Voice model not available offline: " + _WHISPER["err"]}


# ---------------------------------------------------------------- access codes + WhatsApp
ACCESS = AC.Access(os.path.join(HERE, "data", "access.db"))
WA_SET = WA.Settings(os.path.join(HERE, "data", "whatsapp_private.json"))
def _brand():
    """Product name shown in WhatsApp replies: 'MIS Tool' unless a neutral one was set (never a group / old brand)."""
    b = (WA_SET.load().get("brand") or "").strip()
    return "MIS Tool" if not b or re.search(r"team\s*24|aifyn", b, re.I) else b



def wa_ask(q, ids):
    """Q&A for one WhatsApp person: only their company ids, never a fallback to others."""
    valid = {c["id"] for c in WH.companies()}
    ids = [int(i) for i in ids if int(i) in valid]
    if not ids:
        return {"ok": False, "headline": "Your companies are not in the MIS right now. Please contact the office."}
    return tag_companies(qa3.answer(q, AN, ids, today(), CFG), ids)


def wa_voice(audio):
    r = voice_transcribe(audio) if voice_status().get("available") else {"ok": False}
    return r.get("text") if r.get("ok") else None


BOT = AC.Bot(ACCESS, wa_ask, lambda: WH.companies(), voice=wa_voice if voice_status().get("available") else None,
             brand=_brand(), chart_png=AC.chart_png)
BOT.short = qa3.co_short
CHANNEL = WA.Channel(WA_SET, BOT, log=lambda *a: print(*a, flush=True))
TUNNEL = WA.Tunnel(HERE, log=lambda *a: print(*a, flush=True))


# ---------------------------------------------------------------- Telegram (optional; starts only with a token)
def tg_companies():
    o = CFG.get("company_display_names")
    return [{"id": c["id"], "name": V2API.company_label(c, o)} for c in WH.companies()]


def tg_ask(q, ids):
    """Same engine and wording as the new design's Ask bar (/api/v2/ask), for one Telegram user's
    companies only, with the dashboard's default period (this FY to date)."""
    valid = {c["id"] for c in WH.companies()}
    ids = [int(i) for i in ids if int(i) in valid]
    if not ids:
        return {"ok": False, "headline": "Your companies are not in the MIS right now. Please contact the office."}
    t = today()
    fy = dt.date(t.year if t.month >= 4 else t.year - 1, 4, 1)
    # Telegram has no "opened year": balances are as on TODAY, flows this FY to date. (It used to move to the
    # latest FY with entries when the books stopped before this FY - that made "bank balance now" answer
    # as on 31 Mar. The "Last entry in Tally" line now says how far the books go instead.)
    dp = ask_default_period({"from": [fy.isoformat()], "to": [t.isoformat()], "period": ["fy"]})
    r = tag_companies(qa3.answer(q, AN, ids, t, CFG, default_period=dp), ids)
    return V2API.relabel(V2API.neutral(r), V2API.company_names(WH.companies(), CFG.get("company_display_names")))


def tg_samples(ids):
    return V2API.sample_questions(qa3, AN, [int(i) for i in ids], today())


TG_TOKENS = TGB.TokenStore(os.path.join(HERE, "data", "telegram_token.txt"))
MIS_BUILD = "3-1122-night"
# owner tools: licence switch, remote-admin owner id, log retention, Google Sheet backup (all local; data/owner_settings.json)
OWNER = OPS.Ops(os.path.join(HERE, "data"), ACCESS, log=lambda *a: print("[owner]", *a, flush=True))


def tg_brief(cos, when):
    """Daily brief blocks for a person's companies (names exactly as in Tally)."""
    ls = {c["id"]: c.get("last_sync") for c in WH.companies()}
    return OPS.brief_text(AN, cos, when, today(), qa3._fmt, last_sync=ls, esc=TGB.esc)


def mis_status():
    cos = WH.companies()
    return {"version": MIS_BUILD, "companies": len(cos),
            "last_sync": max([c.get("last_sync") or "" for c in cos] or [""]).replace("T", " ") or None}


def remove_company(cid, stop_sync, channel="admin"):
    """Remove ONE company from the MIS warehouse (never Tally): database backup first, then its rows,
    then it is taken off every person's access list; cached answers are dropped (data_version)."""
    if ENGINE.status.get("running"):
        raise ValueError("A sync is running - please wait for it to finish, then try again.")
    r = WH.remove_company(int(cid), os.path.join(HERE, "_backup"), stop_sync=bool(stop_sync))
    n = ACCESS.drop_company(int(cid), r["name"])
    ACCESS.note("company removed" + (" (sync stopped)" if stop_sync else " (data only)"),
                f"{sum(r['rows'].values())} rows; backup {os.path.basename(r['backup'])}", [r["name"]], True, channel=channel)
    r["people_updated"] = n
    return r


TG = TGB.TelegramBot(ACCESS, TG_TOKENS, tg_ask, tg_companies, samples=tg_samples, voice=voice_transcribe_tg,
                     voice_ready=voice_model_ready, api_base=lambda: (os.environ.get("MIS_TELEGRAM_API") or CFG.get("telegram_api_base") or TGB.DEFAULT_API),
                     log=lambda *a: print(*a, flush=True), short=qa3.co_short, ops=OWNER,
                     admin={"status": mis_status, "remove_company": remove_company,
                            "companies": lambda: [{"id": c["id"], "name": c["name"]} for c in WH.companies()]}, brief=tg_brief)


def answer_text(r):
    """Plain text of an Ask answer for the activity log (headline, rows, note)."""
    L = [re.sub(r"\*([^*\n]{1,200})\*", r"\1", str(r.get("headline") or ""))]
    for x in r.get("rows") or []:
        if isinstance(x, dict) and x.get("label") is not None:
            L.append(f"{x.get('label')}: {x.get('fmt', x.get('value', ''))}")
    if r.get("dates") and " · ".join(r["dates"]) not in str(r.get("note") or ""):
        L[1:1] = [str(x) for x in r["dates"]]
    if r.get("note"):
        L.append(str(r["note"]))
    return "\n".join(L)


def owner_public():
    s = OWNER.load()
    return {"owner_ids": OWNER.owner_ids(), "licence": OWNER.licence(), "sheet": OWNER.sheet_public(),
            "retention_days": OWNER.retention_days(), "brief": s.get("brief"), "hide_names": bool(s.get("hide_names")),
            "telegram": {"username": TG.st.get("username", ""), "running": TG.status().get("running")}}


def owner_post(path, d):
    if path == "owner":
        ok, msg = OWNER.set_owner_ids(d.get("ids"), d.get("current"))
        if ok:
            ACCESS.note("owner Telegram id changed", "", (), True)
        return {"ok": ok, "message": msg, "settings": owner_public()}
    if path == "sheet":
        ok, msg = OWNER.set_sheet(d.get("url"), d.get("secret"), d.get("enabled"), clear=bool(d.get("clear")))
        return {"ok": ok, "message": msg, "settings": owner_public()}
    if path == "sheet-test":
        ok, msg = OWNER.test_row()
        return {"ok": ok, "message": msg}
    if path == "sheet-sync":
        try:
            n = OWNER.sync_once()
            return {"ok": True, "message": f"{n} row(s) sent", "settings": owner_public()}
        except Exception as ex:
            return {"ok": False, "message": str(ex)}
    if path == "sheet-rebuild":            # owner button "Rebuild Sheet from MIS log" (needs Apps Script v2)
        if not d.get("confirm"):
            return {"ok": False, "message": "Please confirm the rebuild."}
        r = OWNER.rebuild(force=bool(d.get("force")))
        r.setdefault("message", r.get("error", ""))
        r["settings"] = owner_public()
        return r
    if path == "brief":
        def f(s):
            b = s["brief"]
            if d.get("default") in ("morning", "evening", "both", "off"):
                b["default"] = d["default"]
            for k in ("morning", "evening"):
                if re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", str(d.get(k) or "")):
                    b[k] = d[k]
        OWNER.update(f)
        return {"ok": True, "settings": owner_public()}
    if path == "retention":
        days = max(90, int(d.get("days") or 90))
        OWNER.update(lambda s: s.__setitem__("retention_days", days))
        return {"ok": True, "settings": owner_public()}
    if path == "names":
        OWNER.update(lambda s: s.__setitem__("hide_names", bool(d.get("on"))))
        return {"ok": True, "settings": owner_public()}
    raise ValueError("unknown action")


def licence_banner(html_text):
    """When the licence is paused, every page shows a notice (nothing is deleted, the figures stay)."""
    lic = OWNER.licence()
    if lic["active"]:
        return html_text
    note = ('<div id="mis-licence-note" style="position:sticky;top:0;z-index:99999;background:#7a2e0e;color:#fff;'
            'padding:8px 14px;font:600 13px system-ui,sans-serif;text-align:center">Service paused – please contact your '
            'administrator. Your data is safe; nothing has been deleted.</div>')
    return re.sub(r"(<body[^>]*>)", lambda m: m.group(1) + note, html_text, count=1)


def telegram_post(path, d):
    if path == "token":
        TG_TOKENS.save(d.get("token"))
        r = TG.test_token()
        TG.restart()
        return {"ok": True, "saved": True, "test": r}
    if path == "test":
        return TG.test_token(d.get("token"))
    if path == "remove":
        TG_TOKENS.clear()
        TG.restart()
        return {"ok": True, "env_token": TG_TOKENS.source() == "environment variable"}
    raise ValueError("unknown action")


def access_companies():
    return [{"id": c["id"], "name": c["name"], "short": qa3.co_short(c["name"])} for c in WH.companies()]


def _co_list(ids):
    m = {c["id"]: c for c in WH.companies()}
    return [{"id": int(i), "name": m[int(i)]["name"]} for i in ids if int(i) in m]


def access_post(path, d):
    """Admin actions from the Access page (this computer only)."""
    pid = int(d.get("id") or 0)
    if path == "add":
        pid, code = ACCESS.add_person(d.get("name"), _co_list(d.get("companies") or []), d.get("note") or "")
        return {"ok": True, "id": pid, "code": code}
    if path == "update":
        ACCESS.update_person(pid, d.get("name"), _co_list(d["companies"]) if "companies" in d else None, d.get("note"))
        return {"ok": True}
    if path == "regenerate":
        return {"ok": True, "code": ACCESS.regenerate(pid)}
    if path == "revoke":
        ACCESS.revoke(pid); return {"ok": True}
    if path == "unlink":
        ACCESS.unlink(pid); return {"ok": True}
    if path == "delete":
        ACCESS.delete(pid); return {"ok": True}
    if path == "settings":
        r = WA_SET.update(d)
        BOT.brand = _brand()
        return {"ok": True, "settings": r}
    if path == "try":
        import base64
        reps = BOT.handle(d.get("phone") or "", d.get("text") or "", channel="test")
        return {"ok": True, "replies": [{"type": r["type"], "body": r.get("body", ""), "caption": r.get("caption", ""),
                                          "img": ("data:image/png;base64," + base64.b64encode(r["png"]).decode()) if r.get("png") else ""}
                                         for r in reps]}
    if path == "tunnel/start":
        st = WA_SET.load()
        return {"ok": True, "tunnel": TUNNEL.start(CHANNEL.port or st["webhook_port"], st.get("tunnel_token") or "")}
    if path == "tunnel/stop":
        return {"ok": True, "tunnel": TUNNEL.stop()}
    return {"ok": False, "error": "unknown action"}


def access_state():
    st = WA_SET.public()
    st["webhook_port"] = CHANNEL.port
    t = TUNNEL.status()
    if st.get("public_url") and st.get("tunnel_token_set"):
        t["url"] = t["url"] or (st["public_url"] if t["state"] == "running" else "")
    return {"settings": st, "tunnel": t, "channel": CHANNEL.stats, "voice": voice_status().get("available", False),
            "companies": access_companies()}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        b = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(b)

    def _json(self, obj):
        if getattr(self, "_neutral", False):      # new design (/v2): source-neutral wording
            obj = V2API.relabel(V2API.neutral(obj), V2API.company_names(WH.companies(), CFG.get("company_display_names")))
        self._send(200, json.dumps(obj, default=str))

    def _guard(self):
        # only this computer may talk to the server (it binds 127.0.0.1 anyway)
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def do_GET(self):
        if not self._guard():
            return self._send(403, "forbidden", "text/plain")
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        # new design: /api/v2/<x> is the same data as /api/<x>, with source-neutral wording (see v2_api.md)
        self._neutral = u.path.startswith("/api/v2/") or u.path.startswith("/api/ux/")
        if u.path.startswith("/api/v2/") and u.path not in ("/api/v2/mgmt/ratios", "/api/v2/mgmt/forecast"):
            u = u._replace(path="/api/" + u.path[len("/api/v2/"):])
        if u.path in ("/api/v2/mgmt", "/api/v2/mgmt/is", "/api/v2/mgmt/bs", "/api/v2/mgmt/ratios") or (self._neutral and u.path in ("/api/mgmt", "/api/mgmt/is", "/api/mgmt/bs")):
            # new design: periods end on the last date in the books (not the calendar date), so every label agrees
            try:
                le = AN.last_entry_date(cids_from(qs), today())
                if le:
                    qs["upto"] = [le.isoformat()]
            except Exception:
                pass
        try:
            if u.path in ("/", "/index.html"):
                return self._send(200, licence_banner(open(os.path.join(HERE, "mis_dashboard.html"), encoding="utf-8").read()), "text/html; charset=utf-8")
            if u.path in ("/v2", "/v2/", "/new"):
                return self._send(200, licence_banner(open(os.path.join(HERE, "mis_dashboard_v2.html"), encoding="utf-8").read()), "text/html; charset=utf-8")
            if u.path == "/api/version":
                return self._json({"app": APP_ID, "folder": HERE, "pid": os.getpid()})
            if u.path in ("/companies", "/companies/"):
                return self._send(200, licence_banner(open(os.path.join(HERE, "companies.html"), encoding="utf-8").read()), "text/html; charset=utf-8")
            if u.path in ("/telegram-setup", "/telegram-setup/"):
                return self._send(200, licence_banner(open(os.path.join(HERE, "telegram_setup.html"), encoding="utf-8").read()), "text/html; charset=utf-8")
            if u.path == "/api/telegram/status":
                return self._json(TG.status())
            if u.path in ("/owner-setup", "/owner-setup/", "/setup"):
                return self._send(200, licence_banner(open(os.path.join(HERE, "owner_setup.html"), encoding="utf-8").read()), "text/html; charset=utf-8")
            if u.path in ("/sheet-guide", "/sheet-guide/"):
                return self._send(200, open(os.path.join(HERE, "SHEET_BACKUP_GUIDE.md"), encoding="utf-8").read(), "text/plain; charset=utf-8")
            if u.path == "/sheet-guide/script":
                return self._send(200, open(os.path.join(HERE, "sheet_backup_script.gs"), encoding="utf-8").read(), "text/plain; charset=utf-8")
            if u.path == "/api/owner/settings":
                return self._json(owner_public())
            if u.path in ("/access", "/access/"):
                return self._send(200, licence_banner(open(os.path.join(HERE, "access.html"), encoding="utf-8").read()), "text/html; charset=utf-8")
            if u.path == "/api/access/people":
                return self._json({"people": ACCESS.people(), "companies": access_companies()})
            if u.path == "/api/access/audit":
                hours = qs.get("hours", [""])[0]
                before = qs.get("before", [""])[0]
                log, more = ACCESS.audit_page(min(500, int(qs.get("limit", ["200"])[0])), hours=float(hours) if hours else None,
                                             before=int(before) if before.isdigit() else None)
                names = not OWNER.load().get("hide_names")
                pm = OWNER.people_map()
                for r in log:
                    r["companies"] = ", ".join(qa3.co_short(x) for x in (r["companies"] or "").split(", ") if x)
                    r["who"] = OWNER.who(r, names, people=pm)   # as on the People tab; the owner is always "Owner"
                    r.pop("person", None)                     # raw stored name never sent (owner masking)
                    r.pop("phone", None)
                return self._json({"log": log, "more": more, "retention_days": OWNER.retention_days(),
                                   "sheet": OWNER.sheet_public()})
            if u.path == "/api/access/state":
                return self._json(access_state())
            if u.path == "/api/tally/companies":
                return self._json(tally_companies())
            if u.path in ("/old", "/old/", "/classic"):
                return self._send(200, open(os.path.join(HERE, "mis_dashboard_classic.html"), encoding="utf-8").read(), "text/html; charset=utf-8")
            if u.path == "/api/meta":
                m = meta(); m["display_name"] = CFG.get("display_name") or ""; m["voice"] = voice_status()
                m["licence"] = OWNER.licence()
                if self._neutral:
                    m["source"] = CFG.get("source_name") or "Tally"
                return self._json(m)
            if u.path == "/api/aging":
                return self._json(tag_companies(aging_api(qs), cids_from(qs)))
            if u.path == "/api/attention":
                return self._json(attention(qs))
            if u.path == "/api/voice/status":
                return self._json(voice_status())
            if u.path == "/api/overview":
                return self._json(tag_companies(overview(qs), cids_from(qs)))
            if u.path == "/api/mgmt":
                return self._json(tag_companies(mgmt_api(qs), cids_from(qs)))
            if u.path == "/api/mgmt/is":
                return self._json(tag_companies(mgmt_is(qs), cids_from(qs)))
            if u.path == "/api/mgmt/bs":
                return self._json(tag_companies(mgmt_bs(qs), cids_from(qs)))
            if u.path == "/api/v2/mgmt/ratios":
                return self._json(tag_companies(mgmt_ratios_v2(qs), cids_from(qs)))
            if u.path == "/api/v2/mgmt/forecast":
                return self._json(tag_companies(mgmt_forecast_full(qs), cids_from(qs)))
            if u.path == "/api/mgmt/ratios":
                return self._json(tag_companies(mgmt_ratios(qs), cids_from(qs)))
            if u.path == "/api/mgmt/stock":
                return self._json(mgmt_stock(qs))
            if u.path == "/api/mgmt/stock/fetch":
                return self._json(STOCK_FETCH.status())
            if u.path == "/api/ux/brief":
                cids = cids_from(qs)
                return self._json(UXM.briefing(cids, today()) if cids else {"empty": True})
            if u.path == "/api/ux/parties":
                cids = cids_from(qs)
                side = qs.get("side", ["rec"])[0]
                if side not in ("rec", "pay"):
                    return self._json({"error": "side must be rec or pay"})
                return self._json(PTY.summary_view(cids, today(), side) if cids else {"empty": True})
            if u.path == "/api/ux/parties/list":
                cids = cids_from(qs)
                side = qs.get("side", ["rec"])[0]
                if side not in ("rec", "pay"):
                    return self._json({"error": "side must be rec or pay"})
                g = lambda k, d: (qs.get(k, [d])[0] or d)
                try:
                    off, lim, dr = max(0, int(g("offset", "0"))), min(1000, max(1, int(g("limit", "50")))), (1 if g("dir", "-1") == "1" else -1)
                except ValueError:
                    off, lim, dr = 0, 50, -1
                return self._json(PTY.list(cids, today(), side, g("q", ""), g("sort", "bal"), dr, off, lim, g("tab", "owe")) if cids else {"empty": True})
            if u.path == "/api/ux/party":
                cids = cids_from(qs)
                side = qs.get("side", ["rec"])[0]
                try:
                    lid = int(qs.get("id", ["0"])[0])
                except ValueError:
                    lid = 0
                if side not in ("rec", "pay") or not lid:
                    return self._json({"error": "side and id needed"})
                return self._json(PTY.party(cids, today(), side, lid) if cids else {"empty": True})
            if u.path == "/api/ux/movers":
                cids = cids_from(qs)
                return self._json(UXM.movers(cids, today()) if cids else {"empty": True})
            if u.path == "/api/ux/alerts":
                cids = cids_from(qs)
                sv = (qs.get("since", [""])[0] or "")
                try:
                    since = dt.date.fromisoformat(sv) if sv else None
                except ValueError:
                    since = None
                return self._json(UXM.alerts(cids, since, today()) if cids else {"empty": True})
            if u.path == "/api/mgmt/forecast":
                return self._json(tag_companies(mgmt_forecast(qs), cids_from(qs)))
            if u.path == "/api/drill":
                return self._json(tag_companies(drill(qs), cids_from(qs)))
            if u.path == "/api/list":
                return self._json(tag_companies(listing(qs), cids_from(qs)))
            if u.path == "/api/ledger":
                d1, d2 = period_from(qs)
                return self._json(AN.ledger_statement(int(qs["id"][0]), d1, d2, int(qs.get("limit", ["200"])[0]),
                                                      int(qs.get("offset", ["0"])[0])))
            if u.path == "/api/bridge":
                d1, d2 = period_from(qs)
                return self._json(AN.cash_flow(cids_from(qs), d1, d2))
            if u.path == "/api/search":
                return self._json(tag_companies(AN.search_ledgers(cids_from(qs), qs.get("q", [""])[0]), cids_from(qs)))
            if u.path == "/api/sample_questions":
                return self._json(V2API.sample_questions(qa3, AN, cids_from(qs), today()))
            if u.path == "/api/ask":
                t0 = time.time()
                r = qa3.answer(qs.get("q", [""])[0], AN, cids_from(qs), today(), CFG,
                               default_period=ask_default_period(qs))
                r["ms"] = int((time.time() - t0) * 1000)
                if r.get("dates") and not getattr(self, "_neutral", False):
                    # original dashboard (/): the date lines go in front of the note (no page change needed)
                    r["note"] = " · ".join(r["dates"]) + (". " + r["note"] if r.get("note") else "")
                try:                    # activity log: the full question and reply, also for the dashboard Ask bar
                    ACCESS.log_answer(None, "", "", "dashboard", qs.get("q", [""])[0], _co_list(cids_from(qs)), r.get("ok", False),
                                      r["ms"], answer=answer_text(r), heard=qs.get("heard", [None])[0], chart=bool(r.get("chart")),
                                      mode="voice" if qs.get("heard") or qs.get("voice") else "text")
                except Exception as ex:
                    print("[mis] activity log not written:", ex, flush=True)
                return self._json(tag_companies(r, cids_from(qs)))
            if u.path == "/api/sync/status":
                return self._json({"sync": ENGINE.status, "tally_reachable": tally_reachable(),
                                   "queue": [{"kind": k, "companies": list(c)} for k, c in list(ENGINE.queue)],
                                   "companies": [{"name": c["short"], "last_sync": c["last_sync"]} for c in WH.companies()],
                                   "log": [dict(r) for r in WH.q("SELECT ts, kind, detail, ms, bytes, vouchers FROM sync_log ORDER BY id DESC LIMIT 15")]})
            return self._send(404, "not found", "text/plain")
        except Exception as ex:
            traceback.print_exc()
            return self._json({"error": f"{type(ex).__name__}: {ex}"})

    def do_POST(self):
        self._neutral = False
        if not self._guard():
            return self._send(403, "forbidden", "text/plain")
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        if u.path == "/api/sync/start":
            kind = qs.get("kind", ["auto"])[0]
            if kind not in ("auto", "incremental", "backfill", "full", "deep", "items"):
                kind = "auto"
            only = [x for x in qs.get("company", []) if x.strip()] or None
            if not tally_reachable():
                return self._json({"started": False, "reason": f"Tally is not reachable on port {CFG['tally_default_port']}. "
                                   "Open Tally with the company loaded (F1 > Settings > Connectivity: TallyPrime acts as Server/Both, port 9000)."})
            r = ENGINE.run_async(kind, only=only, queue=bool(only) or qs.get("queue", [""])[0] == "1")
            return self._json({"started": r is True, "queued": r == "queued",
                               "reason": "" if r else "A sync is already running - please wait for it to finish."})
        if u.path == "/api/voice":
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 15 * 1024 * 1024:
                return self._json({"ok": False, "error": "no audio"})
            return self._json(voice_transcribe(self.rfile.read(n)))
        if u.path.startswith("/api/telegram/"):
            if self.headers.get("X-MIS") != "1":
                return self._send(403, "forbidden", "text/plain")
            n = int(self.headers.get("Content-Length") or 0)
            try:
                d = json.loads(self.rfile.read(n) or b"{}") if 0 < n < 64 * 1024 else {}
                return self._json(telegram_post(u.path[len("/api/telegram/"):], d))
            except ValueError as ex:
                return self._json({"ok": False, "error": str(ex)})
            except Exception as ex:
                return self._json({"ok": False, "error": TGB.scrub(f"{type(ex).__name__}: {ex}")})
        if u.path.startswith("/api/owner/") or u.path == "/api/companies/remove":
            if self.headers.get("X-MIS") != "1":
                return self._send(403, "forbidden", "text/plain")
            n = int(self.headers.get("Content-Length") or 0)
            try:
                d = json.loads(self.rfile.read(n) or b"{}") if 0 < n < 64 * 1024 else {}
                if u.path == "/api/companies/remove":
                    return self._json(companies_remove_post(d))
                return self._json(owner_post(u.path[len("/api/owner/"):], d))
            except ValueError as ex:
                return self._json({"ok": False, "error": str(ex), "message": str(ex)})
            except Exception as ex:
                traceback.print_exc()
                return self._json({"ok": False, "error": f"{type(ex).__name__}: {ex}"})
        if u.path.startswith("/api/access/"):
            # custom header = browsers on other sites cannot send this without a CORS pre-flight we never allow
            if self.headers.get("X-MIS") != "1":
                return self._send(403, "forbidden", "text/plain")
            n = int(self.headers.get("Content-Length") or 0)
            try:
                d = json.loads(self.rfile.read(n) or b"{}") if 0 < n < 1024 * 1024 else {}
                return self._json(access_post(u.path[len("/api/access/"):], d))
            except ValueError as ex:
                return self._json({"ok": False, "error": str(ex)})
            except Exception as ex:
                traceback.print_exc()
                return self._json({"ok": False, "error": f"{type(ex).__name__}: {ex}"})
        if u.path in ("/api/mgmt/stock", "/api/mgmt/stock/fetch", "/api/mgmt/stock/fetch/stop"):
            if self.headers.get("X-MIS") != "1":
                return self._send(403, "forbidden", "text/plain")
            n = int(self.headers.get("Content-Length") or 0)
            try:
                d = json.loads(self.rfile.read(n) or b"{}") if 0 < n < 65536 else {}
                if u.path == "/api/mgmt/stock":
                    return self._json(stock_post(d))
                if u.path == "/api/mgmt/stock/fetch/stop":
                    STOCK_FETCH.st["stop"] = True
                    return self._json({"ok": True})
                return self._json({"ok": True, "fetch": STOCK_FETCH.start(int(d.get("company_id") or 0), int(d.get("fy") or 0))})
            except ValueError as ex:
                return self._json({"ok": False, "error": str(ex)})
            except Exception as ex:
                traceback.print_exc()
                return self._json({"ok": False, "error": f"{type(ex).__name__}: {ex}"})
        if u.path == "/api/sync/stop":
            ENGINE.stop_flag = True
            return self._json({"stopping": True})
        return self._send(404, "not found", "text/plain")


def warm_up_loop():
    """Pre-computes the default screen in the background - at start-up and
    again after every sync - so opening the dashboard is instant."""
    seen = None
    while True:
        try:
            v = AN.version()
            if v != seen and not ENGINE.status.get("running"):
                seen = v
                t0 = time.time()
                for c in [[c["id"] for c in WH.companies()]] + [[c["id"]] for c in WH.companies()]:
                    q = {"c": [",".join(map(str, c))], "lite": ["1"]}
                    overview(q); aging_api(q); attention(q)
                    mgmt_api(q); mgmt_forecast(q); mgmt_ratios(q)
                meta()
                print(f"[mis] dashboard ready ({int((time.time() - t0) * 1000)} ms to pre-compute)", flush=True)
        except Exception as ex:
            print("[mis] warm-up skipped:", ex, flush=True)
        time.sleep(5)


APP_ID = "aifyn-mis-v3"      # internal id only (never shown); keeps the single-instance check working



def companies_remove_post(d):
    """Companies page > Remove company. The name must be typed exactly as in Tally."""
    cid = int(d.get("id") or 0)
    co = {c["id"]: c for c in WH.companies()}.get(cid)
    if not co:
        raise ValueError("That company is not in the MIS.")
    if (d.get("confirm") or "").strip() != co["name"]:
        raise ValueError("To confirm, type the company name exactly as shown: " + co["name"])
    mode = d.get("mode")
    if mode not in ("stop", "data"):
        raise ValueError("Choose 'Remove and stop syncing' or 'Remove data only'.")
    r = remove_company(cid, mode == "stop", "admin")
    return {"ok": True, "name": r["name"], "rows": r["rows"], "backup": os.path.basename(r["backup"]),
            "people_updated": r["people_updated"], "stopped": mode == "stop"}


def tally_companies():
    """Every company open in Tally right now + what the MIS already holds for it."""
    stored = {c["name"].lower(): c for c in WH.companies()}
    counts = {r[0]: r[1] for r in WH.q("SELECT company_id, COUNT(*) FROM vouchers GROUP BY company_id")}
    out, err = [], ""
    if tally_reachable():
        try:
            live = ENGINE.companies_in_tally()
        except Exception as ex:
            live, err = [], f"{type(ex).__name__}: {ex}"
    else:
        live, err = [], "Tally is not reachable on port %s" % CFG["tally_default_port"]
    seen = set()
    for c in live:
        s = stored.get(c["name"].lower())
        seen.add(c["name"].lower())
        out.append({"name": c["name"], "short": (s or {}).get("short") or c["name"].split(" - (")[0],
                    "open_in_tally": True, "id": (s or {}).get("id"),
                    "vouchers": counts.get((s or {}).get("id"), 0),
                    "last_sync": (s or {}).get("last_sync"), "full_synced": bool((s or {}).get("last_full_sync")),
                    "tally_last_voucher": c.get("last_vch_date"), "books_from": c.get("books_from")})
    for k, s in stored.items():
        if k not in seen:
            out.append({"name": s["name"], "short": s["short"], "open_in_tally": False, "id": s["id"],
                        "vouchers": counts.get(s["id"], 0), "last_sync": s.get("last_sync"),
                        "full_synced": bool(s.get("last_full_sync"))})
    excl = {x.lower() for x in WH.excluded()}
    for c in out:
        c["excluded"] = c["name"].lower() in excl
    return {"companies": out, "error": err, "sync": ENGINE.status, "excluded": WH.excluded(),
            "queue": [{"kind": k, "companies": list(c)} for k, c in list(ENGINE.queue)]}


class MisServer(ThreadingHTTPServer):
    # Windows quirk: Python's default SO_REUSEADDR lets a SECOND program bind the
    # same port, and the browser then reaches whichever one Windows picks (this is
    # how an old version kept showing up). Bind the port exclusively instead.
    allow_reuse_address = os.name != "nt"   # Linux/Mac: normal; Windows: exclusive bind below
    daemon_threads = True

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def who_is_on(port):
    """'v3' if this MIS (any copy) answers on the port, 'other' if something else, None if free."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/version", timeout=2) as r:
            return "v3" if json.loads(r.read().decode("utf-8")).get("app") == APP_ID else "other"
    except urllib.error.HTTPError:
        return "other"
    except Exception:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return "other"
        except OSError:
            return None


def stop_old_versions():
    """Stop the OLD cash-flow tools (mis.py from any other 'NEW CASH FLOW TOOL...'
    folder, and the old connector_panel.py from any folder - v3 has its own
    Companies page instead) so they cannot answer in place of v3.
    Only Python processes running those two files from a different folder are
    touched; the old folders themselves are left untouched."""
    if os.name != "nt" or not CFG.get("stop_old_versions", True):
        return []
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^pythonw?(\\.exe)?$|^py(w)?\\.exe$' -and "
          "$_.CommandLine -match '(mis|connector_panel)\\.py' } | ForEach-Object { '{0}|{1}' -f $_.ProcessId,$_.CommandLine }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=30).stdout
    except Exception as ex:
        print("[mis] could not check for old versions:", ex, flush=True)
        return []
    here = os.path.normcase(HERE)
    killed = []
    for line in out.splitlines():
        if "|" not in line:
            continue
        pid, cmd = line.split("|", 1)
        if not pid.strip().isdigit() or int(pid) == os.getpid():
            continue
        if here in os.path.normcase(cmd) and "mis.py" in cmd.lower():
            continue   # another copy of THIS MIS - handled by the single-instance check
        if "cash flow tool" not in cmd.lower() and "cashflow" not in cmd.lower():
            continue
        subprocess.run(["taskkill", "/PID", pid.strip(), "/T", "/F"], capture_output=True)
        killed.append(cmd.strip())
    # An old copy started with a relative path ("py mis.py") has no folder in its
    # command line: find it by the port it holds instead (8766 = old MIS, 8765 = old panel).
    base = int(CFG.get("server_port", 8766))
    if who_is_on(base) == "other" or who_is_on(8765) == "other":
        ps2 = ("Get-NetTCPConnection -State Listen -EA 0 | Where-Object { $_.LocalPort -in %d,8765 } | ForEach-Object { "
               "$p = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $_.OwningProcess); "
               "'{0}|{1}|{2}' -f $p.ProcessId,$p.Name,$p.CommandLine }") % base
        try:
            out2 = subprocess.run(["powershell", "-NoProfile", "-Command", ps2], capture_output=True, text=True, timeout=30).stdout
        except Exception:
            out2 = ""
        for line in out2.splitlines():
            parts = line.split("|", 2)
            if len(parts) < 3 or not parts[0].strip().isdigit() or int(parts[0]) == os.getpid():
                continue
            pid, name, cmd = parts
            if not name.lower().startswith(("python", "py")) or not re.search(r"(mis|connector_panel)\.py", cmd, re.I):
                continue   # not one of our tools - leave it alone and use the next free port
            if who_is_on(base) == "v3" and "connector_panel" not in cmd.lower():
                continue
            subprocess.run(["taskkill", "/PID", pid.strip(), "/T", "/F"], capture_output=True)
            killed.append(cmd.strip())
    for k in killed:
        print("[mis] stopped an OLD version that was still running:", k, flush=True)
    if killed:
        time.sleep(1.5)
    return killed


def main():
    base = int(CFG.get("server_port", 8766))
    page = "companies" if "--companies" in sys.argv else ""
    if "--new" in sys.argv:          # "OPEN MIS NEW.bat": open the new design (/v2) instead
        page = "v2"
    stop_old_versions()
    if who_is_on(base) == "v3":
        url = f"http://127.0.0.1:{base}/{page}"
        print("[mis] The MIS is already running - opening it in the browser:", url, flush=True)
        if "--no-browser" not in sys.argv:
            webbrowser.open(url)
        return "already"
    httpd, port = None, base
    for p in range(base, base + 12):
        try:
            httpd = MisServer(("127.0.0.1", p), Handler)
            port = p
            break
        except OSError:
            continue
    if httpd is None:
        print("[mis] no free port"); return
    if port != base:
        print(f"[mis] port {base} is used by another program - using {port} instead", flush=True)
    url = f"http://127.0.0.1:{port}/{page}"
    print("[mis] Management MIS v3 ready at", url, flush=True)
    print("[mis] database:", WH.path, WH.stats(), flush=True)
    if CFG.get("auto_sync_minutes") and "--no-sync" not in sys.argv:
        if tally_reachable():
            print("[mis] Tally found - background sync starts now, then every", CFG["auto_sync_minutes"], "min", flush=True)
        else:
            print("[mis] Tally not reachable right now - showing the last synced data; will retry automatically", flush=True)
        ENGINE.start_auto(float(CFG["auto_sync_minutes"]), float(CFG.get("deep_check_every_hours") or 0))
    if "--full-resync" in sys.argv:
        if tally_reachable():
            print("[mis] full re-sync requested - pulling every month again from Tally (read-only)", flush=True)
            ENGINE.run_async("full")
        else:
            print("[mis] full re-sync requested but Tally is not reachable on port", CFG["tally_default_port"], flush=True)
    try:
        wcfg = WA_SET.load()
        wp = CHANNEL.start(int(wcfg.get("webhook_port") or 8767))
        if wcfg.get("enabled") and wcfg.get("auto_tunnel") and TUNNEL.exe():
            threading.Thread(target=lambda: TUNNEL.start(wp, wcfg.get("tunnel_token") or ""), daemon=True).start()
            print("[mis] WhatsApp link starting (Cloudflare tunnel)", flush=True)
    except Exception as ex:
        print("[mis] WhatsApp channel not started:", ex, flush=True)
    try:
        if TG.configured():
            TG.start()
            print("[mis] Telegram bot starting (long polling - no open ports)", flush=True)
    except Exception as ex:
        print("[mis] Telegram bot not started:", TGB.scrub(ex), flush=True)
    try:
        n = OWNER.prune()                      # activity log retention (90+ days; rows waiting for the Sheet are kept)
        if n:
            print(f"[mis] activity log: {n} old row(s) removed (older than {OWNER.retention_days()} days)", flush=True)
        OWNER.start()                          # Google Sheet backup (does nothing until set up on /owner-setup)
    except Exception as ex:
        print("[mis] owner tools not started:", ex, flush=True)
    threading.Thread(target=warm_up_loop, daemon=True).start()
    if "--no-browser" not in sys.argv:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    if main() == "already":
        time.sleep(3)
