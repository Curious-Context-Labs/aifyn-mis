"""Customers (receivables) and suppliers (payables) screens: ageing summary, DSO / DPO trend,
expected money in / out over the next 4 weeks, a full party table, advances, concentration,
and a per-party panel.  Ageing is FIFO (the balance is made of the latest bills; oldest bills
are taken as settled first) – the same rule as the rest of the dashboard."""
import datetime as dt
from collections import defaultdict
import analytics as A
from analytics import d2i, i2d, _in

BK = ["0-30", "31-60", "61-90", "91-180", "180+"]
SIDES = {
    "rec": {"kind": "debtors", "pos": "receivables", "adv": "customer_advances", "bill": "dr", "pay": "cr",
            "cash": "inflow", "pl": "sales", "who": "customers"},
    "pay": {"kind": "creditors", "pos": "payables", "adv": "supplier_advances", "bill": "cr", "pay": "dr",
            "cash": "outflow", "pl": "purchases", "who": "suppliers"},
}


def _me(d):
    return A.month_end(d)


class Parties:
    def __init__(self, an, mgm, ux):
        self.an, self.mgm, self.ux = an, mgm, ux
        self.wh = an.wh

    def _months(self, a, n=12):
        m = A.month_start(a)
        out = []
        for i in range(n - 1, -1, -1):
            s = A.add_months(m, -i)
            out.append((s, min(_me(s), a)))
        return out

    def _flows(self, cids, ids, side, d1, d2):
        """per ledger per month: billed, settled (from the monthly ledger summary) and cash (receipts / payments)."""
        S = SIDES[side]
        bill, paid, cash = defaultdict(dict), defaultdict(dict), defaultdict(dict)
        if not ids:
            return bill, paid, cash
        y1, y2 = d1.year * 100 + d1.month, d2.year * 100 + d2.month
        for lid, ym, dr, cr in self.wh.q(f"SELECT ledger_id, ym, dr, cr FROM sum_month WHERE company_id IN {_in(cids)} AND ym BETWEEN ? AND ?", (y1, y2)):
            if lid in ids:
                bill[lid][ym] = (dr if S["bill"] == "dr" else cr) or 0
                paid[lid][ym] = (cr if S["bill"] == "dr" else dr) or 0
        for lid, ym, i, o in self.wh.q(f"SELECT ledger_id, ym, inflow, outflow FROM cash_month WHERE company_id IN {_in(cids)} AND ym BETWEEN ? AND ?", (y1, y2)):
            if lid in ids:
                cash[lid][ym] = (i if S["cash"] == "inflow" else o) or 0
        return bill, paid, cash

    def _days_to_pay(self, cids, ids, side, a):
        """FIFO: each settlement clears the oldest open bills; average days from bill to settlement,
        weighted by amount, for settlements in the last 365 days (bills from the last 2 years).
        Shown only when at least ₹1,000 and 5% of the year's billing was settled."""
        S = SIDES[side]
        lo = a - dt.timedelta(days=730)
        per = defaultdict(list)
        for lid, di, dr, cr in self.wh.q(f"SELECT ledger_id, d, dr, cr FROM sum_day WHERE company_id IN {_in(cids)} AND d BETWEEN ? AND ? ORDER BY d",
                                         (d2i(lo), d2i(a))):
            if lid in ids:
                b, p = (dr, cr) if S["bill"] == "dr" else (cr, dr)
                per[lid].append((di, b or 0, p or 0))
        out = {}
        cut = d2i(a - dt.timedelta(days=365))
        for lid, rows in per.items():
            q, wsum, asum, bsum = [], 0.0, 0.0, 0.0
            for di, b, p in rows:
                if di >= cut:
                    bsum += b
                if b > 0.5:
                    q.append([di, b])
                while p > 0.5 and q:
                    take = min(p, q[0][1])
                    if di >= cut:
                        wsum += take * (i2d(di) - i2d(q[0][0])).days; asum += take
                    q[0][1] -= take; p -= take
                    if q[0][1] <= 0.5:
                        q.pop(0)
            # too little settled to say anything (e.g. ₹500 cleared against ₹30 L billed) -> no figure
            out[lid] = round(wsum / asum) if asum >= 1000 and asum >= 0.05 * bsum else None
        return out

    def summary(self, cids, t, side):
        def calc():
            S = SIDES[side]
            a = self.ux.asof(cids, t)
            L = self.an.ledgers(cids)
            ag = self.an.aging(cids, a, S["kind"])
            pos = self.an.positions(cids, a)
            parties = ag["parties"]
            total = sum(p["bal"] for p in parties)
            # buckets must add up exactly to the total owed: any rounding / FIFO residue goes to the largest bucket
            total = round(total, 2)
            amts = {k: round(ag["buckets"][k], 2) for k in BK}
            res = round(total - sum(amts.values()), 2)
            if res and total > 0.5:
                big = max(BK, key=lambda k: amts[k]); amts[big] = round(amts[big] + res, 2)
            buckets = [{"k": k, "amount": amts[k], "pct": round(amts[k] / total * 100, 1) if total > 0.5 else 0} for k in BK]
            # P2-1 overdue_after_days: the buckets older than the setting (90 days = today's rule)
            od = self.an.setting("overdue_after_days", cids)
            overdue = sum(amts[k] for k in BK[{30: 1, 60: 2, 90: 3, 180: 4}.get(od, 3):])
            # days outstanding at the last 6 month-ends and today
            trend = []
            pts = [m[1] for m in self._months(a, 6)]
            for d in pts:
                bal = self.an.positions(cids, d)[S["pos"]]["total"]
                base = self.an.pl(cids, d - dt.timedelta(days=364), d)[S["pl"]]
                trend.append({"date": d.isoformat(), "label": f"{d:%b %y}", "balance": round(bal, 2),
                              "base": round(base, 2), "days": round(bal / base * 365) if base > 0.5 else None})
            # next 4 weeks from the cash forecast
            fc = self.mgm.forecast_full(cids, t)
            col = "collections" if side == "rec" else "payments"
            fkey = "receivables" if side == "rec" else "payables"
            weeks = [{"label": w["label"], "from": w["from"], "to": w["to"], "amount": round(w[col], 2)} for w in fc["weeks"][:4]]
            X = fc.get("whatif") or {}
            top4 = []
            for p in (X.get("parties") or {}).get("in" if side == "rec" else "out", []):
                v = sum(x for k, x in p["flow"].items() if 1 <= int(k) <= 28)
                if v >= 0.5:
                    top4.append({"id": p["id"], "name": A_nice(p["name"]), "company_id": p["company_id"], "amount": round(v, 2)})
            top4.sort(key=lambda r: -r["amount"])
            # party table
            ids = {p["id"] for p in parties}
            m12 = self._months(a, 12)
            bill, paid, cash = self._flows(cids, ids, side, m12[0][0], a)
            last = {}
            if ids:
                for lid, di in self.wh.q(f"SELECT ledger_id, MAX(d) FROM cash_day WHERE company_id IN {_in(cids)} AND {S['cash']}>0.5 AND d<=? GROUP BY ledger_id", (d2i(a),)):
                    if lid in ids:
                        last[lid] = i2d(di).isoformat()
            dtp = self._days_to_pay(cids, ids, side, a)
            yms = [s.year * 100 + s.month for s, _ in m12]
            rows = []
            for p in parties:
                lid = p["id"]
                # month-end balance, walked back from today's balance
                bal, series = p["bal"], []
                for ym in reversed(yms):
                    series.append(round(bal, 2))
                    bal -= bill[lid].get(ym, 0) - paid[lid].get(ym, 0)
                series.reverse()
                ob = next((k for k in reversed(BK) if p["buckets"][k] > 0.5), None)
                rows.append({"id": lid, "name": A_nice(p["name"]), "company_id": p["company_id"], "group": (L.get(lid) or {}).get("parent"),
                             "bal": round(p["bal"], 2), "overdue": round(p["over_90"], 2), "oldest_bucket": ob,
                             "oldest_days": p["oldest_days"], "last_cash": last.get(lid), "days_to_pay": dtp.get(lid),
                             "trend": series, "buckets": p["buckets"]})
            rows.sort(key=lambda r: -r["bal"])
            top5 = rows[:5]
            adv = pos[S["adv"]]
            advances = [{"id": x["id"], "name": A_nice(x["name"]), "company_id": x["company_id"], "bal": round(x["bal"], 2),
                         "last_cash": None} for x in sorted(adv["items"], key=lambda x: -x["bal"])]
            out = {"side": side, "who": S["who"], "asof": a.isoformat(), "today": t.isoformat(),
                    "total": round(total, 2), "count": len(rows), "overdue": round(overdue, 2),
                    "overdue_pct": round(overdue / total * 100, 1) if total > 0.5 else 0, "buckets": buckets,
                    "days": trend, "days_label": "Days of sales outstanding" if side == "rec" else "Days of purchases outstanding",
                    "next4": {"weeks": weeks, "total": round(sum(w["amount"] for w in weeks), 2), "top": top4[:5],
                              "from": t.isoformat(), "last_entry": fc.get("last_entry"), "stale_days": fc.get("stale_days") or 0,
                              "not_counted": round((fc.get(fkey) or {}).get("not_forecast", 0), 2),
                              "too_old": round((fc.get(fkey) or {}).get("not_forecast", 0), 2),  # over 180 days as of today, or carried forward with no bill date
                              "later_3m": round(max(0.0, sum(m[col] for m in fc.get("months", [])) - sum(w["amount"] for w in weeks)), 2)},
                    "top5": {"share": round(sum(r["bal"] for r in top5) / total * 100, 1) if total > 0.5 else 0,
                             "rows": [{"id": r["id"], "name": r["name"], "company_id": r["company_id"], "bal": r["bal"],
                                       "pct": round(r["bal"] / total * 100, 1) if total > 0.5 else 0} for r in top5]},
                    "advances": {"total": round(adv["total"], 2), "count": len(advances), "rows": advances[:12]},
                    "rows": rows, "net": round(total - adv["total"], 2),
                    "method": "Ageing: oldest bills first (FIFO) – a party's balance is taken to be its latest bills; older bills are treated as settled first."}
            if od != 90:                     # P2-1: only when the owner changed it, so today's output is unchanged
                out["overdue_days"] = od
            return out
        return self.an.cached(("ux_parties", tuple(cids), t, side), calc)

    def summary_view(self, cids, t, side, top=200):
        """What the screen needs on first view: everything except the full party list (only the largest
        `top` rows) - stays small even with tens of thousands of parties. The full list is paged by list()."""
        S = self.summary(cids, t, side)
        out = {k: v for k, v in S.items() if k != "rows"}
        out["rows"] = [{k: v for k, v in r.items() if k != "buckets"} for r in S["rows"][:top]]
        out["rows_total"] = len(S["rows"])
        return out

    SORTABLE = ("name", "bal", "overdue", "oldest_days", "last_cash", "days_to_pay", "trend")

    def list(self, cids, t, side, q="", sort="bal", direction=-1, offset=0, limit=50, tab="owe"):
        """Searchable, sortable, paged party list (server side, so 20,000 parties stay fast)."""
        S = self.summary(cids, t, side)
        q = (q or "").strip().lower()
        if tab == "adv":
            pos = self.an.positions(cids, self.ux.asof(cids, t))[SIDES[side]["adv"]]
            R = [{"id": x["id"], "name": A_nice(x["name"]), "company_id": x["company_id"], "bal": round(x["bal"], 2)} for x in pos["items"]]
            R = [r for r in R if not q or q in r["name"].lower()]
            R.sort(key=lambda r: -r["bal"])
        else:
            R = [r for r in S["rows"] if not q or q in r["name"].lower()]
            sort = sort if sort in self.SORTABLE else "bal"
            key = (lambda r: r["trend"][-1] - r["trend"][0]) if sort == "trend" else (lambda r: r.get(sort))
            have = [r for r in R if key(r) is not None]
            miss = [r for r in R if key(r) is None]
            have.sort(key=(lambda r: key(r).lower()) if sort == "name" else key, reverse=direction < 0)
            R = have + miss
        page = R[offset: offset + limit]
        return {"side": side, "tab": tab, "q": q, "sort": sort, "dir": direction, "offset": offset, "limit": limit,
                "matched": len(R), "sum_bal": round(sum(r["bal"] for r in R), 2),
                "sum_overdue": round(sum(r.get("overdue", 0) for r in R), 2),
                "rows": [{k: v for k, v in r.items() if k != "buckets"} for r in page]}

    def party(self, cids, t, side, lid):
        def calc():
            S = SIDES[side]
            a = self.ux.asof(cids, t)
            L = self.an.ledgers(cids)
            l = L.get(lid)
            if not l:
                return {"error": "not found"}
            cid = [l["company_id"]]
            summ = self.summary(cids, t, side)
            row = next((r for r in summ["rows"] if r["id"] == lid), None)
            adv = next((r for r in summ["advances"]["rows"] if r["id"] == lid), None)
            bal = row["bal"] if row else -(adv["bal"]) if adv else 0.0
            # open bills (FIFO: the latest bills make up the balance)
            bills, rem = [], max(bal, 0)
            for di, amt in self.wh.q(f"SELECT d, {S['bill']} FROM sum_day WHERE company_id=? AND ledger_id=? AND d<=? AND {S['bill']}>0.5 ORDER BY d DESC",
                                     (l["company_id"], lid, d2i(a))):
                if rem <= 0.5:
                    break
                take = min(rem, amt)
                bills.append({"date": i2d(di).isoformat(), "billed": round(amt, 2), "open": round(take, 2), "days": (a - i2d(di)).days})
                rem -= take
            if rem > 0.5:
                bills.append({"date": None, "billed": None, "open": round(rem, 2), "days": None, "opening": True})
            m12 = self._months(a, 12)
            bill, paid, cash = self._flows(cid, {lid}, side, m12[0][0], a)
            months = [{"label": f"{s:%b %y}", "from": s.isoformat(), "to": e.isoformat(),
                       "billed": round(bill[lid].get(s.year * 100 + s.month, 0), 2),
                       "settled": round(paid[lid].get(s.year * 100 + s.month, 0), 2),
                       "cash": round(cash[lid].get(s.year * 100 + s.month, 0), 2)} for s, e in m12]
            ent = self.wh.q("""SELECT e.date, v.vtype, v.vno, e.amt FROM entries e JOIN vouchers v ON v.company_id=e.company_id AND v.master_id=e.master_id
                               WHERE e.company_id=? AND e.ledger_id=? AND e.date<=? ORDER BY e.date DESC, e.master_id DESC LIMIT 12""",
                            (l["company_id"], lid, d2i(a)))
            entries = [{"date": i2d(r[0]).isoformat(), "type": r[1], "no": r[2],
                        "amount": round(abs(r[3]), 2), "dir": ("billed" if (r[3] > 0) == (S["bill"] == "dr") else ("received" if side == "rec" else "paid"))} for r in ent]
            return {"id": lid, "side": side, "name": A_nice(l["name"]), "company_id": l["company_id"], "group": l["parent"], "asof": a.isoformat(),
                    "bal": round(bal, 2), "advance": adv is not None and row is None,
                    "buckets": (row or {}).get("buckets") or {k: 0 for k in BK}, "overdue": (row or {}).get("overdue", 0),
                    "oldest_days": (row or {}).get("oldest_days"), "last_cash": (row or {}).get("last_cash"),
                    "days_to_pay": (row or {}).get("days_to_pay"), "bills": bills[:40], "bills_more": max(0, len(bills) - 40),
                    "months": months, "entries": entries}
        return self.an.cached(("ux_party", tuple(cids), t, side, lid), calc)


def A_nice(n):
    import ux
    return ux.nice(n)
