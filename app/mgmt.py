# -*- coding: utf-8 -*-
"""
mgmt.py - management dashboard figures (headline P&L, margins, EBITDA, trend,
cost mix, one-page income statement / balance sheet, cash forecast)
==========================================================================
Everything is computed from the summary tables the warehouse already keeps
(cat_month, sum_month, sum_day, cash_month, bal_month) through analytics.py,
so a request never scans raw vouchers and stays fast for large companies.

Definitions (shown on screen as well):
* Revenue          = Sales Accounts, net of returns, excl. GST.
* Gross profit     = Revenue + Direct incomes - Purchases - Direct expenses
                     +/- (closing stock - opening stock) ONLY when Tally holds
                     the stock value at both ends of the period. Otherwise
                     "GP before stock adjustment" (flag gp_adjusted=False).
* Net profit       = Gross profit + Indirect incomes - Indirect expenses
                     (book profit; same stock rule).
* EBITDA           = Net profit + interest + depreciation/amortisation + income
                     tax, where those are Indirect-expense ledgers picked by
                     name (or by their Tally group's name). The ledgers used are
                     returned so the screen can show them.
* Cash & bank      = cash in hand + bank accounts in credit at period end. CC / OD drawn is
                     reported separately ("od") and never netted in; "net_of_od" is a secondary figure.
"""
import datetime as dt, re
from collections import defaultdict, deque

import analytics as A
from analytics import d2i, i2d, ym_of, month_start, month_end, add_months, fy_start, _in

# ---------------------------------------------------------------- ledger name rules (EBITDA add-backs)
INTEREST_RE = re.compile(r"\binterest\b|\bint\.?\s+(on|paid)\b", re.I)
DEP_RE = re.compile(r"\bdepr|\bdeprt|\bdep\.?\s+on\b|\bamorti[sz]", re.I)
TAX_RE = re.compile(r"\bincome[\s-]*tax\b|\bdef+e?r+e?d\s*tax|\bprovision\s+for\s+(income\s+)?tax\b|\bcurrent\s+tax\b", re.I)
# recurring outflows in the cash forecast
SAL_RE = re.compile(r"salar|\bwages?\b|\bbonus\b|stipend|remunerat|payroll", re.I)
RENT_RE = re.compile(r"\brent\b|\brent\s*(exp|a/c)|\blease\s+rent", re.I)

PL_CATS = ("sales", "dinc", "purchase", "dexp", "iinc", "iexp")


def addback_kind(l):
    """'interest' / 'depreciation' / 'tax' / None for an indirect-expense ledger."""
    if l.get("category") != "iexp":
        return None
    nm, gp = l.get("name") or "", l.get("parent") or ""
    if INTEREST_RE.search(nm) or (INTEREST_RE.search(gp) and not DEP_RE.search(nm)):
        return "interest"
    if DEP_RE.search(nm) or DEP_RE.search(gp):
        return "depreciation"
    if TAX_RE.search(nm) or TAX_RE.search(gp):
        return "tax"
    return None


def shift(d, n, is_end=True):
    """Move a date n months; month-ends stay month-ends, other days are clamped."""
    t = add_months(month_start(d), n)
    if is_end and d == month_end(d):
        return month_end(t)
    return t.replace(day=min(d.day, month_end(t).day))


def mode_periods(mode, month, today):
    """mode in mom/qtd/ytd/ttm; month = any date in the chosen month.
    Returns cur, prev (previous comparable period) and ly (same period last year)."""
    m0 = month_start(month)
    e = min(month_end(m0), today) if m0 <= today else month_end(m0)
    if mode == "qtd":
        s = dt.date(m0.year, (m0.month - 1) // 3 * 3 + 1, 1)
        k = 3
    elif mode == "ytd":
        s, k = fy_start(m0), 12
    elif mode == "ttm":
        s, k = add_months(m0, -11), 12
    else:
        mode, s, k = "mom", m0, 1
    cur = (s, e)
    prev = (shift(s, -k, False), shift(e, -k))
    ly = (shift(s, -12, False), shift(e, -12))
    return {"mode": mode, "cur": cur, "prev": prev, "ly": ly, "same_prev_ly": prev == ly}


def mode_label(mode, d1, d2):
    fy = lambda d: f"FY {fy_start(d).year % 100:02d}-{(fy_start(d).year + 1) % 100:02d}"
    partial = d2 != month_end(d2)
    till = f" (till {d2.day} {d2:%b})" if partial else ""
    if mode == "mom":
        return f"{d1:%b %Y}{till}"
    if mode == "qtd":
        q = {4: 1, 7: 2, 10: 3, 1: 4}[d1.month]
        return f"Q{q} {fy(d1)} to {d2:%b}{till}" if d2.month != (d1.month + 2 - 1) % 12 + 1 or partial else f"Q{q} {fy(d1)}"
    if mode == "ytd":
        return f"{fy(d1)} YTD to {d2:%b %Y}{till}" if not (d2.month == 3 and not partial) else f"{fy(d1)} (full year)"
    return f"12 months to {d2:%b %Y}{till}"


def short_label(mode, d1, d2):
    """Compact column label: 'Aug 26', 'Q2 26-27', 'YTD Aug 26', 'FY 25-26', 'TTM Aug 26'."""
    f = fy_start(d1)
    fyl = f"{f.year % 100:02d}-{(f.year + 1) % 100:02d}"
    partial = d2 != month_end(d2)
    if mode == "mom":
        return f"{d2:%b %y}" + (f" (to {d2.day})" if partial else "")
    if mode == "qtd":
        q = {4: 1, 7: 2, 10: 3, 1: 4}[d1.month]
        full = not partial and d2.month == (d1.month + 1) % 12 + 1
        return f"Q{q} {fyl}" if full else f"Q{q} {fyl} to {d2:%b}"
    if mode == "ytd":
        return f"FY {fyl}" if (d2.month == 3 and not partial) else f"YTD {d2:%b %y}"
    return f"TTM {d2:%b %y}"


def known_span(pts):
    """'FY 24-25' when Tally gives opening and closing stock for one year."""
    ds = sorted(pts)
    if len(ds) > 2:
        return f"at {len(ds)} dates, {ds[0]:%b %Y} to {ds[-1]:%b %Y}"
    if len(ds) == 2 and ds[0].month == 3 and ds[0].day == 31 and ds[1] == dt.date(ds[0].year + 1, 3, 31):
        return f"FY {ds[0].year % 100:02d}-{(ds[0].year + 1) % 100:02d} only"
    return "only on " + " and ".join(f"{d.day} {d:%b %Y}" for d in ds)


def pct(a, b):
    return round(a / b * 100, 1) if b else None


class Mgmt:
    def __init__(self, an):
        self.an = an
        self.wh = an.wh

    # ------------------------------------------------------------ companies & stock
    def companies(self):
        return {c["id"]: c for c in self.wh.companies()}

    def stock_detail(self, cid):
        """Every stock value known for one company: {date: {value, source, ...}}.
        Priority per date: manual entry > value fetched from Tally (closing_stock
        table) > the Stock-in-hand ledger values Tally gave with the ledgers
        (opening at books-beginning, closing at the end of that first year)."""
        def calc():
            co = self.companies().get(cid) or {}
            out = {}
            rows = self.wh.q("SELECT opening, tally_closing, tally_closing_date FROM ledgers WHERE company_id=? AND category='stock'", (cid,))
            if rows:
                bf = co.get("books_from")
                if bf:
                    out[i2d(bf) - dt.timedelta(days=1)] = {"ledger": round(sum(r[0] or 0 for r in rows), 2), "ledger_what": "opening balance in Tally"}
                cds = {r[2] for r in rows if r[2]}
                if len(cds) == 1 and all(r[1] is not None for r in rows):
                    out.setdefault(i2d(cds.pop()), {}).update(ledger=round(sum(r[1] or 0 for r in rows), 2), ledger_what="closing balance in Tally")
            for r in self.wh.stock_rows([cid]):
                e = out.setdefault(i2d(r["as_of"]), {})
                e[r["source"]] = r["value"]
                e[r["source"] + "_note"] = r["note"] or ""
                e[r["source"] + "_at"] = r["updated_at"] or ""
            for d, e in out.items():
                for src in ("manual", "tally", "ledger"):
                    if e.get(src) is not None:
                        e["value"], e["source"] = e[src], src
                        break
            return out
        return self.an.cached(("m_stockdet", cid), calc)

    def has_stock_ledger(self, cid):
        return bool(self.wh.q1("SELECT 1 FROM ledgers WHERE company_id=? AND category='stock' LIMIT 1", (cid,)))

    def stock_points(self, cid):
        """{date: value} using the priority above. Empty = nothing known at all."""
        return {d: e["value"] for d, e in self.stock_detail(cid).items() if e.get("value") is not None}

    def stock_source(self, cid, d):
        e = self.stock_detail(cid).get(d)
        return e.get("source") if e else None

    def stock_change(self, cids, d1, d2):
        """Opening/closing stock for [d1, d2] if Tally has both values for every company."""
        per, op, cl, ok = [], 0.0, 0.0, True
        cos = self.companies()
        for c in cids:
            pts = self.stock_points(c)
            a, b = pts.get(d1 - dt.timedelta(days=1)), pts.get(d2)
            st = "adjusted" if (a is not None and b is not None) else ("no_stock_ledger" if not pts and not self.has_stock_ledger(c) else "not_available")
            if st == "adjusted":
                op += a; cl += b
            else:
                ok = False
            per.append({"company_id": c, "company": A_short(cos.get(c, {})), "status": st,
                        "opening": a, "closing": b, "opening_source": self.stock_source(c, d1 - dt.timedelta(days=1)),
                        "closing_source": self.stock_source(c, d2), "known_dates": sorted(d.isoformat() for d in pts),
                        "known": known_span(pts) if pts else ""})
        return {"adjusted": ok, "opening": round(op, 2) if ok else None, "closing": round(cl, 2) if ok else None,
                "change": round(cl - op, 2) if ok else None, "companies": per}

    def pl_best(self, cids, d1, d2):
        """One rule for every screen, the Ask bar and Telegram: the P&L for [d1, d2] with the
        change in closing stock whenever the stock store (entered > fetched from Tally > ledger)
        knows the stock at both ends. Stock is kept at month-ends, so a period that ends mid-month
        (e.g. 'this FY' = till today) cannot be stock-adjusted as a whole; then 'upto' is the same
        P&L to the latest month-end inside the period where stock is known for every company
        (e.g. Apr-Oct when stock is entered up to 31 Oct). Nothing is estimated or carried forward."""
        pl = self.pl(cids, d1, d2)
        out = {"pl": pl, "adjusted": bool(pl["gp_adjusted"]), "upto": None, "upto_to": None}
        if out["adjusted"] or not cids:
            return out
        if any((d1 - dt.timedelta(days=1)) not in self.stock_points(c) for c in cids):
            return out                                   # opening stock unknown: no month-end can be adjusted
        e = d2 if d2 == month_end(d2) else month_end(add_months(month_start(d2), -1))
        for _ in range(24):
            if e < month_end(d1):
                break
            if all(e in self.stock_points(c) for c in cids):
                out["upto"], out["upto_to"] = self.pl(cids, d1, e), e
                break
            e = month_end(add_months(month_start(e), -1))
        return out

    # ------------------------------------------------------------ P&L
    def pl(self, cids, d1, d2):
        def calc():
            base = self.an.pl(cids, d1, d2)
            L = self.an.ledgers(cids)
            s = self.an._sum_by(cids, d1, d2)
            adds = {"interest": [], "depreciation": [], "tax": []}
            for lid, (dr, cr, n) in s.items():
                l = L.get(lid)
                if not l:
                    continue
                k = addback_kind(l)
                if k and abs(dr - cr) >= 0.5:
                    adds[k].append({"id": lid, "name": l["name"], "group": l["parent"], "amount": round(dr - cr, 2),
                                    "company_id": l["company_id"]})
            for v in adds.values():
                v.sort(key=lambda x: -abs(x["amount"]))
            stock = self.stock_change(cids, d1, d2)
            rev = base["sales"]
            gp0 = base["gross_profit_before_stock"]
            gp = gp0 + (stock["change"] if stock["adjusted"] else 0)
            np_ = gp + base["other_income"] - base["indirect_expenses"]
            it = sum(x["amount"] for x in adds["interest"]); dp = sum(x["amount"] for x in adds["depreciation"])
            tx = sum(x["amount"] for x in adds["tax"])
            ebitda = np_ + it + dp + tx
            r = dict(base)
            r.update({"from": d1.isoformat(), "to": d2.isoformat(), "revenue": rev, "gross_profit": round(gp, 2),
                      "gp_adjusted": stock["adjusted"], "stock": stock, "net_profit": round(np_, 2),
                      "interest": round(it, 2), "depreciation": round(dp, 2), "tax": round(tx, 2), "ebitda": round(ebitda, 2) + 0.0,
                      "addbacks": adds, "gp_pct": pct(gp, rev), "ebitda_pct": pct(ebitda, rev), "net_pct": pct(np_, rev)})
            return r
        return self.an.cached(("m_pl", tuple(cids), d1, d2), calc)

    def cash_net(self, cids, d):
        p = self.an.positions(cids, d)
        return {"cash_bank": p["cash_bank"]["total"], "od": p["od"]["total"], "net": p["cash_bank"]["total"],
                "net_of_od": p["net_liquidity"], "cash_in_hand": p["cash_bank"]["cash_in_hand"], "bank": p["cash_bank"]["bank"],
                "items": [dict(i) for i in p["cash_bank"]["items"][:20]], "od_items": [dict(i) for i in p["od"]["items"][:10]]}

    # ------------------------------------------------------------ headline
    def headline(self, cids, mode, month, today):
        P = mode_periods(mode, month, today)
        out = {"mode": P["mode"], "same_prev_ly": P["same_prev_ly"], "periods": {}}
        for k in ("cur", "prev", "ly"):
            d1, d2 = P[k]
            pl = self.pl(cids, d1, d2)
            cash = self.cash_net(cids, min(d2, today))
            out["periods"][k] = {"from": d1.isoformat(), "to": d2.isoformat(), "label": mode_label(P["mode"], d1, d2),
                                 "short": short_label(P["mode"], d1, d2),
                                 "pl": pl, "cash": cash, "has_data": self.has_data(cids, d1, d2)}
        return out

    def has_data(self, cids, d1, d2):
        r = self.wh.q1(f"SELECT COUNT(*) FROM cat_month WHERE company_id IN {_in(cids)} AND ym BETWEEN ? AND ?", (ym_of(d1), ym_of(d2)))
        return bool(r and r[0])

    # ------------------------------------------------------------ monthly trend
    def monthly(self, cids, d1, d2):
        """Revenue, GP, net profit and EBITDA per month; stock-adjusted (stock_adj=True) only for months whose
        opening and closing stock are both known for every selected company, otherwise before stock."""
        def calc():
            months = []
            x = month_start(d1)
            while x <= d2:
                months.append(ym_of(x)); x = add_months(x, 1)
            M = {ym: defaultdict(float) for ym in months}
            for ym, c, dr, cr in self.wh.q(
                    f"SELECT ym, category, SUM(dr), SUM(cr) FROM cat_month WHERE company_id IN {_in(cids)} AND ym BETWEEN ? AND ? "
                    f"AND category IN ('sales','dinc','purchase','dexp','iinc','iexp') GROUP BY ym, category", (ym_of(d1), ym_of(d2))):
                if ym in M:
                    M[ym][c] += (dr or 0) - (cr or 0)
            L = self.an.ledgers(cids)
            ab = [lid for lid, l in L.items() if addback_kind(l)]
            if ab:
                for ym, dr, cr in self.wh.q(
                        f"SELECT ym, SUM(dr), SUM(cr) FROM sum_month WHERE company_id IN {_in(cids)} AND ym BETWEEN ? AND ? "
                        f"AND ledger_id IN ({','.join(map(str, ab))}) GROUP BY ym", (ym_of(d1), ym_of(d2))):
                    if ym in M:
                        M[ym]["_ab"] += (dr or 0) - (cr or 0)
            out = []
            pts = {c: self.stock_points(c) for c in cids}
            for ym in months:
                m = M[ym]
                rev = -m["sales"]
                gp = rev - m["dinc"] - m["purchase"] - m["dexp"]
                ms = dt.date(ym // 100, ym % 100, 1)
                a, b = ms - dt.timedelta(days=1), month_end(ms)
                adj = None
                if all(a in pts[c] and b in pts[c] for c in cids):
                    adj = sum(pts[c][b] - pts[c][a] for c in cids)
                    gp += adj
                np_ = gp - m["iinc"] - m["iexp"]
                out.append({"ym": ym, "label": ms.strftime("%b %y"), "revenue": round(rev, 2),
                            "gross_profit": round(gp, 2), "net_profit": round(np_, 2), "ebitda": round(np_ + m["_ab"], 2) + 0.0,
                            "gp_pct": pct(gp, rev), "stock_adj": adj is not None, "stock_change": round(adj, 2) if adj is not None else None})
            return out
        return self.an.cached(("m_monthly", tuple(cids), d1, d2), calc)

    # ------------------------------------------------------------ cost mix
    def cost_bucket(self, l):
        primary = (l.get("primary_group") or "").strip().lower()
        parent = (l.get("parent") or "").strip()
        nm = l.get("name") or ""
        if parent and parent.strip().lower() != primary and parent.lower() not in ("indirect expenses", "direct expenses"):
            if SAL_RE.search(parent):
                return "Salaries & wages"
            if RENT_RE.search(parent):
                return "Rent"
            if INTEREST_RE.search(parent) or re.search(r"finance\s+cost", parent, re.I):
                return "Finance costs" if not INTEREST_RE.search(nm) else "Interest"
            return parent
        k = addback_kind(l)
        if k == "interest":
            return "Interest"
        if k == "depreciation":
            return "Depreciation"
        if k == "tax":
            return "Income tax"
        if SAL_RE.search(nm):
            return "Salaries & wages"
        if RENT_RE.search(nm):
            return "Rent"
        return nm

    def cost_mix(self, cids, d1, d2, top=5):
        def calc():
            L = self.an.ledgers(cids)
            s = self.an._sum_by(cids, d1, d2)
            direct = {"Purchases": 0.0, "Direct expenses": 0.0}
            dl = {"Purchases": [], "Direct expenses": []}
            ind = defaultdict(float); il = defaultdict(list)
            for lid, (dr, cr, n) in s.items():
                l = L.get(lid)
                if not l or l["category"] not in ("purchase", "dexp", "iexp"):
                    continue
                v = dr - cr
                if abs(v) < 0.5:
                    continue
                row = {"id": lid, "name": l["name"], "group": l["parent"], "amount": round(v, 2)}
                if l["category"] in ("purchase", "dexp"):
                    k = "Purchases" if l["category"] == "purchase" else "Direct expenses"
                    direct[k] += v; dl[k].append(row)
                else:
                    b = self.cost_bucket(l)
                    ind[b] += v; il[b].append(row)
            segs = [{"label": k, "kind": "direct", "amount": round(v, 2), "ledgers": sorted(dl[k], key=lambda x: -x["amount"])[:40]}
                    for k, v in direct.items() if abs(v) >= 0.5]
            ranked = sorted(ind.items(), key=lambda kv: -kv[1])
            for b, v in ranked[:top]:
                segs.append({"label": b, "kind": "indirect", "amount": round(v, 2), "ledgers": sorted(il[b], key=lambda x: -x["amount"])[:40]})
            rest = ranked[top:]
            if rest:
                rl = sorted((x for b, _ in rest for x in il[b]), key=lambda x: -x["amount"])
                segs.append({"label": f"Other overheads ({len(rest)} heads)", "kind": "indirect", "amount": round(sum(v for _, v in rest), 2),
                             "ledgers": rl[:40], "more": max(0, len(rl) - 40)})
            tot = sum(x["amount"] for x in segs if x["amount"] > 0)
            for x in segs:
                x["share"] = pct(x["amount"], tot) if tot else None
            return {"total": round(tot, 2), "segments": segs}
        return self.an.cached(("m_mix", tuple(cids), d1, d2, top), calc)

    # ------------------------------------------------------------ income statement
    def _pl_ledgers(self, cids, d1, d2):
        L = self.an.ledgers(cids)
        out = {}
        for lid, (dr, cr, n) in self.an._sum_by(cids, d1, d2).items():
            l = L.get(lid)
            if l and l["category"] in PL_CATS:
                sign = -1 if l["category"] in ("sales", "dinc", "iinc") else 1
                out[lid] = sign * (dr - cr)
        return out

    def income_statement(self, cids, cur, cmp_, cap=60):
        L = self.an.ledgers(cids)
        a = self._pl_ledgers(cids, *cur)
        b = self._pl_ledgers(cids, *cmp_)
        pa, pb = self.pl(cids, *cur), self.pl(cids, *cmp_)

        def section(cat, label):
            groups = defaultdict(list)
            for lid in set(a) | set(b):
                l = L[lid]
                if l["category"] != cat:
                    continue
                va, vb = round(a.get(lid, 0.0), 2), round(b.get(lid, 0.0), 2)
                if abs(va) < 0.5 and abs(vb) < 0.5:
                    continue
                groups[l["parent"] or label].append({"id": lid, "name": l["name"], "cur": va, "cmp": vb})
            gl = []
            for g, items in groups.items():
                items.sort(key=lambda x: -max(abs(x["cur"]), abs(x["cmp"])))
                more = items[cap:]
                gl.append({"group": g, "cur": round(sum(x["cur"] for x in items), 2), "cmp": round(sum(x["cmp"] for x in items), 2),
                           "count": len(items), "items": items[:cap],
                           "more": {"count": len(more), "cur": round(sum(x["cur"] for x in more), 2),
                                    "cmp": round(sum(x["cmp"] for x in more), 2)} if more else None})
            gl.sort(key=lambda x: -abs(x["cur"]) - abs(x["cmp"]) * 1e-9)
            return {"key": cat, "label": label, "cur": round(sum(x["cur"] for x in gl), 2), "cmp": round(sum(x["cmp"] for x in gl), 2),
                    "groups": gl}

        lines = [
            dict(section("sales", "Revenue from operations (Sales)"), sign=1),
            dict(section("dinc", "Direct incomes"), sign=1),
            dict(section("purchase", "Purchases"), sign=-1),
            dict(section("dexp", "Direct expenses"), sign=-1),
        ]
        sa, sb = pa["stock"], pb["stock"]
        stock = {"key": "stock", "label": "Change in stock (closing − opening)", "sign": 1,
                 "cur": sa["change"], "cmp": sb["change"], "cur_ok": sa["adjusted"], "cmp_ok": sb["adjusted"],
                 "detail": {"cur": sa, "cmp": sb}}
        if not sa["adjusted"]:          # stock is known at an earlier month-end inside the period: say so, offer that view
            ue = self.pl_best(cids, *cur)["upto_to"]
            stock["cur_upto"] = ue.isoformat() if ue else None
        lines.append(stock)
        lines.append({"key": "gp", "label": "Gross profit" if (sa["adjusted"] and sb["adjusted"]) else "Gross profit (before stock adjustment where stock is not in Tally)",
                      "total": True, "cur": pa["gross_profit"], "cmp": pb["gross_profit"], "cur_pct": pa["gp_pct"], "cmp_pct": pb["gp_pct"],
                      "cur_ok": sa["adjusted"], "cmp_ok": sb["adjusted"]})
        lines.append(dict(section("iinc", "Indirect incomes (other income)"), sign=1))
        lines.append(dict(section("iexp", "Indirect expenses"), sign=-1))
        lines.append({"key": "np", "label": "Net profit (book profit)", "total": True, "cur": pa["net_profit"], "cmp": pb["net_profit"],
                      "cur_pct": pa["net_pct"], "cmp_pct": pb["net_pct"], "cur_ok": sa["adjusted"], "cmp_ok": sb["adjusted"]})
        memo = []
        for k, lab in (("interest", "Add: interest"), ("depreciation", "Add: depreciation & amortisation"), ("tax", "Add: income tax (if booked)")):
            ids = {x["id"] for x in pa["addbacks"][k]} | {x["id"] for x in pb["addbacks"][k]}
            items = [{"id": i, "name": L[i]["name"], "cur": round(a.get(i, 0.0), 2), "cmp": round(b.get(i, 0.0), 2)} for i in ids]
            items.sort(key=lambda x: -abs(x["cur"]))
            nled = sum(1 for l in L.values() if addback_kind(l) == k)
            memo.append({"key": k, "label": lab, "cur": pa[k], "cmp": pb[k], "ledgers_named": nled, "groups": [{"group": lab, "cur": pa[k], "cmp": pb[k], "count": len(items), "items": items}] if items else []})
        memo.append({"key": "ebitda", "label": "EBITDA", "total": True, "cur": pa["ebitda"], "cmp": pb["ebitda"],
                     "cur_pct": pa["ebitda_pct"], "cmp_pct": pb["ebitda_pct"], "cur_ok": sa["adjusted"], "cmp_ok": sb["adjusted"]})
        return {"cur": {"from": cur[0].isoformat(), "to": cur[1].isoformat()}, "cmp": {"from": cmp_[0].isoformat(), "to": cmp_[1].isoformat()},
                "lines": lines, "memo": memo, "revenue": [pa["revenue"], pb["revenue"]]}

    # ------------------------------------------------------------ balance sheet
    BS_LAYOUT = [
        ("liab", "Capital Account", [("capital", "Capital & reserves")]),
        ("liab", "Loans (Liability)", [("loans", "Loans taken"), ("od", "Bank OD / CC")]),
        ("liab", "Current Liabilities", [("creditors", "Sundry creditors"), ("tax", "Duties & taxes"), ("cur_liab", "Other current liabilities & provisions")]),
        ("liab", "Suspense / branch", [("suspense", "Suspense"), ("branch", "Branch / divisions")]),
        ("liab", "Profit & Loss A/c", [("_pl", "Opening balance + profit to date")]),
        ("asset", "Fixed Assets", [("fixed", "Fixed assets")]),
        ("asset", "Investments", [("invest", "Investments")]),
        ("asset", "Current Assets", [("stock", "Stock-in-hand"), ("debtors", "Sundry debtors"), ("bank", "Bank accounts"), ("cash", "Cash in hand"),
                                     ("adv", "Loans & advances"), ("deposits", "Deposits"), ("cur_assets", "Other current assets")]),
        ("asset", "Misc. Expenses (Asset)", [("misc_asset", "Misc. expenses (asset)")]),
    ]

    def _bs_one(self, cids, d):
        L = self.an.ledgers(cids)
        bal = self.an.balances(cids, d)
        by = defaultdict(dict)
        plsum = 0.0
        for lid, b in bal.items():
            l = L.get(lid)
            if not l:
                continue
            c = l["category"]
            if c in PL_CATS or c == "pl":
                plsum += b
                continue
            if c == "unknown":
                c = "cur_assets" if b > 0 else "cur_liab"
            by[c][lid] = b
        # stock: replace the book value (the Stock-in-hand ledger's opening) by the
        # closing stock known for d (manual > fetched from Tally > Tally ledger value).
        # The accumulated P&L moves by (stock at d - stock at books-opening). When the
        # books-opening stock is known only from the stock store (no ledger, or a
        # manual opening), the part of it missing from the ledger openings is the
        # part of Tally's "difference in opening balances" it explains.
        stock_note = None
        sadj = 0.0
        syn = {}
        cos = self.companies()
        for c in cids:
            pts = self.stock_points(c)
            ids = [i for i, l in L.items() if l["company_id"] == c and l["category"] == "stock"]
            if not pts:
                continue
            if d in pts:
                book = sum(by["stock"].pop(i, L[i]["opening"] or 0) for i in ids)
                bf = (cos.get(c) or {}).get("books_from")
                b0 = i2d(bf) - dt.timedelta(days=1) if bf else None
                ledger_open = sum(L[i]["opening"] or 0 for i in ids)
                x = (pts[b0] - ledger_open) if b0 in pts else 0.0
                sadj += pts[d] - book - x
                by["stock"][-c] = pts[d]
                syn[-c] = {"company_id": c, "source": self.stock_source(c, d)}
            elif ids or pts:
                stock_note = "Stock is shown at the books-opening value where the closing stock for this date is not known (enter it under Stock values)."
        return by, plsum, sadj, stock_note, syn

    def balance_sheet(self, cids, d, dc, cap=40):
        L = self.an.ledgers(cids)
        A1, pl1, s1, n1, y1 = self._bs_one(cids, d)
        A2, pl2, s2, n2, y2 = self._bs_one(cids, dc)
        L = dict(L)
        SRC = {"manual": "entered", "tally": "fetched from Tally", "ledger": "Tally ledger value"}
        for k, v in list(y1.items()) + list(y2.items()):
            srcs = sorted({SRC.get(y[k]["source"], "") for y in (y1, y2) if k in y})
            L[k] = {"name": "Closing stock (" + " / ".join(x for x in srcs if x) + ")", "parent": "Stock-in-hand",
                    "company_id": v["company_id"], "category": "stock", "opening": 0}
        sides = {"liab": [], "asset": []}
        tot = {"liab": [0.0, 0.0], "asset": [0.0, 0.0]}
        for side, head, cats in self.BS_LAYOUT:
            sgn = -1 if side == "liab" else 1
            subs = []
            for cat, lab in cats:
                if cat == "_pl":
                    v1, v2 = round(-(pl1 - s1), 2), round(-(pl2 - s2), 2)
                    if abs(v1) < 0.5 and abs(v2) < 0.5:
                        continue
                    subs.append({"key": "_pl", "label": lab, "cur": v1, "cmp": v2, "groups": [],
                                 "note": "Accumulated profit/loss: opening P&L balance plus all income and expense ledgers to this date" +
                                         (" (after closing stock)." if (s1 or s2) else " (before any closing-stock adjustment).")})
                    continue
                ids = set(A1.get(cat, {})) | set(A2.get(cat, {}))
                groups = defaultdict(list)
                for lid in ids:
                    v1, v2 = round(sgn * A1.get(cat, {}).get(lid, 0.0), 2), round(sgn * A2.get(cat, {}).get(lid, 0.0), 2)
                    if abs(v1) < 0.5 and abs(v2) < 0.5:
                        continue
                    groups[L[lid]["parent"] or lab].append({"id": lid if lid > 0 else None, "name": L[lid]["name"], "cur": v1, "cmp": v2,
                                                            "company_id": L[lid]["company_id"]})
                if not groups:
                    continue
                gl = []
                for g, items in groups.items():
                    items.sort(key=lambda x: -max(abs(x["cur"]), abs(x["cmp"])))
                    more = items[cap:]
                    gl.append({"group": g, "cur": round(sum(x["cur"] for x in items), 2), "cmp": round(sum(x["cmp"] for x in items), 2),
                               "count": len(items), "items": items[:cap],
                               "more": {"count": len(more), "cur": round(sum(x["cur"] for x in more), 2), "cmp": round(sum(x["cmp"] for x in more), 2)} if more else None})
                gl.sort(key=lambda x: -abs(x["cur"]))
                sub = {"key": cat, "label": lab, "cur": round(sum(x["cur"] for x in gl), 2), "cmp": round(sum(x["cmp"] for x in gl), 2), "groups": gl}
                if cat == "stock" and (n1 or n2):
                    sub["note"] = n1 or n2
                if cat in ("debtors", "creditors"):
                    sub["list"] = "receivables" if cat == "debtors" else "payables"
                subs.append(sub)
            if not subs:
                continue
            h = {"label": head, "cur": round(sum(x["cur"] for x in subs), 2), "cmp": round(sum(x["cmp"] for x in subs), 2), "subs": subs}
            tot[side][0] += h["cur"]; tot[side][1] += h["cmp"]
            sides[side].append(h)
        diff = [round(tot["asset"][0] - tot["liab"][0], 2), round(tot["asset"][1] - tot["liab"][1], 2)]
        if abs(diff[0]) >= 1 or abs(diff[1]) >= 1:
            sides["liab"].append({"label": "Difference in opening balances", "cur": diff[0], "cmp": diff[1], "subs": [], "diff": True})
            tot["liab"][0] += diff[0]; tot["liab"][1] += diff[1]
        return {"asof": d.isoformat(), "cmp_asof": dc.isoformat(), "liabilities": sides["liab"], "assets": sides["asset"],
                "total": {"liab": [round(x, 2) for x in tot["liab"]], "asset": [round(x, 2) for x in tot["asset"]]},
                "difference": diff, "stock_note": n1 or n2}

    # ------------------------------------------------------------ cash forecast
    def _party_history(self, cids, kind, asof):
        """FIFO per party over the last 2 years: open bill slices at asof (with dates) and the
        average days a bill took to settle in the last 12 months. One read of sum_day."""
        def calc():
            L = self.an.ledgers(cids)
            lo = asof - dt.timedelta(days=730)
            hist_from = asof - dt.timedelta(days=365)
            sgn = 1 if kind == "debtors" else -1
            b0 = self.an.balances(cids, lo - dt.timedelta(days=1))
            b1 = self.an.balances(cids, asof)
            rows = defaultdict(list)
            for lid, di, dr, cr in self.wh.q(
                    f"""SELECT s.ledger_id, s.d, s.dr, s.cr FROM sum_day s JOIN ledgers l ON l.id=s.ledger_id
                        WHERE s.company_id IN {_in(cids)} AND s.d BETWEEN ? AND ? AND l.category=? ORDER BY s.ledger_id, s.d""",
                    (d2i(lo), d2i(asof), kind)):
                bill, settle = (dr or 0, cr or 0) if sgn == 1 else (cr or 0, dr or 0)
                rows[lid].append((i2d(di), bill, settle))
            parties = {}
            ids = {lid for lid, l in L.items() if l["category"] == kind}
            for lid in ids:
                close = sgn * b1.get(lid, 0.0)
                rs = rows.get(lid, [])
                if close <= 0.5 and not rs:
                    continue
                q = deque()
                pool = 0.0
                op = sgn * b0.get(lid, 0.0)
                if op > 0.5:
                    q.append([None, op])
                elif op < -0.5:
                    pool = -op
                wd = wa = 0.0; n = 0
                for d, bill, settle in rs:
                    if bill > 0:
                        x = min(pool, bill); pool -= x; bill -= x
                        if bill > 0.005:
                            q.append([d, bill])
                    while settle > 0.005 and q:
                        h = q[0]; take = min(h[1], settle)
                        if h[0] is not None and d >= hist_from:
                            wd += take * (d - h[0]).days; wa += take; n += 1
                        h[1] -= take; settle -= take
                        if h[1] <= 0.005:
                            q.popleft()
                    if settle > 0.005:
                        pool += settle
                slices = [(d, a) for d, a in q if a > 0.5]
                # keep the slices consistent with the real balance (rounding / same-day effects)
                tot = sum(a for _, a in slices) - pool
                if close > 0.5 and abs(tot - close) > 1:
                    slices = _trim_to(slices, close)
                parties[lid] = {"bal": round(close, 2), "slices": slices if close > 0.5 else [],
                                "days": (wd / wa) if wa > 0 else None, "settled": round(wa, 2), "n": n,
                                "company_id": L[lid]["company_id"], "name": L[lid]["name"]}
            return parties
        return self.an.cached(("m_hist", tuple(cids), kind, asof), calc)

    def _credit_terms(self, cids):
        """Agreed credit days per party from Tally's bill-wise allocations ('30 Days')."""
        def calc():
            out = {}
            cnt = defaultdict(lambda: defaultdict(int))
            for cid, party, cp in self.wh.q(f"SELECT company_id, party, credit_period FROM bills WHERE company_id IN {_in(cids)} AND credit_period LIKE '%Day%'"):
                m = re.match(r"\s*(\d+)\s*Days?", cp or "", re.I)
                if m:
                    cnt[(cid, party)][int(m.group(1))] += 1
            for k, v in cnt.items():
                out[k] = max(v.items(), key=lambda kv: kv[1])[0]
            return out
        return self.an.cached(("m_terms", tuple(cids)), calc)

    def _recurring(self, cids, ref):
        """Average monthly cash outflows over the last up-to-6 full months before ref."""
        first, _ = self.an.data_range(cids)
        w_end = month_start(ref) - dt.timedelta(days=1)
        w_start = add_months(month_start(ref), -6)
        if first and month_start(first) > w_start:
            w_start = month_start(first) if first.day == 1 else add_months(month_start(first), 1)
        nm = (w_end.year * 12 + w_end.month) - (w_start.year * 12 + w_start.month) + 1
        L = self.an.ledgers(cids)
        lines = {"salary": [0.0, []], "rent": [0.0, []], "emi": [0.0, []], "tax": [0.0, []], "other": [0.0, []]}
        if nm <= 0:
            return {"months": 0, "from": None, "to": None, "lines": {}}
        cf = self.an._sum_by(cids, w_start, w_end, table="cash")
        for lid, (i, o, n) in cf.items():
            l = L.get(lid)
            if not l:
                continue
            c = l["category"]; nmn = (l["name"] or "") + " " + (l["parent"] or "")
            if c == "loans":
                k, v = "emi", o
            elif c == "iexp" and addback_kind(l) == "interest":
                k, v = "emi", o - i
            elif c in ("iexp", "dexp", "cur_liab") and SAL_RE.search(nmn):
                k, v = "salary", o - i
            elif c in ("iexp", "dexp", "cur_liab") and RENT_RE.search(nmn):
                k, v = "rent", o - i
            elif c == "tax":
                k, v = "tax", o - i
            elif c in ("iexp", "dexp", "purchase"):
                k, v = "other", o - i
            else:
                continue
            if abs(v) >= 0.5:
                lines[k][0] += v; lines[k][1].append({"id": lid, "name": l["name"], "amount": round(v / nm, 2)})
        out = {}
        for k, (v, ls) in lines.items():
            ls.sort(key=lambda x: -x["amount"])
            out[k] = {"monthly": round(max(0.0, v) / nm, 2), "ledgers": ls[:12]}
        return {"months": nm, "from": w_start.isoformat(), "to": w_end.isoformat(), "lines": out}

    def forecast(self, cids, asof, horizon_days=91):
        """The forecast exactly as the original dashboard has always received it."""
        def plain():
            f = dict(self.forecast_full(cids, asof, horizon_days))
            f.pop("whatif", None)
            for k in ("top_customers", "top_suppliers"):
                f[k] = [{kk: vv for kk, vv in r.items() if kk != "company_id"} for r in f[k]]
            return f
        return self.an.cached(("m_fc_plain", tuple(cids), asof, horizon_days), plain)

    def forecast_full(self, cids, asof, horizon_days=91):
        """Forecast plus what-if data (daily expected flows per party) – used by the new dashboard only."""
        def calc():
            last = self.an.last_entry_date(cids, asof) or asof
            cos = self.companies()
            pos = self.an.positions(cids, asof)
            opening = pos["cash_bank"]["total"]     # cash + bank in credit: a CC / OD drawn never makes the runway negative
            terms = self._credit_terms(cids)
            H = horizon_days
            flows = {"in": [0.0] * (H + 1), "out": [0.0] * (H + 1)}
            summary = {}
            party_rows = {"in": [], "out": []}
            for kind, key in (("debtors", "in"), ("creditors", "out")):
                hist = self._party_history(cids, kind, asof)
                # company-wide fallback: amount-weighted average of every party's history
                comp = defaultdict(lambda: [0.0, 0.0])
                for p in hist.values():
                    if p["days"] is not None:
                        comp[p["company_id"]][0] += p["days"] * p["settled"]; comp[p["company_id"]][1] += p["settled"]
                cavg = {c: (v[0] / v[1]) for c, v in comp.items() if v[1] > 0}
                S = {"due_in_horizon": 0.0, "overdue_recent": 0.0, "overdue_old": 0.0, "beyond": 0.0, "not_forecast": 0.0,
                     "total": 0.0, "basis": defaultdict(float)}
                for lid, p in hist.items():
                    if p["bal"] <= 0.5:
                        continue
                    S["total"] += p["bal"]
                    t = terms.get((p["company_id"], p["name"]))
                    if p["days"] is not None and p["settled"] >= 1000 and p["n"] >= 2:
                        days, basis = p["days"], "history"
                    elif t:
                        days, basis = float(t), "terms"
                    elif p["company_id"] in cavg:
                        days, basis = cavg[p["company_id"]], "company average"
                    else:
                        days, basis = 45.0, "default 45 days"
                    days = max(0.0, min(days, 180.0))
                    exp = 0.0
                    pf = [0.0] * (H + 1)          # this party's expected flow by day (for the what-if sliders)
                    for d, a in p["slices"]:
                        if d is None:
                            S["not_forecast"] += a; continue
                        due = d + dt.timedelta(days=round(days))
                        age = (asof - d).days
                        if due > asof:
                            off = (due - asof).days
                            if off <= H:
                                flows[key][off] += a; pf[off] += a; exp += a; S["due_in_horizon"] += a
                            else:
                                S["beyond"] += a
                        elif age <= 90:
                            _spread(flows[key], 1, 28, a); _spread(pf, 1, 28, a); exp += a; S["overdue_recent"] += a
                        elif age <= 180:
                            _spread(flows[key], 29, H, a); _spread(pf, 29, H, a); exp += a; S["overdue_old"] += a
                        else:
                            S["not_forecast"] += a
                    covered = sum(a for _, a in p["slices"])
                    if p["bal"] - covered > 0.5:
                        S["not_forecast"] += p["bal"] - covered
                    S["basis"][basis] += exp
                    if exp >= 0.5:
                        party_rows[key].append({"id": lid, "name": p["name"], "amount": round(exp, 2), "bal": p["bal"],
                                                "days": round(days), "basis": basis, "company_id": p["company_id"],
                                                "_pf": pf})
                S["basis"] = {k: round(v, 2) for k, v in S["basis"].items()}
                summary[key] = {k: (round(v, 2) if isinstance(v, float) else v) for k, v in S.items()}
                summary[key]["company_avg_days"] = {A_short(cos.get(c, {})): round(v) for c, v in cavg.items()}
                party_rows[key].sort(key=lambda x: -x["amount"])
            rec = self._recurring(cids, min(asof, last))
            fixed_m = sum(v["monthly"] for k, v in rec["lines"].items() if k != "other")
            daily_fixed = fixed_m * 12 / 365.0

            def bucket(a, b):   # days a..b inclusive
                i = sum(flows["in"][a:b + 1]); o = sum(flows["out"][a:b + 1]); f = daily_fixed * (b - a + 1)
                fx = {k: v["monthly"] * 12 / 365.0 * (b - a + 1) for k, v in rec["lines"].items() if k != "other"}
                return i, o, f, fx
            weeks, months = [], []
            run = opening
            for w in range(8):
                a, b = w * 7 + 1, w * 7 + 7
                i, o, f, fx = bucket(a, b)
                run += i - o - f
                weeks.append({"label": f"W{w + 1}", "from": (asof + dt.timedelta(days=a)).isoformat(), "to": (asof + dt.timedelta(days=b)).isoformat(),
                              "collections": round(i, 2), "payments": round(o, 2), "fixed": round(f, 2),
                              "fixed_split": {k: round(v, 2) for k, v in fx.items()}, "net": round(i - o - f, 2), "closing": round(run, 2)})
            run = opening
            for m in range(3):
                a, b = m * 30 + 1, m * 30 + 30 if m < 2 else H
                i, o, f, fx = bucket(a, b)
                run += i - o - f
                months.append({"label": f"Month {m + 1}", "from": (asof + dt.timedelta(days=a)).isoformat(), "to": (asof + dt.timedelta(days=b)).isoformat(),
                               "collections": round(i, 2), "payments": round(o, 2), "fixed": round(f, 2),
                               "fixed_split": {k: round(v, 2) for k, v in fx.items()}, "net": round(i - o - f, 2), "closing": round(run, 2)})
            # what-if data: daily expected flows for the 25 largest customers / suppliers, the rest pooled
            wi = {"days": H, "fixed_daily": round(daily_fixed, 2), "parties": {}, "other": {}}
            for key in ("in", "out"):
                tops = party_rows[key][:25]
                oth = [0.0] * (H + 1)
                for r in party_rows[key][25:]:
                    for i, v in enumerate(r["_pf"]):
                        oth[i] += v
                wi["parties"][key] = [{"id": r["id"], "name": r["name"], "company_id": r["company_id"], "amount": r["amount"],
                                       "flow": {str(i): round(v, 2) for i, v in enumerate(r["_pf"]) if abs(v) >= 0.01}} for r in tops]
                wi["other"][key] = {str(i): round(v, 2) for i, v in enumerate(oth) if abs(v) >= 0.01}
            for key in ("in", "out"):
                for r in party_rows[key]:
                    r.pop("_pf", None)
            return {"asof": asof.isoformat(), "last_entry": last.isoformat(), "stale_days": (asof - last).days, "whatif": wi,
                    "opening": round(opening, 2), "opening_split": {"cash_bank": pos["cash_bank"]["total"], "od": pos["od"]["total"],
                                                                          "cash_in_hand": pos["cash_bank"]["cash_in_hand"], "bank": pos["cash_bank"]["bank"],
                                                                          "net_of_od": pos["net_liquidity"],
                                                                          # fixed deposits: a buffer shown beside cash, never in the runway
                                                                          "fds": pos["fixed_deposits"]["total"], "fd_lien": pos["fixed_deposits"]["lien_total"],
                                                                          "cash_bank_fd": pos["cash_bank_fd"]["total"]},
                    "weeks": weeks, "months": months, "receivables": summary["in"], "payables": summary["out"],
                    "top_customers": party_rows["in"][:10], "top_suppliers": party_rows["out"][:10],
                    "recurring": rec, "fixed_monthly": round(fixed_m, 2),
                    "neg_weeks": [w["label"] for w in weeks if w["closing"] < 0],
                    "neg_months": [m["label"] for m in months if m["closing"] < 0]}
        return self.an.cached(("m_fc", tuple(cids), asof, horizon_days), calc)


def _spread(arr, a, b, amt):
    b = min(b, len(arr) - 1)
    n = b - a + 1
    if n <= 0:
        return
    per = amt / n
    for i in range(a, b + 1):
        arr[i] += per


def _trim_to(slices, close):
    """Keep the newest slices that add up to the party's real closing balance."""
    out, rem = [], close
    for d, a in sorted(slices, key=lambda x: (x[0] is None, x[0] or dt.date.min), reverse=True):
        if rem <= 0.5:
            break
        t = min(a, rem); out.append((d, t)); rem -= t
    if rem > 0.5:
        out.append((None, rem))
    return out


def A_short(c):
    n = (c or {}).get("short") or (c or {}).get("name") or ""
    n = re.sub(r"\s*-\s*\(.*$", "", n)
    n = re.sub(r"\b(PRIVATE|PVT\.?)\s+(LIMITED|LTD\.?)$", "", n, flags=re.I)
    n = re.sub(r"\b(LIMITED|LTD\.?|LLP)$", "", n, flags=re.I).strip()
    return n
