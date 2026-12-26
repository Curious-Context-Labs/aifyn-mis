# -*- coding: utf-8 -*-
"""
analytics.py - every number on the dashboard / in Q&A, as SQL on the warehouse
==============================================================================
All functions take a list of company ids (one company, or several = combined
view) and real dates. They read the small summary tables (sum_month, sum_day,
cash_day), so they stay fast no matter how many vouchers the company has.
Sign: amt > 0 = debit, < 0 = credit.
"""
import datetime as dt, re, threading
from collections import defaultdict, OrderedDict

# category -> (dashboard label)
CAT_LABEL = {
    "bank": "Bank accounts", "cash": "Cash in hand", "od": "Bank OD / CC", "debtors": "Customers (Sundry Debtors)",
    "creditors": "Suppliers (Sundry Creditors)", "sales": "Sales", "purchase": "Purchases",
    "dexp": "Direct expenses", "iexp": "Indirect expenses", "dinc": "Direct income", "iinc": "Other income",
    "tax": "Duties & taxes", "loans": "Loans taken", "capital": "Capital & reserves", "fixed": "Fixed assets",
    "invest": "Investments", "adv": "Loans & advances given", "deposits": "Deposits", "stock": "Stock",
    "cur_assets": "Other current assets", "cur_liab": "Other current liabilities", "suspense": "Suspense",
    "misc_asset": "Misc. assets", "branch": "Branch / divisions", "pl": "Profit & Loss A/c", "unknown": "Unclassified"}

# cash-flow bridge: counterparty category -> (section, line)
BRIDGE = {
    "debtors": ("Operating", "Collections from customers"),
    "sales": ("Operating", "Cash sales & other receipts"), "dinc": ("Operating", "Cash sales & other receipts"),
    "iinc": ("Operating", "Cash sales & other receipts"),
    "creditors": ("Operating", "Payments to suppliers"),
    "purchase": ("Operating", "Direct purchases & expenses"), "dexp": ("Operating", "Direct purchases & expenses"),
    "iexp": ("Operating", "Operating expenses (salary, rent, etc.)"),
    "tax": ("Operating", "Taxes paid (GST / TDS etc.)"),
    "adv": ("Operating", "Advances & deposits (net)"), "deposits": ("Operating", "Advances & deposits (net)"),
    "cur_assets": ("Operating", "Other operating items (net)"), "cur_liab": ("Operating", "Other operating items (net)"),
    "suspense": ("Operating", "Other operating items (net)"), "misc_asset": ("Operating", "Other operating items (net)"),
    "branch": ("Operating", "Other operating items (net)"), "stock": ("Operating", "Other operating items (net)"),
    "unknown": ("Operating", "Other operating items (net)"), "pl": ("Operating", "Other operating items (net)"),
    "fixed": ("Investing", "Fixed assets bought / sold"), "invest": ("Investing", "Investments made / redeemed"),
    "loans": ("Financing", "Loans taken / repaid (net)"), "od": ("Financing", "Loans taken / repaid (net)"),
    "capital": ("Financing", "Capital introduced / drawings"),
}
SECTION_ORDER = ["Operating", "Investing", "Financing"]
LINE_ORDER = ["Collections from customers", "Cash sales & other receipts", "Payments to suppliers",
              "Direct purchases & expenses", "Operating expenses (salary, rent, etc.)", "Taxes paid (GST / TDS etc.)",
              "Advances & deposits (net)", "Other operating items (net)", "Fixed assets bought / sold",
              "Investments made / redeemed", "Loans taken / repaid (net)", "Capital introduced / drawings"]

# P&L / activity metrics: name -> (categories, sign) ; value = sign * SUM(amt)
METRICS = OrderedDict([
    ("sales", (("sales",), -1, "Sales")),
    ("purchases", (("purchase",), 1, "Purchases")),
    ("direct_expenses", (("dexp",), 1, "Direct expenses")),
    ("indirect_expenses", (("iexp",), 1, "Indirect expenses")),
    ("expenses", (("dexp", "iexp"), 1, "Expenses (direct + indirect)")),
    ("other_income", (("dinc", "iinc"), -1, "Other income")),
])


def d2i(d):
    return d.year * 10000 + d.month * 100 + d.day


def i2d(i):
    return dt.date(i // 10000, i // 100 % 100, i % 100)


def ym_of(d):
    return d.year * 100 + d.month


def month_start(d):
    return d.replace(day=1)


def month_end(d):
    return (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)


def add_months(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return dt.date(y, m + 1, 1)


def fy_start(d):
    return dt.date(d.year if d.month >= 4 else d.year - 1, 4, 1)


def _in(cids):
    return "(" + ",".join(str(int(c)) for c in cids) + ")"


def _range_sql(table, col, d1, d2):
    """Split [d1,d2] into whole months (use sum_month) + edge days (use sum_day).
    Returns list of (sql-fragment, args) to UNION."""
    return None


def cash_split(cash, bank, od):
    """THE cash position rule, used by every screen, answer and forecast:
    cash & bank = cash in hand + bank accounts in credit (incl. a CC / OD account that is in credit);
    CC / OD used = CC / OD accounts drawn + bank accounts overdrawn (a positive amount), never netted into cash.
    Items carry balances in book sign (+ = money you have)."""
    ci = [x for x in cash]
    bk = [x for x in bank + od if x["bal"] > 0]
    odl = [x for x in od + bank if x["bal"] < 0]
    for x in odl:
        x["kind"] = "od" if x.get("kind") == "od" else x.get("kind", "bank")
    cih = round(sum(x["bal"] for x in ci), 2)
    bnk = round(sum(x["bal"] for x in bk), 2)
    items = sorted(ci + bk, key=lambda x: -abs(x["bal"]))
    odl.sort(key=lambda x: -abs(x["bal"]))
    return {"cash_in_hand": cih, "bank": bnk, "cash_bank": round(cih + bnk, 2), "cash_items": items,
            "od_used": round(-sum(x["bal"] for x in odl), 2), "od_items": odl}


# ---- Fixed deposits (FDs / FDRs): shown BESIDE cash & bank, never inside it (the owner, 23 Nov)
# Picked from ledgers under Deposits (Asset) or Investments (and their sub-groups) whose NAME says FD / FDR /
# fixed deposit / term deposit. Interest / TDS / accrued-interest ledgers are not deposits. Only debit balances count;
# a deposit ledger in credit stays where it was (and is reported so it can be checked in Tally).
FD_NAME_RE = re.compile(r"\bfdr?s?(?![a-z])|\bf\.\s?d\.|\bfixed[\s-]*deposit|\bterm[\s-]*deposit", re.I)
FD_NOT_RE = re.compile(r"\binterest\b|\baccrued\b|\btds\b|\bsecurity\b|\brent\b|\bemd\b|\bearnest\b|\btender\b", re.I)
FD_LIEN_RE = re.compile(r"\bmargin|\blien|\bbg\b|\bbank\s*guarantee|\blc\b|\bl/c\b|\bletter\s*of\s*credit", re.I)
FD_CATS = ("deposits", "invest")


def is_fd_ledger(name, category):
    """A fixed deposit: under Deposits (Asset) / Investments, name says FD / FDR / fixed or term deposit,
    and it is not an interest / TDS line or a security / rent / EMD / tender deposit."""
    n = name or ""
    return category in FD_CATS and bool(FD_NAME_RE.search(n)) and not FD_NOT_RE.search(n)


def is_lien_fd(name):
    """Margin money / lien-marked FD (against a bank guarantee or letter of credit): locked, not free cash."""
    return bool(FD_LIEN_RE.search(name or ""))


def fd_split(items):
    """items: ledger balances (book sign, + = debit) of the Deposits (Asset) and Investments categories.
    -> (fd: debit-balance FD ledgers, each with 'lien'; fd_credit: FD ledgers in credit (not counted); rest)."""
    fd, cr, rest = [], [], []
    for x in items:
        if is_fd_ledger(x.get("name"), x.get("kind")):
            if x["bal"] > 0:
                fd.append(dict(x, lien=is_lien_fd(x.get("name")), kind="fd", src=x.get("kind")))
                continue
            cr.append(x)
        rest.append(x)
    fd.sort(key=lambda x: -x["bal"])
    return fd, cr, rest


class Analytics:
    def __init__(self, wh):
        self.wh = wh
        self._cache = {}
        self._lock = threading.Lock()
        self.calc = None            # calc_settings.CalcSettings (WORKPLAN P2-1); None = today's rules

    # ------------------------------------------------------------ caching
    def version(self):
        v = self.wh.kv_get("data_version", "0")
        cv = self.calc.version() if self.calc else ""
        return v + ":" + cv if cv else v      # a changed calculation setting is a new cache key

    def setting(self, key, cids):
        """A calculation setting for these companies (P2-1); today's rule when no settings are attached."""
        if self.calc is None:
            import calc_settings
            return calc_settings.DEFAULTS[key]
        return self.calc.for_cids(key, cids)

    def gst_on_sales(self, cids, d1, d2):
        """GST credited in vouchers that have a sales line, for the companies set to show sales including GST."""
        inc = [c for c in cids if self.calc is not None and self.calc.get("gst_in_sales", c) == "including"]
        if not inc:
            return 0.0
        r = self.wh.q1(f"""SELECT -SUM(e.amt) FROM entries e JOIN ledgers l ON l.id=e.ledger_id
                 WHERE e.company_id IN {_in(inc)} AND e.date BETWEEN ? AND ? AND l.category='tax'
                 AND EXISTS (SELECT 1 FROM entries e2 JOIN ledgers l2 ON l2.id=e2.ledger_id
                             WHERE e2.company_id=e.company_id AND e2.master_id=e.master_id AND l2.category='sales')""",
                       (d2i(d1), d2i(d2)))
        return (r[0] if r else 0) or 0.0

    def cached(self, key, fn):
        k = (self.version(),) + key
        with self._lock:
            if k in self._cache:
                return self._cache[k]
        v = fn()
        with self._lock:
            if len(self._cache) > 1500:
                self._cache.clear()
            self._cache[k] = v
        return v

    # ------------------------------------------------------------ basics
    def ledgers(self, cids):
        return self.cached(("ledgers", tuple(cids)), lambda: {r["id"]: dict(r) for r in self.wh.q(
            f"SELECT id, company_id, name, parent, primary_group, category, is_cash, opening FROM ledgers WHERE company_id IN {_in(cids)}")})

    def data_range(self, cids):
        def calc():
            lo = self.wh.q1(f"SELECT MIN(d) FROM sum_day WHERE company_id IN {_in(cids)}")[0]
            hi = self.wh.q1(f"SELECT MAX(d) FROM sum_day WHERE company_id IN {_in(cids)}")[0]
            return (i2d(lo) if lo else None, i2d(hi) if hi else None)
        return self.cached(("range", tuple(cids)), calc)

    def last_entry_date(self, cids, upto=None):
        upto = upto or dt.date.today()
        r = self.wh.q1(f"SELECT MAX(d) FROM sum_day WHERE company_id IN {_in(cids)} AND d<=?", (d2i(upto),))
        return i2d(r[0]) if r and r[0] else None

    @staticmethod
    def _parts(d1, d2):
        """Split [d1, d2] into ('day', a, b) edge pieces and one ('month', a, b) middle piece."""
        parts = []
        if d2 < d1:
            return parts
        a = d1
        if a.day != 1:
            e = min(d2, month_end(a))
            parts.append(("day", a, e))
            a = e + dt.timedelta(days=1)
        if a <= d2:
            last_full_end = month_end(d2) if d2 == month_end(d2) else month_start(d2) - dt.timedelta(days=1)
            if last_full_end >= a:
                parts.append(("month", a, last_full_end))
                a = last_full_end + dt.timedelta(days=1)
            if a <= d2:
                parts.append(("day", a, d2))
        return parts

    def _sum_by(self, cids, d1, d2, group="ledger_id", table="sum"):
        """SUM(dr), SUM(cr) (or cash inflow/outflow) for [d1,d2] grouped by ledger:
        whole months from the *_month summary, only the edge days from *_day.
        Cached: P&L, cash bridge, collections and payments share one read."""
        return self.cached(("sumby", tuple(cids), d1, d2, table), lambda: self._sum_by_calc(cids, d1, d2, table))

    def _sum_by_calc(self, cids, d1, d2, table):
        out = defaultdict(lambda: [0.0, 0.0, 0])
        mt, dtb, a_, b_ = ("sum_month", "sum_day", "dr", "cr") if table == "sum" else ("cash_month", "cash_day", "inflow", "outflow")
        for kind, x, y in self._parts(d1, d2):
            if kind == "month":
                rows = self.wh.q(f"SELECT ledger_id, SUM({a_}), SUM({b_}), SUM(n) FROM {mt} WHERE company_id IN {_in(cids)} "
                                 f"AND ym BETWEEN ? AND ? GROUP BY ledger_id", (ym_of(x), ym_of(y)))
            else:
                rows = self.wh.q(f"SELECT ledger_id, SUM({a_}), SUM({b_}), SUM(n) FROM {dtb} WHERE company_id IN {_in(cids)} "
                                 f"AND d BETWEEN ? AND ? GROUP BY ledger_id", (d2i(x), d2i(y)))
            for lid, dr, cr, n in rows:
                o = out[lid]; o[0] += dr or 0; o[1] += cr or 0; o[2] += n or 0
        return dict(out)

    def cat_sum(self, cids, d1, d2):
        """Per-category totals for [d1, d2]: {category: [dr, cr, cash_in, cash_out]}.
        Whole months come from cat_month (a few rows per month); edge days from the daily tables."""
        def calc():
            out = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])
            for k, x, y in self._parts(d1, d2):
                if k == "month":
                    for c, dr, cr, ci, co in self.wh.q(
                            f"SELECT category, SUM(dr), SUM(cr), SUM(cash_in), SUM(cash_out) FROM cat_month "
                            f"WHERE company_id IN {_in(cids)} AND ym BETWEEN ? AND ? GROUP BY category", (ym_of(x), ym_of(y))):
                        o = out[c]; o[0] += dr or 0; o[1] += cr or 0; o[2] += ci or 0; o[3] += co or 0
                else:
                    for c, dr, cr in self.wh.q(
                            f"SELECT l.category, SUM(s.dr), SUM(s.cr) FROM sum_day s JOIN ledgers l ON l.id=s.ledger_id "
                            f"WHERE s.company_id IN {_in(cids)} AND s.d BETWEEN ? AND ? GROUP BY l.category", (d2i(x), d2i(y))):
                        o = out[c]; o[0] += dr or 0; o[1] += cr or 0
                    for c, ci, co in self.wh.q(
                            f"SELECT l.category, SUM(s.inflow), SUM(s.outflow) FROM cash_day s JOIN ledgers l ON l.id=s.ledger_id "
                            f"WHERE s.company_id IN {_in(cids)} AND s.d BETWEEN ? AND ? GROUP BY l.category", (d2i(x), d2i(y))):
                        o = out[c]; o[2] += ci or 0; o[3] += co or 0
            return dict(out)
        return self.cached(("catsum", tuple(cids), d1, d2), calc)

    def cash_totals(self, cids, d1, d2):
        cs = self.cat_sum(cids, d1, d2)
        i = sum(v[2] for v in cs.values()); o = sum(v[3] for v in cs.values())
        return {"total_in": round(i, 2), "total_out": round(o, 2), "net_change": round(i - o, 2)}

    def party_sum(self, cids, kind, d1, d2):
        """Billing per party for vouchers containing a Sales ('S') / Purchase ('P') line (+ = debit)."""
        def calc():
            out = defaultdict(float)
            for k, x, y in self._parts(d1, d2):
                if k == "month":
                    rows = self.wh.q(f"SELECT ledger_id, SUM(amt) FROM party_month WHERE company_id IN {_in(cids)} AND kind=? "
                                     f"AND ym BETWEEN ? AND ? GROUP BY ledger_id", (kind, ym_of(x), ym_of(y)))
                else:
                    rows = self.wh.q(f"SELECT ledger_id, SUM(amt) FROM party_day WHERE company_id IN {_in(cids)} AND kind=? "
                                     f"AND d BETWEEN ? AND ? GROUP BY ledger_id", (kind, d2i(x), d2i(y)))
                for lid, v in rows:
                    out[lid] += v or 0
            return dict(out)
        return self.cached(("party", tuple(cids), kind, d1, d2), calc)

    def balances(self, cids, d):
        """Closing balance of every ledger at end of day d = opening + running
        total at the last month-end before d (bal_month) + the days of d's month."""
        def calc():
            L = self.ledgers(cids)
            if d == month_end(d):
                ym, tail = ym_of(d), None
            else:
                ym, tail = ym_of(add_months(month_start(d), -1)), (month_start(d), d)
            rows = self.wh.q(f"""SELECT l.id, l.opening,
                     (SELECT b.cum_dr - b.cum_cr FROM bal_month b WHERE b.company_id=l.company_id AND b.ledger_id=l.id
                       AND b.ym<=? ORDER BY b.ym DESC LIMIT 1)
                     FROM ledgers l WHERE l.company_id IN {_in(cids)}""", (ym,))
            bal = {lid: (op or 0.0) + (mv or 0.0) for lid, op, mv in rows}
            if tail:
                for lid, dr, cr in self.wh.q(f"SELECT ledger_id, SUM(dr), SUM(cr) FROM sum_day WHERE company_id IN {_in(cids)} "
                                             f"AND d BETWEEN ? AND ? GROUP BY ledger_id", (d2i(tail[0]), d2i(tail[1]))):
                    bal[lid] = bal.get(lid, 0.0) + (dr or 0) - (cr or 0)
            return bal
        return self.cached(("bal", tuple(cids), d), calc)

    # ------------------------------------------------------------ positions (balance sheet items)
    def positions(self, cids, d):
        def calc():
            L = self.ledgers(cids)
            bal = self.balances(cids, d)
            by = defaultdict(list)
            for lid, b in bal.items():
                if abs(b) < 0.5 or lid not in L:
                    continue
                l = L[lid]
                by[l["category"]].append({"id": lid, "name": l["name"], "group": l["parent"], "bal": round(b, 2),
                                          "company_id": l["company_id"], "kind": l["category"]})
            for v in by.values():
                v.sort(key=lambda x: -abs(x["bal"]))

            def tot(lst, sign=1, only=None):
                xs = [x for x in lst if only is None or (only == "dr" and x["bal"] > 0) or (only == "cr" and x["bal"] < 0)]
                return round(sum(x["bal"] for x in xs) * sign, 2), xs

            cp = cash_split(by["cash"], by["bank"], by["od"])
            cash_t, cash_l = cp["cash_bank"], cp["cash_items"]
            od_t, od_l = cp["od_used"], cp["od_items"]
            rec_t, rec_l = tot(by["debtors"], 1, "dr")
            cadv_t, cadv_l = tot(by["debtors"], -1, "cr")
            pay_t, pay_l = tot(by["creditors"], -1, "cr")
            sadv_t, sadv_l = tot(by["creditors"], 1, "dr")
            loans_t, loans_l = tot(by["loans"], -1)
            fd_l, fd_cr, dep_rest = fd_split(by["deposits"] + by["invest"])
            fd_t = round(sum(x["bal"] for x in fd_l), 2)
            lien_t = round(sum(x["bal"] for x in fd_l if x["lien"]), 2)
            adv_t, adv_l = tot(by["adv"] + [x for x in dep_rest if x["kind"] == "deposits"])
            tax_t, tax_l = tot(by["tax"], -1)
            fa_t, fa_l = tot(by["fixed"])
            inv_t, inv_l = tot([x for x in dep_rest if x["kind"] == "invest"])
            ocl_t, ocl_l = tot(by["cur_liab"], -1)
            oca_t, oca_l = tot(by["cur_assets"])
            cap_t, cap_l = tot(by["capital"], -1)
            return {
                "as_of": d.isoformat(),
                "cash_bank": {"total": cash_t, "items": cash_l, "cash_in_hand": cp["cash_in_hand"], "bank": cp["bank"],
                              "note": "Cash in hand + bank accounts in credit. CC / OD and loans are shown separately."},
                "od": {"total": od_t, "items": od_l, "note": "CC / OD drawn (incl. overdrawn bank accounts) – not deducted from cash"},
                "fixed_deposits": {"total": fd_t, "items": fd_l, "count": len(fd_l), "lien_total": lien_t,
                                   "lien_count": sum(1 for x in fd_l if x["lien"]), "free_total": round(fd_t - lien_t, 2),
                                   "credit_items": [dict(x) for x in fd_cr], "credit_total": round(-sum(x["bal"] for x in fd_cr), 2),
                                   "note": "FD / FDR ledgers under Deposits (Asset) or Investments with a debit balance. Shown beside cash & bank, "
                                           "not inside it. Margin money / lien-marked FDs (BG, LC) are locked."},
                "cash_bank_fd": {"total": round(cash_t + fd_t, 2), "cash_bank": cash_t, "fds": fd_t, "lien_total": lien_t,
                                 "note": "Cash & bank + fixed deposits. CC / OD and loans are never netted."},
                "receivables": {"total": rec_t, "items": rec_l, "count": len(rec_l)},
                "customer_advances": {"total": cadv_t, "items": [dict(x, bal=-x["bal"]) for x in cadv_l], "count": len(cadv_l)},
                "payables": {"total": pay_t, "items": [dict(x, bal=-x["bal"]) for x in pay_l], "count": len(pay_l)},
                "supplier_advances": {"total": sadv_t, "items": sadv_l, "count": len(sadv_l)},
                "loans_taken": {"total": loans_t, "items": [dict(x, bal=-x["bal"]) for x in loans_l]},
                "loans_advances_given": {"total": adv_t, "items": adv_l},
                "taxes": {"total": tax_t, "items": [dict(x, bal=-x["bal"]) for x in tax_l],
                          "note": "positive = payable to government, negative = input credit / refund due"},
                "fixed_assets": {"total": fa_t, "items": fa_l}, "investments": {"total": inv_t, "items": inv_l},
                "other_cur_liab": {"total": ocl_t, "items": [dict(x, bal=-x["bal"]) for x in ocl_l]},
                "other_cur_assets": {"total": oca_t, "items": oca_l},
                "capital": {"total": cap_t, "items": [dict(x, bal=-x["bal"]) for x in cap_l]},
                "net_liquidity": round(cash_t - od_t, 2),        # secondary figure only ("net of CC / OD")
                "net_working": round(cash_t - od_t + rec_t - pay_t - cadv_t + sadv_t, 2),
            }
        return self.cached(("pos", tuple(cids), d), calc)

    # ------------------------------------------------------------ activity / P&L
    def metric_total(self, cids, metric, d1, d2):
        cats, sign, _ = METRICS[metric]
        L = self.ledgers(cids)
        s = self._sum_by(cids, d1, d2)
        return round(sign * sum(dr - cr for lid, (dr, cr, n) in s.items() if L.get(lid, {}).get("category") in cats), 2)

    def pl(self, cids, d1, d2):
        def calc():
            cat = defaultdict(float)
            for c, (dr, cr, ci, co) in self.cat_sum(cids, d1, d2).items():
                cat[c] += dr - cr
            sales = -cat["sales"]; purch = cat["purchase"]; dexp = cat["dexp"]; dinc = -cat["dinc"]
            iexp = cat["iexp"]; iinc = -cat["iinc"]
            gp = sales + dinc - purch - dexp
            net = gp + iinc - iexp
            # P2-1 gst_in_sales: sales may be shown including GST; profit stays worked out without it
            sales += self.gst_on_sales(cids, d1, d2)
            return {k: round(v, 2) for k, v in dict(sales=sales, purchases=purch, direct_expenses=dexp, direct_income=dinc,
                                                     gross_profit_before_stock=gp, indirect_expenses=iexp, other_income=iinc,
                                                     net_profit_before_stock=net).items()}
        return self.cached(("pl", tuple(cids), d1, d2), calc)

    def top_ledgers(self, cids, cats, sign, d1, d2, n=10, like=None):
        L = self.ledgers(cids)
        s = self._sum_by(cids, d1, d2)
        rows = []
        for lid, (dr, cr, k) in s.items():
            l = L.get(lid)
            if not l or l["category"] not in cats:
                continue
            if like and not like(l):
                continue
            v = sign * (dr - cr)
            if abs(v) >= 0.5:
                rows.append({"id": lid, "name": l["name"], "group": l["parent"], "amount": round(v, 2), "entries": k})
        rows.sort(key=lambda x: -x["amount"])
        return rows[:n] if n else rows

    def group_totals(self, cids, cats, sign, d1, d2):
        """Totals by Tally group (e.g. Salary A/c, Tour Exp, Office Exp)."""
        g = defaultdict(float)
        for r in self.top_ledgers(cids, cats, sign, d1, d2, n=0):
            g[r["group"] or "-"] += r["amount"]
        return sorted(({"group": k, "amount": round(v, 2)} for k, v in g.items()), key=lambda x: -x["amount"])

    # ------------------------------------------------------------ cash flow
    def cash_flow(self, cids, d1, d2):
        """Cash & bank bridge for [d1, d2]. Reconciles by construction AND is
        cross-checked against the cash/bank ledger balances."""
        def calc():
            L = self.ledgers(cids)
            cf = self._sum_by(cids, d1, d2, table="cash")
            lines = OrderedDict((ln, {"line": ln, "section": None, "inflow": 0.0, "outflow": 0.0}) for ln in LINE_ORDER)
            per_ledger = []
            for lid, (i, o, n) in cf.items():
                l = L.get(lid, {"category": "unknown", "name": "?", "parent": ""})
                sec, ln = BRIDGE.get(l["category"], ("Operating", "Other operating items (net)"))
                x = lines[ln]; x["section"] = sec; x["inflow"] += i; x["outflow"] += o
                per_ledger.append({"id": lid, "name": l["name"], "group": l.get("parent"), "line": ln,
                                   "inflow": round(i, 2), "outflow": round(o, 2), "net": round(i - o, 2)})
            for ln, x in lines.items():
                x["section"] = x["section"] or next(s for c, (s, l2) in BRIDGE.items() if l2 == ln)
                x["net"] = round(x["inflow"] - x["outflow"], 2)
                x["inflow"] = round(x["inflow"], 2); x["outflow"] = round(x["outflow"], 2)
            cash_ids = [lid for lid, l in L.items() if l["is_cash"]]
            b_open = self.balances(cids, d1 - dt.timedelta(days=1))
            b_close = self.balances(cids, d2)
            opening = round(sum(b_open.get(i, 0) for i in cash_ids), 2)
            closing = round(sum(b_close.get(i, 0) for i in cash_ids), 2)
            secs = OrderedDict()
            for s in SECTION_ORDER:
                ls = [x for x in lines.values() if x["section"] == s and (x["inflow"] or x["outflow"])]
                secs[s] = {"lines": ls, "net": round(sum(x["net"] for x in ls), 2),
                           "inflow": round(sum(x["inflow"] for x in ls), 2), "outflow": round(sum(x["outflow"] for x in ls), 2)}
            net = round(sum(v["net"] for v in secs.values()), 2)
            per_ledger.sort(key=lambda r: -abs(r["net"]))
            return {"from": d1.isoformat(), "to": d2.isoformat(), "opening": opening, "closing": closing,
                    "sections": secs, "net_change": net, "difference": round(opening + net - closing, 2),
                    "total_in": round(sum(v["inflow"] for v in secs.values()), 2),
                    "total_out": round(sum(v["outflow"] for v in secs.values()), 2),
                    "top": per_ledger[:40]}
        return self.cached(("cf", tuple(cids), d1, d2), calc)

    def cash_by_party(self, cids, d1, d2, cats=None, direction="in", n=10):
        L = self.ledgers(cids)
        cf = self._sum_by(cids, d1, d2, table="cash")
        rows = []
        for lid, (i, o, k) in cf.items():
            l = L.get(lid)
            if not l or (cats and l["category"] not in cats):
                continue
            v = i if direction == "in" else o
            if v >= 0.5:
                rows.append({"id": lid, "name": l["name"], "group": l["parent"], "amount": round(v, 2), "entries": k})
        rows.sort(key=lambda x: -x["amount"])
        return rows[:n] if n else rows

    def collections(self, cids, d1, d2):
        """Money received from customers: GROSS cash/bank receipts credited to customer
        (debtor) ledgers, and money paid back to customer ledgers (refunds etc.)."""
        v = self.cat_sum(cids, d1, d2).get("debtors", [0, 0, 0, 0])
        return round(v[2], 2), round(v[3], 2)

    def supplier_payments(self, cids, d1, d2):
        v = self.cat_sum(cids, d1, d2).get("creditors", [0, 0, 0, 0])
        return round(v[3], 2), round(v[2], 2)

    # ------------------------------------------------------------ monthly series
    def monthly(self, cids, d1, d2):
        def calc():
            L = self.ledgers(cids)
            months = []
            x = month_start(d1)
            while x <= d2:
                months.append(ym_of(x)); x = add_months(x, 1)
            M = {ym: defaultdict(float) for ym in months}
            cash_ids = {lid for lid, l in L.items() if l["is_cash"]}
            b0 = self.balances(cids, month_start(d1) - dt.timedelta(days=1))
            run = sum(b0.get(i, 0) for i in cash_ids)
            cnet = defaultdict(float)
            # cat_month: a few rows per month, kept up to date at sync time
            for ym, c, isc, dr, cr, ci, co in self.wh.q(
                    f"SELECT ym, category, is_cash, SUM(dr), SUM(cr), SUM(cash_in), SUM(cash_out) FROM cat_month "
                    f"WHERE company_id IN {_in(cids)} AND ym BETWEEN ? AND ? GROUP BY ym, category, is_cash", (ym_of(d1), ym_of(d2))):
                if ym not in M:
                    continue
                net = (dr or 0) - (cr or 0)
                if isc:
                    cnet[ym] += net
                for k, (cats, sign, _) in METRICS.items():
                    if c in cats:
                        M[ym][k] += sign * net
                M[ym]["cash_in"] += ci or 0
                M[ym]["cash_out"] += co or 0
                if c == "debtors":
                    M[ym]["collections"] += (ci or 0)
                if c == "creditors":
                    M[ym]["supplier_payments"] += (co or 0)
            out = []
            for ym in months:
                run += cnet.get(ym, 0.0)
                r = {k: round(v, 2) for k, v in M[ym].items()}
                for k in list(METRICS) + ["cash_in", "cash_out", "collections", "supplier_payments"]:
                    r.setdefault(k, 0.0)
                r["net_cash"] = round(r["cash_in"] - r["cash_out"], 2)
                r["profit_before_stock"] = round(r["sales"] + r["other_income"] - r["purchases"] - r["expenses"], 2)
                r["closing_net"] = round(run, 2)            # net of CC / OD (secondary)
                me = min(month_end(dt.date(ym // 100, ym % 100, 1)), d2)
                pm = self.positions(cids, me)
                r["closing_cash"] = pm["cash_bank"]["total"]   # cash + bank in credit; CC / OD separately
                r["closing_od"] = pm["od"]["total"]
                r["ym"] = ym
                r["label"] = dt.date(ym // 100, ym % 100, 1).strftime("%b %y")
                out.append(r)
            return out
        return self.cached(("monthly", tuple(cids), d1, d2), calc)

    # ------------------------------------------------------------ receivable ageing (FIFO)
    def aging(self, cids, d, kind="debtors", top=0):
        """FIFO ageing: a party's balance is made of its latest bills; older
        bills are assumed settled first. Buckets by days outstanding at d.
        Reads the daily summary for the last 180 days in ONE query; anything
        older is by definition in the 180+ bucket."""
        def calc():
            pos = self.positions(cids, d)
            items = pos["receivables"]["items"] if kind == "debtors" else pos["payables"]["items"]
            buckets = ["0-30", "31-60", "61-90", "91-180", "180+"]
            tot = {b: 0.0 for b in buckets}
            col = "dr" if kind == "debtors" else "cr"
            lo = d - dt.timedelta(days=180)
            want = {it["id"] for it in items}
            per = defaultdict(list)
            if want:
                for lid, di, a in self.wh.q(f"""SELECT s.ledger_id, s.d, s.{col} FROM sum_day s JOIN ledgers l ON l.id=s.ledger_id
                        WHERE s.company_id IN {_in(cids)} AND s.d BETWEEN ? AND ? AND l.category=? AND s.{col}>0""",
                                            (d2i(lo), d2i(d), kind)):
                    if lid in want:
                        per[lid].append((di, a))
            parties = []
            for it in items:
                remaining = it["bal"]
                pb = {b: 0.0 for b in buckets}
                oldest = None
                for di, a in sorted(per.get(it["id"], ()), reverse=True):
                    if remaining <= 0.5:
                        break
                    take = min(remaining, a)
                    age = (d - i2d(di)).days
                    b = "0-30" if age <= 30 else "31-60" if age <= 60 else "61-90" if age <= 90 else "91-180"
                    pb[b] += take; remaining -= take; oldest = age
                older = remaining > 0.5
                if older:
                    pb["180+"] += remaining
                for b in buckets:
                    tot[b] += pb[b]
                parties.append({"name": it["name"], "id": it["id"], "bal": it["bal"], "company_id": it["company_id"],
                                "buckets": {k: round(v, 2) for k, v in pb.items()}, "_rem": remaining if older else 0,
                                "over_90": round(pb["91-180"] + pb["180+"], 2), "oldest_days": oldest})
            parties.sort(key=lambda x: -x["over_90"])
            # exact age of the oldest unpaid bill, looked up only for the parties shown first
            for p in parties[:max(top, 60)]:
                rem = p.pop("_rem")
                if rem:
                    p["oldest_days"] = None
                    for di, a in self.wh.q(f"SELECT d, {col} FROM sum_day WHERE company_id=? AND ledger_id=? AND d<? AND {col}>0 "
                                           f"ORDER BY d DESC", (p["company_id"], p["id"], d2i(lo))):
                        rem -= a
                        p["oldest_days"] = (d - i2d(di)).days
                        if rem <= 0.5:
                            break
                    if rem > 0.5:          # part of it is the opening balance
                        p["oldest_days"] = None
            for p in parties[max(top, 60):]:
                p.pop("_rem", None)
            return {"buckets": {k: round(v, 2) for k, v in tot.items()}, "parties": parties[:top] if top else parties}
        return self.cached(("aging", tuple(cids), d, kind, top), calc)

    # ------------------------------------------------------------ ledger statement (paginated)
    def ledger_statement(self, lid, d1, d2, limit=200, offset=0):
        l = self.wh.q1("SELECT * FROM ledgers WHERE id=?", (lid,))
        if not l:
            return None
        b = self.balances([l["company_id"]], d1 - dt.timedelta(days=1)).get(lid, l["opening"] or 0)
        rows = self.wh.q("""SELECT e.date, v.vtype, v.vno, e.amt, e.master_id,
                 (SELECT GROUP_CONCAT(l2.name, ' | ') FROM entries e2 JOIN ledgers l2 ON l2.id=e2.ledger_id
                   WHERE e2.company_id=e.company_id AND e2.master_id=e.master_id AND e2.ledger_id<>e.ledger_id) AS other
                 FROM entries e JOIN vouchers v ON v.company_id=e.company_id AND v.master_id=e.master_id
                 WHERE e.company_id=? AND e.ledger_id=? AND e.date BETWEEN ? AND ? ORDER BY e.date, e.master_id
                 LIMIT ? OFFSET ?""", (l["company_id"], lid, d2i(d1), d2i(d2), limit, offset))
        n = self.wh.q1("SELECT COUNT(*), SUM(CASE WHEN amt>0 THEN amt ELSE 0 END), SUM(CASE WHEN amt<0 THEN -amt ELSE 0 END) "
                       "FROM entries WHERE company_id=? AND ledger_id=? AND date BETWEEN ? AND ?",
                       (l["company_id"], lid, d2i(d1), d2i(d2)))
        return {"ledger": dict(l), "opening": round(b, 2), "count": n[0], "debit": round(n[1] or 0, 2),
                "credit": round(n[2] or 0, 2), "closing": round(b + (n[1] or 0) - (n[2] or 0), 2),
                "rows": [{"date": i2d(r[0]).isoformat(), "type": r[1], "no": r[2], "amt": r[3], "other": r[5]} for r in rows]}

    def ledger_monthly(self, lid, d1, d2):
        l = self.wh.q1("SELECT company_id FROM ledgers WHERE id=?", (lid,))
        rows = self.wh.q("SELECT ym, dr, cr, n FROM sum_month WHERE company_id=? AND ledger_id=? AND ym BETWEEN ? AND ? ORDER BY ym",
                         (l[0], lid, ym_of(d1), ym_of(d2)))
        return [{"ym": r[0], "dr": round(r[1], 2), "cr": round(r[2], 2), "n": r[3]} for r in rows]

    def search_ledgers(self, cids, text, limit=20):
        t = "%" + "%".join(re.findall(r"\w+", text or "")) + "%"
        return [dict(r) for r in self.wh.q(f"SELECT id, name, parent, category FROM ledgers WHERE company_id IN {_in(cids)} "
                                           f"AND name LIKE ? ORDER BY name LIMIT ?", (t, limit))]

    # ------------------------------------------------------------ data-quality checks
    def checks(self, cids, today):
        return self.cached(("checks", tuple(cids), today), lambda: self._checks(cids, today))

    def _checks(self, cids, today):
        """Independent checks shown in the UI (and used by the test-suite)."""
        out = []
        unbal = self.wh.q1(f"SELECT COALESCE(SUM(unbalanced),0) FROM chk_month WHERE company_id IN {_in(cids)}")[0]
        out.append({"check": "Every voucher's debits = credits", "ok": unbal == 0, "detail": f"{unbal} unbalanced"})
        # opening + all lines (running total of the latest month) vs Tally's own closing balance
        # Tally's closing is for the year-end stored with it (tally_closing_date), so compare
        # with our opening + every line up to that same date (not the latest month).
        rows = self.wh.q(f"""SELECT l.name, l.tally_closing, l.opening + COALESCE((SELECT b.cum_dr - b.cum_cr FROM bal_month b
                   WHERE b.company_id=l.company_id AND b.ledger_id=l.id AND b.ym <= l.tally_closing_date / 100
                   ORDER BY b.ym DESC LIMIT 1), 0)
                   FROM ledgers l WHERE l.company_id IN {_in(cids)} AND l.tally_closing IS NOT NULL
                   AND l.tally_closing_date IS NOT NULL AND l.category NOT IN ('pl','sales','purchase','dexp','iexp','dinc','iinc')""")
        mism = [r[0] for r in rows if abs((r[1] or 0) - (r[2] or 0)) > 1]
        out.append({"check": "Ledger balances = Tally closing balances", "ok": not mism,
                    "detail": f"{len(rows) - len(mism)}/{len(rows)} ledgers match" + (f"; differ: {', '.join(mism[:5])}" if mism else "")})
        fut = self.wh.q(f"SELECT date, vtype, vno FROM vouchers WHERE company_id IN {_in(cids)} AND date>? AND cancelled=0 ORDER BY date",
                        (d2i(today),))
        out.append({"check": "No vouchers dated in the future", "ok": not fut,
                    "detail": "; ".join(f"{r[1]} {r[2]} dated {i2d(r[0]):%d-%b-%Y}" for r in fut[:5]) or "none"})
        unk = self.wh.q1(f"SELECT COUNT(*) FROM ledgers WHERE company_id IN {_in(cids)} AND category='unknown'")[0]
        out.append({"check": "Every ledger classified", "ok": unk == 0, "detail": f"{unk} unclassified"})
        return out
