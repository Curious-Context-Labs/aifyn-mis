# -*- coding: utf-8 -*-
"""
ratios.py - financial ratios from the Tally data in the warehouse
=================================================================
Three sets, each for the selected period and a comparison period:
1. Companies Act 2013, Schedule III (Division I) "Additional Regulatory
   Information" ratios, defined as in the ICAI Guidance Note on Schedule III,
   with the ">25% change needs an explanation" flag.
2. Banking / liquidity & bankability ratios (CMA style): current, quick, cash,
   TOL/TNW, debt/EBITDA, DSCR, ISCR, FACR, working-capital gap, MPBF (Tandon
   I & II, Nayak 20%), holding days, cash conversion cycle, net worth, TNW,
   adjusted TNW, gearing - with indicative bank comfort levels.
3. Other management ratios: margins, cost ratios, asset turnover, ROA, growth.

Balance-sheet figures are regrouped ledger by ledger by the SIGN of the
balance, the way Schedule III requires (a supplier with a debit balance is an
advance, an overdrawn bank account is a borrowing, ...); every regrouping is
listed so odd balances never distort a ratio silently. Stock comes from the
closing-stock store (manual > Tally > ledger) via mgmt.py; when it is not
known the affected ratios say so (or are not computed).
Everything is built from cached summaries (balances / _sum_by), so a request
stays fast for large companies.
"""
import datetime as dt, re
from collections import defaultdict

import analytics as A
from analytics import d2i, i2d, month_end, _in
import mgmt as M

INTANG_RE = re.compile(r"good\s*will|software|trade\s*mark|patent|intangible|copy\s*right|licen[cs]e|brand|website|erp\b", re.I)
TERM_RE = re.compile(r"\b(term|car|vehicle|auto|machinery|equipment|business|home|housing|property|mortgage|gold|working\s+capital)\s+loan|"
                     r"\bt\.?l\.?\b|\bemi\b|\bloan\s+against|\blap\b|\becl?gs\b|\bgecl\b|\bbank\b|\bfinance\b|\bfinserv|\bnbfc\b|"
                     r"\bhdfc\b|\bicici\b|\bsbi\b|\baxis\b|\bkotak\b|\bbajaj\b|\bidfc\b|\byes\s+bank|\bindusind\b|\btata\s+capital|"
                     r"\bmahindra\s+fin|\bcholamandalam|\bsidbi\b|\bcanara\b|\bunion\s+bank|\bbank\s+of\b|\bpnb\b|\bfederal\b|\brbl\b", re.I)
WCINT_RE = re.compile(r"\bc\.?\s*/?\s*c\b|\bo\.?\s*/?\s*d\b|cash\s+credit|over\s*draft|\bocc\b|\bwcdl\b", re.I)
INVINC_RE = re.compile(r"dividend|interest|\bfd\b|fixed\s+deposit|mutual\s+fund|\bmf\b|profit\s+on\s+(sale|redemption)\s+of\s+invest|"
                       r"capital\s+gain|gain\s+on\s+invest", re.I)
EMP_RE = re.compile(M.SAL_RE.pattern + r"|staff\s+welfare|\bp\.?f\.?\b|provident|\besic?\b|gratuity|employee|leave\s+encash|incentive", re.I)

PART_LABEL = {
    "fixed": "Fixed assets (tangible, as in Tally)", "intangible": "Intangible assets", "invest": "Investments",
    "deposits": "Deposits (non-current)", "loans_given": "Loans given (loan ledgers in debit)", "stock": "Inventory (closing stock)",
    "receivables": "Trade receivables", "cash_bank": "Cash & bank", "advances": "Loans & advances (asset)",
    "supplier_adv": "Advances to suppliers (creditors in debit)", "tax_asset": "Taxes recoverable (duties & taxes in debit)",
    "other_ca": "Other current assets", "misc_asset": "Misc. expenses (asset)",
    "capital": "Capital", "reserves": "Reserves & surplus (P&L A/c)", "term_debt": "Term loans (secured / from banks & NBFCs)",
    "unsecured_loans": "Unsecured loans (others)", "wc_bank": "Bank borrowings - CC / OD (incl. overdrawn banks)",
    "payables": "Trade payables", "customer_adv": "Advances from customers (debtors in credit)",
    "tax_liab": "Duties & taxes payable", "other_cl": "Other current liabilities & provisions", "suspense": "Suspense / branch",
}
PL_LABEL = {
    "rev": "Revenue from operations", "cogs": "Cost of goods sold", "purch": "Purchases", "gp": "Gross profit",
    "ebitda": "EBITDA", "np": "Net profit (after tax as booked)", "int": "Interest (finance cost)", "int_wc": "Interest on CC / OD",
    "int_tl": "Interest on term & other loans", "dep": "Depreciation & amortisation", "tax": "Income tax (as booked)",
    "ebit": "EBIT (PBT + interest)", "emp": "Employee costs", "opex": "Operating overheads", "invinc": "Income from investments",
    "principal": "Principal repaid - term loans", "principal_all": "Principal repaid - all loans", "stock_chg": "Change in stock",
    "dexp": "Direct expenses", "ebitda_ann": "EBITDA (annualised)", "rev_ann": "Annual turnover (annualised revenue)",
}
AGG_LABEL = {
    "CA": "Current assets", "CL": "Current liabilities", "OCL": "Current liabilities other than bank borrowings",
    "NW": "Net worth (capital + reserves)", "TNW": "Tangible net worth", "ATNW": "Adjusted TNW", "DEBT": "Total debt",
    "TOL": "Total outside liabilities", "TA": "Total assets", "CE": "Capital employed (TNW + total debt)",
    "WC": "Working capital (CA - CL)", "NWCX": "Operating working capital (excl. cash & bank borrowings)",
    "QA": "Quick assets (CA - inventory)",
}
SUM_OF = {
    "CA": ["stock", "receivables", "cash_bank", "advances", "supplier_adv", "tax_asset", "other_ca"],
    "CL": ["wc_bank", "payables", "customer_adv", "tax_liab", "other_cl"],
    "OCL": ["payables", "customer_adv", "tax_liab", "other_cl"],
    "NW": ["capital", "reserves"],
    "DEBT": ["term_debt", "unsecured_loans", "wc_bank"],
    "TOL": ["term_debt", "unsecured_loans", "wc_bank", "payables", "customer_adv", "tax_liab", "other_cl", "suspense"],
    "TA": ["fixed", "intangible", "invest", "deposits", "loans_given", "stock", "receivables", "cash_bank", "advances",
           "supplier_adv", "tax_asset", "other_ca", "misc_asset"],
    "QA": ["receivables", "cash_bank", "advances", "supplier_adv", "tax_asset", "other_ca"],
}
NEG_OF = {"TNW": (["capital", "reserves"], ["intangible", "misc_asset"]),
          "ATNW": (["capital", "reserves"], ["intangible", "misc_asset", "invest"]),
          "CE": (["capital", "reserves", "term_debt", "unsecured_loans", "wc_bank"], ["intangible", "misc_asset"]),
          "WC": (SUM_OF["CA"], SUM_OF["CL"]),
          "NWCX": (["stock", "receivables", "advances", "supplier_adv", "tax_asset", "other_ca"], ["payables", "customer_adv", "tax_liab", "other_cl"])}


def co_short(name):
    """same as qa3.co_short: 'ACME TRADING PRIVATE LIMITED' -> 'Acme Trading'."""
    n = re.sub(r"\s*-\s*\(from.*$", "", str(name or ""), flags=re.I).strip()
    n = re.sub(r"\b(PRIVATE|PVT\.?)\s+(LIMITED|LTD\.?)$|\b(LIMITED|LTD\.?|LLP)$", "", n, flags=re.I).strip(" .,-")
    return " ".join(w[:1] + w[1:].lower() if w.isupper() and len(w) > 3 else w for w in n.split()) or str(name or "")


def loan_kind(l):
    nm, gp, pg = l.get("name") or "", l.get("parent") or "", (l.get("primary_group") or "").lower()
    if re.search(r"\bunsecured\b", gp, re.I) or pg.startswith("unsecured"):
        return "term" if TERM_RE.search(nm) else "unsecured"
    if re.search(r"\bsecured\b", gp, re.I) or pg.startswith("secured"):
        return "term"
    return "term" if TERM_RE.search(nm) else "unsecured"


def _r(x, n=2):
    return None if x is None else round(x, n) + 0.0


class Ratios:
    def __init__(self, mg):
        self.mg, self.an, self.wh = mg, mg.an, mg.wh

    # ------------------------------------------------------------ balance sheet, regrouped by sign
    def bs_parts(self, cids, d):
        def calc():
            by, plsum, sadj, _note, syn = self.mg._bs_one(cids, d)
            L = self.an.ledgers(cids)
            parts = defaultdict(float)
            led = defaultdict(list)
            regroup = defaultdict(lambda: [0, 0.0, []])   # reason -> [count, amount, top ledgers]

            def put(part, lid, v, why=None):
                if abs(v) < 0.5:
                    return
                parts[part] += v
                l = L.get(lid) or {}
                name = l.get("name") or ("Closing stock" if lid < 0 else "?")
                cid = l.get("company_id") if l else syn.get(lid, {}).get("company_id")
                led[part].append({"id": lid if lid > 0 else None, "name": name, "amount": round(v, 2), "company_id": cid})
                if why:
                    g = regroup[why]
                    g[0] += 1; g[1] += v; g[2].append({"id": lid if lid > 0 else None, "name": name, "amount": round(v, 2), "company_id": cid})

            for cat, rows in by.items():
                for lid, b in rows.items():
                    l = L.get(lid, {})
                    if cat == "capital":
                        put("capital", lid, -b)
                    elif cat == "loans":
                        if b > 0.5:
                            put("loans_given", lid, b, "Loan (liability) ledgers with a debit balance - shown as loans given (asset)")
                        else:
                            put("term_debt" if loan_kind(l) == "term" else "unsecured_loans", lid, -b)
                    elif cat == "od":
                        if b > 0.5:
                            put("cash_bank", lid, b, "CC / OD accounts in debit - shown as bank balance")
                        else:
                            put("wc_bank", lid, -b)
                    elif cat == "bank":
                        if b < -0.5:
                            put("wc_bank", lid, -b, "Bank accounts overdrawn (credit balance) - shown as bank borrowing")
                        else:
                            put("cash_bank", lid, b)
                    elif cat == "cash":
                        put("cash_bank", lid, b, "Cash ledgers with a credit (negative) balance - left in cash, please check" if b < -0.5 else None)
                    elif cat == "debtors":
                        if b < -0.5:
                            put("customer_adv", lid, -b, "Customers with a credit balance - shown as advances from customers")
                        else:
                            put("receivables", lid, b)
                    elif cat == "creditors":
                        if b > 0.5:
                            put("supplier_adv", lid, b, "Suppliers with a debit balance - shown as advances to suppliers")
                        else:
                            put("payables", lid, -b)
                    elif cat == "tax":
                        if b > 0.5:
                            put("tax_asset", lid, b)
                        else:
                            put("tax_liab", lid, -b)
                    elif cat == "cur_liab":
                        if b > 0.5:
                            put("other_ca", lid, b, "Current-liability ledgers with a debit balance - shown as other current assets")
                        else:
                            put("other_cl", lid, -b)
                    elif cat == "cur_assets":
                        if b < -0.5:
                            put("other_cl", lid, -b, "Current-asset ledgers with a credit balance - shown as other current liabilities")
                        else:
                            put("other_ca", lid, b)
                    elif cat == "adv":
                        if b < -0.5:
                            put("other_cl", lid, -b, "Loans & advances (asset) ledgers with a credit balance - shown as other current liabilities")
                        else:
                            put("advances", lid, b)
                    elif cat == "deposits":
                        if b < -0.5:
                            put("other_cl", lid, -b, "Deposit (asset) ledgers with a credit balance - shown as other liabilities")
                        else:
                            put("deposits", lid, b)
                    elif cat == "stock":
                        put("stock", lid, b, "Stock with a negative value - please check" if b < -0.5 else None)
                    elif cat == "fixed":
                        nm = (l.get("name") or "") + " " + (l.get("parent") or "")
                        put("intangible" if INTANG_RE.search(nm) else "fixed", lid, b,
                            "Fixed-asset ledgers with a credit balance - left in fixed assets (reduce the block), please check" if b < -0.5 else None)
                    elif cat == "invest":
                        put("invest", lid, b, "Investments with a credit balance - left in investments, please check" if b < -0.5 else None)
                    elif cat == "misc_asset":
                        put("misc_asset", lid, b)
                    else:   # suspense / branch / anything unclassified
                        put("suspense", lid, -b, "Suspense / branch balances - counted as outside liabilities" if abs(b) >= 0.5 else None)
            parts["reserves"] = -(plsum - sadj)
            led["reserves"] = [{"id": None, "name": "Profit & Loss A/c (opening + income and expense ledgers to date"
                                + (", after closing stock)" if sadj else ")"), "amount": round(parts["reserves"], 2)}]
            for k in led:
                led[k].sort(key=lambda x: -abs(x["amount"]))
            ta = sum(parts[k] for k in SUM_OF["TA"])
            tl = sum(parts[k] for k in SUM_OF["NW"] + SUM_OF["TOL"])
            # stock status per company at d
            st = []
            for c in cids:
                pts = self.mg.stock_points(c)
                if d in pts:
                    st.append({"company_id": c, "status": "known", "source": self.mg.stock_source(c, d), "value": pts[d]})
                elif pts or self.mg.has_stock_ledger(c):
                    st.append({"company_id": c, "status": "book", "source": None, "value": None})
                else:
                    st.append({"company_id": c, "status": "none", "source": None, "value": None})
            return {"date": d.isoformat(), "parts": {k: round(v, 2) for k, v in parts.items()},
                    "ledgers": {k: v[:30] for k, v in led.items()}, "counts": {k: len(v) for k, v in led.items()},
                    "regroup": [{"reason": k, "count": v[0], "amount": round(v[1], 2), "top": sorted(v[2], key=lambda x: -abs(x["amount"]))[:8]}
                                for k, v in sorted(regroup.items(), key=lambda kv: -abs(kv[1][1]))],
                    "difference": round(ta - tl, 2), "stock": st,
                    "stock_ok": all(x["status"] == "known" for x in st),
                    "stock_none": all(x["status"] == "none" for x in st)}
        return self.an.cached(("r_bs", tuple(cids), d), calc)

    # ------------------------------------------------------------ period flows
    def principal_repaid(self, cids, d1, d2):
        """Principal repaid on loan ledgers in [d1, d2] = debits to the loan ledger
        less interest that was credited to the same loan ledger (EMI booked as
        'Dr Interest / Cr Loan' then 'Dr Loan / Cr Bank')."""
        def calc():
            L = self.an.ledgers(cids)
            loans = {lid: l for lid, l in L.items() if l["category"] == "loans"}
            if not loans:
                return {"term": 0.0, "all": 0.0, "ledgers": [], "term_ledgers": 0, "new_term": 0.0, "notes": []}
            s = self.an._sum_by(cids, d1, d2)
            ints = [lid for lid, l in L.items() if M.addback_kind(l) == "interest"]
            credited = defaultdict(float)
            if ints:
                ids = ",".join(map(str, loans))
                for lid, v in self.wh.q(
                        f"SELECT e1.ledger_id, SUM(MIN(-e1.amt, e2.amt)) FROM entries e1 JOIN entries e2 "
                        f"ON e2.company_id=e1.company_id AND e2.master_id=e1.master_id "
                        f"WHERE e1.company_id IN {_in(cids)} AND e1.ledger_id IN ({ids}) AND e1.amt<0 AND e1.date BETWEEN ? AND ? "
                        f"AND e2.ledger_id IN ({','.join(map(str, ints))}) AND e2.amt>0 GROUP BY e1.ledger_id", (d2i(d1), d2i(d2))):
                    credited[lid] += v or 0
            out, term, allp, newt, notes = [], 0.0, 0.0, 0.0, []
            b0 = self.an.balances(cids, d1 - dt.timedelta(days=1))
            b1 = self.an.balances(cids, d2)
            for lid, l in loans.items():
                dr, cr, n = s.get(lid, (0.0, 0.0, 0))
                ic = credited.get(lid, 0.0)
                gross = max(0.0, dr - ic)
                fresh = max(0.0, cr - ic)            # new money drawn on this ledger in the period
                opening = -b0.get(lid, 0.0)           # outstanding (credit) at the start
                closing = -b1.get(lid, 0.0)
                if opening < -0.5 or (opening <= 0.5 and closing < -0.5):
                    continue                          # a loan GIVEN (debit balance): money paid out is lending, not repayment
                kind = loan_kind(l)
                basis = "repayments"
                p = gross
                if fresh > 0.5 and opening > 0.5:
                    # an existing loan that was also re-drawn / topped up / taken over: count only the net reduction,
                    # so drawals that were simply paid back do not inflate debt service
                    p = max(0.0, gross - fresh)
                    basis = "net reduction (loan re-drawn or topped up in the period)"
                if kind == "term":
                    newt += fresh if opening <= 0.5 else 0.0
                if p < 0.5:
                    continue
                if opening > 0.5 and closing < 0.5 and kind == "term":
                    notes.append(f"{l['name']} was closed in the period - its {inr(p)} repaid may include pre-closure or a take-over; "
                                 "exclude that part from DSCR if the loan was refinanced.")
                allp += p
                if kind == "term":
                    term += p
                out.append({"id": lid, "name": l["name"], "amount": round(p, 2), "company_id": l["company_id"], "kind": kind,
                            "interest_credited": round(ic, 2), "basis": basis})
            out.sort(key=lambda x: -x["amount"])
            return {"term": round(term, 2), "all": round(allp, 2), "ledgers": out[:30], "notes": notes[:6],
                    "term_ledgers": sum(1 for l in loans.values() if loan_kind(l) == "term"), "new_term": round(newt, 2)}
        return self.an.cached(("r_princ", tuple(cids), d1, d2), calc)

    def flows(self, cids, d1, d2):
        def calc():
            pl = self.mg.pl(cids, d1, d2)
            L = self.an.ledgers(cids)
            s = self.an._sum_by(cids, d1, d2)
            led = defaultdict(list)
            emp = invinc = 0.0
            for lid, (dr, cr, n) in s.items():
                l = L.get(lid)
                if not l:
                    continue
                v = dr - cr
                if abs(v) < 0.5:
                    continue
                row = {"id": lid, "name": l["name"], "amount": round(v, 2), "company_id": l["company_id"]}
                c = l["category"]
                if c == "sales":
                    led["rev"].append(dict(row, amount=round(-v, 2)))
                elif c == "purchase":
                    led["purch"].append(row); led["cogs"].append(row)
                elif c == "dexp":
                    led["dexp"].append(row); led["cogs"].append(row)
                if c in ("dexp", "iexp") and EMP_RE.search((l["name"] or "") + " " + (l["parent"] or "")) and not M.addback_kind(l):
                    emp += v; led["emp"].append(row)
                if c == "iexp" and not M.addback_kind(l):
                    led["opex"].append(row)
                if c == "iinc" and INVINC_RE.search((l["name"] or "") + " " + (l["parent"] or "")):
                    invinc += -v; led["invinc"].append(dict(row, amount=round(-v, 2)))
            ad = pl["addbacks"]
            int_wc = sum(x["amount"] for x in ad["interest"] if WCINT_RE.search(x["name"]))
            led["int"] = ad["interest"]; led["dep"] = ad["depreciation"]; led["tax"] = ad["tax"]
            led["int_wc"] = [x for x in ad["interest"] if WCINT_RE.search(x["name"])]
            led["int_tl"] = [x for x in ad["interest"] if not WCINT_RE.search(x["name"])]
            pr = self.principal_repaid(cids, d1, d2)
            led["principal"] = [x for x in pr["ledgers"] if x["kind"] == "term"]
            led["principal_all"] = pr["ledgers"]
            st = pl["stock"]
            sc = st["change"] if pl["gp_adjusted"] else 0.0
            cogs = pl["purchases"] + pl["direct_expenses"] - sc
            opex = pl["indirect_expenses"] - pl["interest"] - pl["depreciation"] - pl["tax"]
            for k in led:
                led[k] = sorted(led[k], key=lambda x: -abs(x["amount"]))[:30]
            f = {"rev": pl["revenue"], "purch": pl["purchases"], "dexp": pl["direct_expenses"], "cogs": cogs, "gp": pl["gross_profit"],
                 "ebitda": pl["ebitda"], "np": pl["net_profit"], "int": pl["interest"], "int_wc": int_wc, "int_tl": pl["interest"] - int_wc,
                 "dep": pl["depreciation"], "tax": pl["tax"], "ebit": pl["ebitda"] - pl["depreciation"], "emp": emp, "opex": opex,
                 "invinc": invinc, "principal": pr["term"], "principal_all": pr["all"], "stock_chg": sc}
            days = (d2 - d1).days + 1
            return {"from": d1.isoformat(), "to": d2.isoformat(), "days": days, "f": {k: round(v, 2) + 0.0 for k, v in f.items()},
                    "ledgers": dict(led), "pl_stock_ok": pl["gp_adjusted"], "term_ledgers": pr["term_ledgers"], "new_term": pr["new_term"],
                    "loan_notes": pr["notes"],
                    "stock": st}
        return self.an.cached(("r_flows", tuple(cids), d1, d2), calc)

    # ------------------------------------------------------------ do the books cover a period?
    def coverage(self, cids, d1, d2):
        """Per company: are there books in Tally for the opening date (d1-1), the closing
        date d2 and the flows of [d1, d2]? Books exist from 'books_from' (opening balances
        sit at books_from-1); entries exist from the first voucher date."""
        def calc():
            cos = {c["id"]: c for c in self.wh.companies()}
            out = []
            for c in cids:
                co = cos.get(c) or {}
                bf = i2d(co["books_from"]) if co.get("books_from") else None
                r = self.wh.q1("SELECT MIN(d), MAX(d) FROM sum_day WHERE company_id=?", (c,))
                fe = i2d(r[0]) if r and r[0] else None
                start = bf or fe
                if start is None:
                    out.append({"company_id": c, "name": co_short(co.get("short") or co.get("name") or str(c)), "from": None,
                                "open": False, "close": False, "flows": "none"})
                    continue
                # vouchers loaded from an earlier year than Tally's 'books from' (split company) count as books
                if fe and fe < start:
                    start = fe
                flows = "full" if d1 >= start else ("partial" if d2 >= start else "none")
                out.append({"company_id": c, "name": co_short(co.get("short") or co.get("name") or str(c)), "from": start.isoformat(),
                            "last": i2d(r[1]).isoformat() if r and r[1] else None,
                            "open": d1 - dt.timedelta(days=1) >= start - dt.timedelta(days=1), "close": d2 >= start - dt.timedelta(days=1),
                            "flows": flows})
            return out
        return self.an.cached(("r_cov", tuple(cids), d1, d2), calc)

    # ------------------------------------------------------------ one period's figures
    def figures(self, cids, d1, d2):
        o = self.bs_parts(cids, d1 - dt.timedelta(days=1))
        c = self.bs_parts(cids, d2)
        fl = self.flows(cids, d1, d2)
        V = {}

        def agg(p, k):
            if k in NEG_OF:
                a, b = NEG_OF[k]
                return sum(p.get(x, 0) for x in a) - sum(p.get(x, 0) for x in b)
            if k in SUM_OF:
                return sum(p.get(x, 0) for x in SUM_OF[k])
            return p.get(k, 0.0)
        keys = set(PART_LABEL) | set(AGG_LABEL)
        for k in keys:
            V["c." + k] = round(agg(c["parts"], k), 2)
            V["o." + k] = round(agg(o["parts"], k), 2)
            V["a." + k] = round((V["c." + k] + V["o." + k]) / 2, 2)
        for k, v in fl["f"].items():
            V[k] = v
        V["days"] = fl["days"]
        V["ann"] = 365.0 / fl["days"]
        V["rev_ann"] = round(fl["f"]["rev"] * V["ann"], 2)
        V["ebitda_ann"] = round(fl["f"]["ebitda"] * V["ann"], 2)
        return {"open": o, "close": c, "flows": fl, "v": V, "cover": self.coverage(cids, d1, d2), "d1": d1, "d2": d2}

    # ------------------------------------------------------------ the ratio sheet
    def sheet(self, cids, cur, cmp_, labels=("Current", "Comparison")):
        def calc():
            F1, F0 = self.figures(cids, *cur), self.figures(cids, *cmp_)
            pre = _shift_back(cur, cmp_)
            per = {"cur": cur, "cmp": cmp_, "pre": pre}
            Fpre = self.figures(cids, *pre) if pre else None
            fig = lambda tag, sub: self.figures(sub, *per[tag])
            out = []
            for spec in SPECS:
                out.append(evaluate(spec, F1, F0, fig, Fpre))
            notes = []
            for tag, F in (("cur", F1), ("cmp", F0)):
                for side in ("open", "close"):
                    b = F[side]
                    if abs(b["difference"]) >= 1:
                        notes.append({"kind": "difference", "when": tag, "date": b["date"], "amount": b["difference"]})
            return {"cur": {"from": cur[0].isoformat(), "to": cur[1].isoformat(), "label": labels[0], "days": F1["v"]["days"]},
                    "cmp": {"from": cmp_[0].isoformat(), "to": cmp_[1].isoformat(), "label": labels[1], "days": F0["v"]["days"]},
                    "ratios": out,
                    "parts": parts_payload(F1, F0),
                    "regroup": {"cur": F1["close"]["regroup"], "cmp": F0["close"]["regroup"]},
                    "stock": {"cur_close": F1["close"]["stock"], "cur_open": F1["open"]["stock"], "cmp_close": F0["close"]["stock"],
                              "cmp_open": F0["open"]["stock"], "pl_cur": F1["flows"]["pl_stock_ok"], "pl_cmp": F0["flows"]["pl_stock_ok"]},
                    "difference": {"cur": F1["close"]["difference"], "cmp": F0["close"]["difference"]},
                    "term_ledgers": F1["flows"]["term_ledgers"],
                    "annualised": F1["v"]["days"] < 360 or F0["v"]["days"] < 360,
                    "notes": notes}
        return self.an.cached(("r_sheet", tuple(cids), cur, cmp_, labels), calc)


# ---------------------------------------------------------------- ratio specs
# A term is (label, key, sign). Keys: c.X closing, o.X opening, a.X average (X = part
# or aggregate), or a flow key (rev, np, ...). "ann": the numerator is a flow over a
# part-year period and is annualised (x 365 / days). "days": multiply by the period's days.
def T(k, s=1, label=None):
    return (label, k, s)


def lab(k):
    p = k.split(".", 1)
    if len(p) == 2:
        base = PART_LABEL.get(p[1]) or AGG_LABEL.get(p[1]) or p[1]
        return base + {"c": "", "o": " (opening)", "a": " (average)"}[p[0]]
    return PL_LABEL.get(k, k)


GE = lambda g, a: ("ge", g, a)
LE = lambda g, a: ("le", g, a)

SPECS = [
    # --- Schedule III -----------------------------------------------------
    dict(key="s3_current", sec="sch3", name="Current ratio", unit="x", num=[T("c.CA")], den=[T("c.CL")],
         formula="Current assets ÷ Current liabilities", bs_stock=True,
         about="Short-term liquidity: how many times current assets cover current liabilities."),
    dict(key="s3_de", sec="sch3", name="Debt-equity ratio", unit="x", pos_den=True, num=[T("c.DEBT")], den=[T("c.NW")],
         formula="Total debt (long-term + short-term borrowings) ÷ Shareholders' equity (capital + reserves)", bs_stock=True,
         about="How much of the business is funded by borrowings for every rupee of owners' money."),
    dict(key="s3_dscr", sec="sch3", name="Debt service coverage ratio", unit="x",
         num=[T("np"), T("dep"), T("int")], den=[T("int"), T("principal_all")], pl_stock=True, need_principal="all",
         formula="(Net profit after tax + depreciation & amortisation + interest) ÷ (Interest + principal repaid on borrowings)",
         about="Earnings available for debt service against interest and principal falling due in the period."),
    dict(key="s3_roe", sec="sch3", name="Return on equity", unit="%", num=[T("np")], den=[T("a.NW")], ann=True, pl_stock=True, bs_stock=True,
         pos_den=True, formula="Net profit after tax ÷ Average shareholders' equity × 100",
         about="Profit earned on the owners' funds."),
    dict(key="s3_inv", sec="sch3", name="Inventory turnover ratio", unit="x", num=[T("cogs")], den=[T("a.stock")], ann=True,
         needs_stock=True, pos_den=True, formula="Cost of goods sold ÷ Average inventory",
         about="How many times stock is sold and replaced in a year."),
    dict(key="s3_rec", sec="sch3", name="Trade receivables turnover ratio", unit="x", num=[T("rev")], den=[T("a.receivables")], ann=True,
         pos_den=True, formula="Net credit sales ÷ Average trade receivables (all sales treated as credit sales)",
         about="How many times receivables are collected in a year."),
    dict(key="s3_pay", sec="sch3", name="Trade payables turnover ratio", unit="x", num=[T("purch")], den=[T("a.payables")], ann=True,
         pos_den=True, formula="Net credit purchases ÷ Average trade payables (all purchases treated as credit purchases)",
         about="How many times suppliers are paid in a year."),
    dict(key="s3_nct", sec="sch3", name="Net capital turnover ratio", unit="x", num=[T("rev")], den=[T("a.WC")], ann=True, bs_stock=True,
         pos_den=True, formula="Net sales ÷ Average working capital (current assets − current liabilities)",
         about="Sales generated per rupee of working capital."),
    dict(key="s3_npr", sec="sch3", name="Net profit ratio", unit="%", num=[T("np")], den=[T("rev")], pl_stock=True,
         formula="Net profit after tax ÷ Net sales × 100", about="Profit left from every ₹100 of sales."),
    dict(key="s3_roce", sec="sch3", name="Return on capital employed", unit="%", num=[T("ebit")], den=[T("c.CE")], ann=True,
         pl_stock=True, bs_stock=True, pos_den=True,
         formula="EBIT (profit before interest and tax) ÷ Capital employed (tangible net worth + total debt) × 100",
         about="Operating return on all long-term and borrowed funds used."),
    dict(key="s3_roi", sec="sch3", name="Return on investment", unit="%", num=[T("invinc")], den=[T("a.invest")], ann=True, pos_den=True,
         formula="Income from investments (interest, dividend, gains) ÷ Average investments × 100",
         about="Return earned on investments held."),
    # --- Banking ------------------------------------------------------------
    dict(key="b_current", sec="bank", name="Current ratio", unit="x", num=[T("c.CA")], den=[T("c.CL")], bs_stock=True, light=GE(1.33, 1.0),
         bench="≥ 1.33 (Tandon II); 1.00–1.33 watch", formula="Current assets ÷ Current liabilities (incl. CC/OD)",
         about="Banks expect at least 1.33 so a quarter of current assets is funded long-term."),
    dict(key="b_quick", sec="bank", name="Quick ratio", unit="x", num=[T("c.QA")], den=[T("c.CL")], light=GE(1.0, 0.75),
         bench="≥ 1.00; 0.75–1.00 watch", formula="(Current assets − inventory) ÷ Current liabilities",
         about="Liquidity without relying on selling stock."),
    dict(key="b_cash", sec="bank", name="Cash ratio", unit="x", num=[T("c.cash_bank")], den=[T("c.CL")], light=GE(0.2, 0.1),
         bench="≥ 0.20 comfortable (indicative)", formula="Cash & bank ÷ Current liabilities", about="Immediate cash cover for current liabilities."),
    dict(key="b_toltnw", neg_red=True, sec="bank", name="TOL / TNW", unit="x", num=[T("c.TOL")], den=[T("c.TNW")], bs_stock=True, light=LE(3.0, 4.0),
         pos_den=True, bench="≤ 3.0; 3–4 watch; > 4 stretched", formula="Total outside liabilities ÷ Tangible net worth",
         about="Outsiders' money in the business for every rupee of the owners' tangible worth."),
    dict(key="b_debt_ebitda", neg_red=True, sec="bank", name="Debt / EBITDA", unit="x", num=[T("c.DEBT")], den=[T("ebitda_ann")], pl_stock=True,
         light=LE(3.0, 4.5), pos_den=True, bench="≤ 3.0; 3–4.5 watch", formula="Total debt ÷ EBITDA (annualised)",
         about="Years of operating earnings needed to repay all debt."),
    dict(key="b_dscr", sec="bank", name="DSCR (term loans)", unit="x", num=[T("np"), T("dep"), T("int_tl")], den=[T("int_tl"), T("principal")],
         pl_stock=True, light=GE(1.5, 1.2), need_principal="term", bench="≥ 1.50 average; 1.20–1.50 watch; < 1.20 weak",
         formula="(PAT + depreciation + interest on term loans) ÷ (interest on term loans + principal instalments repaid)",
         about="Cover for term-loan instalments from the year's cash earnings."),
    dict(key="b_iscr", sec="bank", name="Interest coverage (ISCR)", unit="x", num=[T("ebitda")], den=[T("int")], pl_stock=True,
         light=GE(2.0, 1.5), pos_den=True, bench="≥ 2.0; 1.5–2.0 watch", formula="EBITDA ÷ Interest",
         about="How many times operating earnings cover the interest bill."),
    dict(key="b_facr", sec="bank", name="Fixed asset coverage (FACR)", unit="x", num=[T("c.fixed")], den=[T("c.term_debt")],
         light=GE(1.5, 1.25), pos_den=True, bench="≥ 1.50; 1.25–1.50 watch", formula="Net tangible fixed assets (as in Tally) ÷ Term loans outstanding",
         about="Security cover of fixed assets for term debt (book values; no revaluation)."),
    dict(key="b_wcgap", sec="bank", name="Working capital gap", unit="₹", num=[T("c.CA"), T("c.OCL", -1)], den=None, bs_stock=True,
         formula="Current assets − current liabilities other than bank borrowings", about="The part of current assets that needs bank finance or own long-term funds."),
    dict(key="b_mpbf1", sec="bank", name="MPBF – Tandon method I", unit="₹", num=[T("c.CA", 0.75), T("c.OCL", -0.75)], den=None, bs_stock=True,
         formula="75% × working capital gap", about="Maximum bank finance when the borrower brings 25% of the gap."),
    dict(key="b_mpbf2", sec="bank", name="MPBF – Tandon method II", unit="₹", num=[T("c.CA", 0.75), T("c.OCL", -1)], den=None, bs_stock=True,
         light="mpbf", formula="75% × current assets − current liabilities other than bank borrowings",
         about="Maximum bank finance when the borrower funds 25% of current assets long-term. Compared with CC/OD actually drawn."),
    dict(key="b_nayak", sec="bank", name="Turnover method (Nayak) – 20% of turnover", unit="₹", num=[T("rev_ann", 0.20)], den=None,
         formula="20% of annual turnover (25% working capital need less 5% margin)", light="nayak",
         about="Simple limit used for MSME working-capital up to ₹5 crore; compared with CC/OD drawn."),
    dict(key="b_nwc", sec="bank", name="Net working capital", unit="₹", num=[T("c.CA"), T("c.CL", -1)], den=None, bs_stock=True, light="pos",
         formula="Current assets − current liabilities", about="Long-term funds supporting current assets; negative means short-term funds are financing long-term uses."),
    dict(key="b_stockdays", sec="bank", name="Inventory holding", unit="days", num=[T("a.stock")], den=[T("cogs")], days=True, needs_stock=True,
         light=LE(90, 150), pos_den=True, bench="≤ 90 days; 90–150 watch (industry dependent)", formula="Average inventory ÷ COGS × days in period",
         about="Days of stock held."),
    dict(key="b_debtdays", sec="bank", name="Receivables holding", unit="days", num=[T("a.receivables")], den=[T("rev")], days=True,
         light=LE(90, 150), pos_den=True, bench="≤ 90 days; 90–150 watch (industry dependent)", formula="Average trade receivables ÷ Sales × days in period",
         about="Days of sales outstanding with customers."),
    dict(key="b_creddays", sec="bank", name="Payables holding", unit="days", num=[T("a.payables")], den=[T("purch")], days=True,
         light=LE(90, 150), pos_den=True, bench="≤ 90 days; > 150 looks stretched", formula="Average trade payables ÷ Purchases × days in period",
         about="Days of purchases owed to suppliers."),
    dict(key="b_ccc", sec="bank", name="Cash conversion cycle", unit="days", combo=["b_stockdays", "b_debtdays", "-b_creddays"], needs_stock=True,
         formula="Inventory days + receivable days − payable days", about="Days between paying suppliers and collecting from customers."),
    dict(key="b_nw", sec="bank", name="Net worth", unit="₹", num=[T("c.NW")], den=None, bs_stock=True, light="pos",
         formula="Capital + reserves & surplus (P&L A/c)", about="Owners' funds in the books."),
    dict(key="b_tnw", sec="bank", name="Tangible net worth", unit="₹", num=[T("c.NW"), T("c.intangible", -1), T("c.misc_asset", -1)], den=None,
         bs_stock=True, light="pos", formula="Net worth − intangible assets − misc. expenses (asset)", about="Net worth without assets that have no realisable value."),
    dict(key="b_atnw", sec="bank", name="Adjusted TNW", unit="₹", num=[T("c.TNW"), T("c.invest", -1)], den=None, bs_stock=True, light="pos",
         formula="TNW − investments (all investments treated as in group / associate concerns)",
         about="TNW less funds parked outside the business; adjust if investments are marketable."),
    dict(key="b_gearing", neg_red=True, sec="bank", name="Gearing (debt / TNW)", unit="x", num=[T("c.DEBT")], den=[T("c.TNW")], bs_stock=True,
         light=LE(2.0, 3.0), pos_den=True, bench="≤ 2.0; 2–3 watch", formula="Total debt ÷ Tangible net worth",
         about="Borrowings for every rupee of tangible owners' funds."),
    # --- Other management ratios ---------------------------------------------
    dict(key="m_gp", sec="mgmt", name="Gross profit margin", unit="%", num=[T("gp")], den=[T("rev")], pl_stock=True,
         formula="Gross profit ÷ Revenue × 100", about="Margin after purchases, direct expenses and change in stock."),
    dict(key="m_ebitda", sec="mgmt", name="EBITDA margin", unit="%", num=[T("ebitda")], den=[T("rev")], pl_stock=True,
         formula="EBITDA ÷ Revenue × 100", about="Operating margin before interest, depreciation and tax."),
    dict(key="m_np", sec="mgmt", name="Net profit margin", unit="%", num=[T("np")], den=[T("rev")], pl_stock=True,
         formula="Net profit ÷ Revenue × 100", about="Bottom-line margin."),
    dict(key="m_opex", sec="mgmt", name="Overheads % of sales", unit="%", num=[T("opex")], den=[T("rev")],
         formula="Indirect expenses excl. interest, depreciation & tax ÷ Revenue × 100", about="Running costs relative to sales."),
    dict(key="m_emp", sec="mgmt", name="Employee cost % of sales", unit="%", num=[T("emp")], den=[T("rev")],
         formula="Salaries, wages, bonus, PF/ESI, staff welfare ÷ Revenue × 100 (ledgers picked by name / group)", about="People cost relative to sales."),
    dict(key="m_fin", sec="mgmt", name="Finance cost % of sales", unit="%", num=[T("int")], den=[T("rev")],
         formula="Interest ÷ Revenue × 100", about="Interest burden relative to sales."),
    dict(key="m_at", sec="mgmt", name="Asset turnover", unit="x", num=[T("rev")], den=[T("a.TA")], ann=True, pos_den=True,
         formula="Revenue (annualised) ÷ Average total assets", about="Sales generated per rupee of assets."),
    dict(key="m_roa", sec="mgmt", name="Return on assets", unit="%", num=[T("np")], den=[T("a.TA")], ann=True, pl_stock=True, pos_den=True,
         formula="Net profit (annualised) ÷ Average total assets × 100", about="Profit per rupee of assets."),
    dict(key="m_g_rev", sec="mgmt", name="Sales growth", unit="%", growth="rev", formula="(Revenue − comparison revenue) ÷ comparison revenue × 100",
         about="Growth in revenue against the comparison period."),
    dict(key="m_g_ebitda", sec="mgmt", name="EBITDA growth", unit="%", growth="ebitda", pl_stock=True,
         formula="(EBITDA − comparison EBITDA) ÷ |comparison EBITDA| × 100", about="Growth in operating earnings."),
    dict(key="m_g_np", sec="mgmt", name="Net profit growth", unit="%", growth="np", pl_stock=True,
         formula="(Net profit − comparison net profit) ÷ |comparison net profit| × 100", about="Growth in bottom line."),
    dict(key="m_wcdays", sec="mgmt", name="Working capital days", unit="days", num=[T("a.NWCX")], den=[T("rev")], days=True, pos_den=True,
         bs_stock=True, formula="Average operating working capital (stock + receivables + other current assets − trade & other current "
                                "liabilities, excl. cash and bank borrowings) ÷ Revenue × days",
         about="Days of sales locked in working capital."),
]
SPEC = {s["key"]: s for s in SPECS}
SECTIONS = [("sch3", "Companies Act – Schedule III ratios"), ("bank", "Banking – liquidity & bankability"), ("mgmt", "Other management ratios")]


def _val(spec, F, results=None):
    """-> (value, num, den, terms, na_reason)"""
    V = F["v"]
    if spec.get("growth"):
        return None, None, None, [], None
    if spec.get("combo"):
        tot, terms = 0.0, []
        for k in spec["combo"]:
            sg = -1 if k.startswith("-") else 1
            r = (results or {}).get(k.lstrip("-"))
            if not r or r.get("v") is None:
                return None, None, None, [], "needs the holding-day ratios above"
            tot += sg * r["v"]
            terms.append({"label": SPEC[k.lstrip("-")]["name"], "value": round(sg * r["v"], 1), "base": r["v"], "factor": sg, "sign": sg,
                          "side": "num", "ratio": k.lstrip("-")})
        return round(tot, 1), None, None, terms, None
    term = lambda lb, k, s, side: {"key": k, "label": lb or lab(k), "base": round(V.get(k, 0.0), 2), "factor": s,
                                   "value": round(V.get(k, 0.0) * s, 2), "sign": s, "side": side}
    nt = [term(lb, k, s, "num") for lb, k, s in spec["num"]]
    num = sum(t["value"] for t in nt)
    if spec.get("den") is None:
        return round(num, 2), num, None, nt, None
    dt_ = [term(lb, k, s, "den") for lb, k, s in spec["den"]]
    den = sum(t["value"] for t in dt_)
    terms = nt + dt_
    if abs(den) < 0.5:
        what = " + ".join(t["label"] for t in dt_)
        return None, num, den, terms, ("no investments held" if spec["key"] == "s3_roi" else f"nil {what[0].lower() + what[1:]}")
    if spec.get("pos_den") and den < 0:
        what = " + ".join(t["label"] for t in dt_)
        return None, num, den, terms, f"not meaningful: {what[0].lower() + what[1:]} is negative"
    x = num / den
    if spec.get("ann"):
        x *= V["ann"]
    if spec.get("days"):
        x *= V["days"]
    if spec["unit"] == "%":
        x *= 100
    r = round(x, 2 if spec["unit"] == "x" else 1) + 0.0
    if r == 0 and abs(x) > 1e-9:
        r = round(x, 4)          # tiny but not nil – keep it so the panel can say "<0.1%" instead of 0
    return r, num, den, terms, None


def _light(spec, v, F):
    L = spec.get("light")
    if L is None or v is None:
        return None
    if L == "pos":
        return "green" if v > 0 else "red"
    if L in ("mpbf", "nayak"):
        drawn = F["v"]["c.wc_bank"]
        return "green" if drawn <= v + 0.5 else ("amber" if drawn <= v * 1.1 else "red")
    kind, g, a = L
    if kind == "ge":
        return "green" if v >= g else ("amber" if v >= a else "red")
    return "green" if v <= g else ("amber" if v <= a else "red")


def _me_hint(d):
    """Stock values are month-end figures; a period ending mid-month can never find one."""
    try:
        x = d if isinstance(d, dt.date) else dt.date.fromisoformat(str(d)[:10])
    except Exception:
        return ""
    nxt = x + dt.timedelta(days=1)
    return "" if nxt.day == 1 else " Stock values are kept at month-ends – choose a period that ends on a month-end (e.g. last month) to use them."


def _stock_notes(spec, F):
    notes, ok = [], True
    close, opn, fl = F["close"], F["open"], F["flows"]
    uses_avg_stock = any(k.startswith("a.") for _, k, _ in (spec.get("num") or []) + (spec.get("den") or []))
    if spec.get("needs_stock"):
        if close["stock_none"] and opn["stock_none"]:
            return ["No Stock-in-hand ledger and no stock values entered – enter closing stock under Stock values."], False
        if not (close["stock_ok"] and opn["stock_ok"]):
            return [f"Closing stock not known at {'both ' if not close['stock_ok'] and not opn['stock_ok'] else ''}"
                    f"{', '.join(x for x, okk in ((A_d(opn['date']), opn['stock_ok']), (A_d(close['date']), close['stock_ok'])) if not okk)}"
                    " – enter it under Stock values." + _me_hint(close["date"])], False
    if spec.get("bs_stock") and not close["stock_ok"] and not close["stock_none"]:
        notes.append(f"Stock at {A_d(close['date'])} not known – book value used (reserves before closing stock)." + _me_hint(close["date"]))
        ok = False
    if spec.get("bs_stock") and uses_avg_stock and not opn["stock_ok"] and not opn["stock_none"] and close["stock_ok"]:
        notes.append(f"Stock at {A_d(opn['date'])} not known – book value used.")
        ok = False
    if spec.get("pl_stock") and not fl["pl_stock_ok"]:
        notes.append("Profit is before stock adjustment (opening or closing stock for the period not known).")
        ok = False
    return notes, ok


def inr(v):
    a, sg = abs(v), "−" if v < 0 else ""
    from mis_engine import inr_unit          # same words everywhere: crore / lakh, never Cr / L
    return f"{sg}₹{inr_unit(a)}"


def A_d(iso):
    d = dt.date.fromisoformat(iso)
    return f"{d.day} {d:%b %Y}"


CAP = {"x": 100.0, "%": 999.0}


def _keys(spec):
    ks = [k for _, k, _ in (spec.get("num") or []) + (spec.get("den") or [])]
    for k in spec.get("combo") or []:
        ks += _keys(SPEC[k.lstrip("-")])
    if spec.get("growth"):
        ks.append(spec["growth"])
    return ks


def needs(spec):
    """Which data a ratio needs: 'open' / 'close' balances and/or the period's 'flows'."""
    n = set()
    for k in _keys(spec):
        if k.startswith("c."):
            n.add("close")
        elif k.startswith("o."):
            n.add("open")
        elif k.startswith("a."):
            n |= {"open", "close"}
        else:
            n.add("flows")
    if spec.get("need_principal"):
        n |= {"flows", "open"}
    if spec.get("light") in ("mpbf", "nayak"):
        n.add("close")
    return n


def _covered(cover, nd):
    ok = lambda c: all((c["flows"] != "none") if x == "flows" else c[x] for x in nd)
    return [c for c in cover if ok(c)], [c for c in cover if not ok(c)]


def _miss_text(miss):
    return "; ".join(f"{c['name']}: " + (f"books in Tally start {A_d(c['from'])}" if c["from"] else "no books in Tally") for c in miss)


def _bigcap(c):
    """True for the '>100×' style caps (value not meaningful); False for none or the '<0.1%' tiny marker."""
    return bool(c) and not c.lstrip("<>−").startswith("0")


def _period_values(spec, F):
    """value, terms, na, notes, stock_ok for one period's figures F."""
    results = None
    if spec.get("combo"):
        results = {}
        for k in spec["combo"]:
            kk = k.lstrip("-")
            v, *_ = _val(SPEC[kk], F)
            sn, sok = _stock_notes(SPEC[kk], F)
            results[kk] = {"v": v if sok or not SPEC[kk].get("needs_stock") else None}
    v, num, den, terms, na = _val(spec, F, results)
    notes, sok = _stock_notes(spec, F)
    if spec.get("needs_stock") and not sok:
        na, v = notes[0], None
    np_ = spec.get("need_principal")
    if np_ and v is not None:
        fl = F["flows"]
        if np_ == "term" and fl["term_ledgers"] == 0:
            v, na = None, ("no term-loan ledger found – not applicable" if F["v"]["c.DEBT"] < 0.5 and F["v"]["o.DEBT"] < 0.5
                           else "no term-loan ledger detected – principal repayment needs input")
        elif (F["v"]["principal" if np_ == "term" else "principal_all"] < 0.5 and
              (F["v"]["o.term_debt" if np_ == "term" else "o.DEBT"] > 0.5)):
            notes = notes + ["No principal repayment detected in the period (moratorium, or EMIs booked elsewhere) – please check."]
        notes = notes + fl["loan_notes"]
    part = [c for c in F["cover"] if c["flows"] == "partial"]
    if part and "flows" in needs(spec):
        notes = notes + [f"{c['name']}: books start {A_d(c['from'])}, so its figures cover only part of this period." for c in part]
    idle = [c for c in F["cover"] if c.get("last") and c["flows"] != "none" and c["last"] < F["d1"].isoformat()]
    if idle and "flows" in needs(spec):
        notes = notes + [f"{c['name']}: no entries in Tally in this period (last entry {A_d(c['last'])})." for c in idle]
    cap = None
    lim = CAP.get(spec["unit"])
    if v is not None and lim and abs(v) > lim:
        cap = (">" if v > 0 else "<−") + (f"{lim:.0f}×" if spec["unit"] == "x" else f"{lim:.0f}%")
        dens = [t for t in terms if t.get("side") == "den"]
        if dens:
            dv = sum(t["value"] for t in dens)
            notes = notes + [f"{' + '.join(t['label'] for t in dens)} is only {inr(dv)}, so the multiple is not meaningful – shown as {cap}."]
    tiny = {"x": 0.01, "%": 0.1}.get(spec["unit"])
    if v is not None and tiny and not cap and v != 0 and abs(v) < tiny:
        cap = ("<" if v > 0 else ">−") + (f"{tiny}×" if spec["unit"] == "x" else f"{tiny}%")
    if spec["key"] in ("b_wcgap", "b_nwc") and v is not None and abs(F["v"]["c.wc_bank"]) < 0.5:
        notes = notes + ["No bank borrowings (CC / OD) at this date, so the working capital gap equals net working capital."]
    notes = [n for n in dict.fromkeys(notes) if n != na]
    return v, terms, na, notes, sok, cap


def evaluate(spec, F1, F0, fig=None, Fpre=None):
    """fig(tag, cids) -> figures for a subset of companies (used when some selected
    companies have no books for part of the data a ratio needs)."""
    out = {"key": spec["key"], "sec": spec["sec"], "name": spec["name"], "unit": spec["unit"], "formula": spec["formula"],
           "about": spec.get("about", ""), "bench": spec.get("bench", ""), "annualised": bool(spec.get("ann")) and (F1["v"]["days"] < 360 or F0["v"]["days"] < 360)}
    nd = needs(spec)

    def scoped(tag, F):
        """-> (F to use, na reason or None, coverage notes)"""
        cov, miss = _covered(F["cover"], nd)
        if not miss:
            return F, None, []
        if not cov:
            return F, "no books in Tally for this period – " + _miss_text(miss), []
        if fig is None:
            return F, None, ["Includes companies without books for this period – " + _miss_text(miss)]
        return fig(tag, [c["company_id"] for c in cov]), None, ["Excludes " + _miss_text(miss) + " (no books for this period)."]

    if spec.get("growth"):
        k = spec["growth"]
        res = {}
        for tag, Fa, Fb in (("cur", F1, F0), ("cmp", F0, Fpre)):
            if Fb is None:
                res[tag] = (None, [], "previous period not loaded", [], True, None)
                continue
            ca, ma = _covered(Fa["cover"], {"flows"})
            cb, mb = _covered(Fb["cover"], {"flows"})
            both = [c["company_id"] for c in ca if c["company_id"] in {x["company_id"] for x in cb}]
            if not both:
                res[tag] = (None, [], "no books in Tally for the period compared with – " + _miss_text(mb or ma), [], True, None)
                continue
            nts = []
            if len(both) < len(Fa["cover"]) and fig:
                gone = [c for c in Fa["cover"] if c["company_id"] not in both]
                Fa, Fb = fig(tag, both), fig({"cur": "cmp", "cmp": "pre"}[tag], both)
                nts.append("Excludes " + _miss_text(gone) + " (no books for the period compared with).")
            a, b = Fa["v"][k], Fb["v"][k]
            v = round((a - b) / abs(b) * 100, 1) if abs(b) >= 0.5 else None
            n1, ok1 = _stock_notes(spec, Fa)
            n0, ok0 = _stock_notes(spec, Fb)
            terms = [{"label": PL_LABEL.get(k, k) + " – this period", "key": k, "base": a, "factor": 1, "value": a, "sign": 1, "side": "num", "when": "a"},
                     {"label": PL_LABEL.get(k, k) + " – period compared with", "key": k, "base": b, "factor": 1, "value": b, "sign": 1, "side": "den", "when": "b"}]
            na = None if v is not None else f"{PL_LABEL.get(k, k).lower()} of the period compared with is nil"
            cp = None
            if v is not None and abs(v) > CAP["%"]:
                cp = (">" if v > 0 else "<−") + f"{CAP['%']:.0f}%"
                nts.append(f"{PL_LABEL.get(k, k)} of the period compared with was only {inr(b)}, so the % change is not meaningful – shown as {cp}.")
            res[tag] = (v, terms, na, sorted(set(n1 + n0)) + nts, ok1 and ok0, cp)
        (v1, t1, na1, nt1, ok1, cp1), (v0, t0, na0, nt0, ok0, cp0) = res["cur"], res["cmp"]
        ch = round(v1 - v0, 1) if v1 is not None and v0 is not None and not cp1 and not cp0 else None
        out.update(cur=v1, cmp=v0, terms_cur=t1, terms_cmp=t0, na_cur=na1, na_cmp=na0, change=ch, change_pp=True, flag=False,
                   light=None, light_cmp=None, notes=nt1, notes_cmp=nt0, stock_ok=ok1, cap_cur=cp1, cap_cmp=cp0)
        return out

    res = {}
    for tag, F in (("cur", F1), ("cmp", F0)):
        Fs, na_cov, cov_notes = scoped(tag, F)
        if na_cov:
            v, terms, na, notes, sok, cap = _period_values(spec, F)
            res[tag] = (None, terms, na_cov, [], sok, None, Fs)
            continue
        v, terms, na, notes, sok, cap = _period_values(spec, Fs)
        res[tag] = (v, terms, na, cov_notes + notes, sok, cap, Fs)
    v1, t1, na1, nt1, ok1, cap1, Fs1 = res["cur"]
    v0, t0, na0, nt0, ok0, cap0, Fs0 = res["cmp"]
    ch = None
    if v1 is not None and v0 is not None and abs(v0) > 1e-9 and not _bigcap(cap1) and not cap0:
        ch = round((v1 - v0) / abs(v0) * 100, 1)

    def lt(v, na, F):
        if v is None and na and na.startswith("not meaningful") and spec.get("neg_red"):
            return "red"
        return _light(spec, v, F)
    out.update(cur=v1, cmp=v0, terms_cur=t1, terms_cmp=t0, na_cur=na1, na_cmp=na0, change=ch,
               flag=bool(spec["sec"] == "sch3" and ch is not None and abs(ch) > 25),
               light=lt(v1, na1, Fs1), light_cmp=lt(v0, na0, Fs0), notes=nt1, notes_cmp=nt0, stock_ok=ok1, cap_cur=cap1, cap_cmp=cap0)
    if spec.get("light") in ("mpbf", "nayak"):
        for tag, v, Fs in (("notes", v1, Fs1), ("notes_cmp", v0, Fs0)):
            if v is None:
                continue
            dr = Fs["v"]["c.wc_bank"]
            out["drawn" if tag == "notes" else "drawn_cmp"] = dr
            out[tag] = out[tag] + [f"Bank CC / OD (incl. overdrawn banks) at {A_d(Fs['close']['date'])}: {inr(dr)} – "
                                   + ("within this limit." if dr <= v + 0.5 else f"{inr(dr - v)} above this limit.")]
    return out


def _shift_back(cur, cmp_):
    """The period before the comparison period, the same distance back (for growth of the comparison)."""
    try:
        a1, b1 = cur; a0, b0 = cmp_
        if (a1.month, a1.day) == (a0.month, a0.day) and a1.year != a0.year:
            y = a1.year - a0.year
            sh = lambda d: A.month_end(dt.date(d.year - y, d.month, 1)) if d == A.month_end(d) else dt.date(d.year - y, d.month, min(d.day, 28))
            return sh(a0), sh(b0)
        gap = (a1 - a0)
        return a0 - gap, b0 - gap
    except Exception:
        return None


def parts_payload(F1, F0):
    """Ledger lists behind every figure a ratio uses (for the 'why' panel)."""
    out = {}
    for k in PART_LABEL:
        out["c." + k] = {"label": PART_LABEL[k], "kind": "bs", "cur": F1["close"]["ledgers"].get(k, []), "cur_count": F1["close"]["counts"].get(k, 0),
                         "cmp": F0["close"]["ledgers"].get(k, []), "cmp_count": F0["close"]["counts"].get(k, 0),
                         "date": F1["close"]["date"], "cmp_date": F0["close"]["date"]}
        out["o." + k] = {"label": PART_LABEL[k] + " (opening)", "kind": "bs", "cur": F1["open"]["ledgers"].get(k, []),
                         "cur_count": F1["open"]["counts"].get(k, 0), "cmp": F0["open"]["ledgers"].get(k, []),
                         "cmp_count": F0["open"]["counts"].get(k, 0), "date": F1["open"]["date"], "cmp_date": F0["open"]["date"]}
    for k in PL_LABEL:
        out[k] = {"label": PL_LABEL[k], "kind": "pl", "cur": F1["flows"]["ledgers"].get(k, []), "cmp": F0["flows"]["ledgers"].get(k, [])}
    out["_agg"] = {k: {"label": AGG_LABEL[k], "of": (SUM_OF.get(k) and {"plus": SUM_OF[k], "minus": []}) or
                       {"plus": NEG_OF[k][0], "minus": NEG_OF[k][1]}} for k in AGG_LABEL}
    out["_v"] = {"cur": F1["v"], "cmp": F0["v"]}
    out["_cover"] = {"cur": F1["cover"], "cmp": F0["cover"]}
    return out
