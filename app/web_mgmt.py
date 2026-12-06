# -*- coding: utf-8 -*-
"""Management dashboard routes (MoM / QTD / YTD / TTM, statements, ratios, forecast) and the closing stock store.
Moved from mis.py unchanged (WORKPLAN P1-2)."""
import datetime as dt
import threading
import analytics as A
import mgmt as MG
import ratios as RA
import tally_sync as S
import v2api as V2API
from web_core import AN, CFG, ENGINE, MGM, RAT, WH, cids_from, tally_reachable, today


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
