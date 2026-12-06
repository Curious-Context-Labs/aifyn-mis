# -*- coding: utf-8 -*-
"""Management dashboard metrics (mgmt.py) and the Q&A that uses them.
Pure rules always run; the cross-checks against real books run when the
warehouse (data/mis_warehouse.db) has companies.
Run:  python _tests/test_mgmt.py   (from app/)"""
import datetime as dt, os, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
import mgmt as M, mis_qa as Q
import books

DB = books.DB                       # real books if present, else the synthetic books (_tests/books.py)
T = dt.date(2026, 11, 17)
FY = (dt.date(2025, 4, 1), dt.date(2026, 3, 31))
PLC = {"sales": ("sales", -1), "dinc": ("direct_income", -1), "purchase": ("purchases", 1), "dexp": ("direct_expenses", 1),
       "iinc": ("other_income", -1), "iexp": ("indirect_expenses", 1)}


class TestRules(unittest.TestCase):
    def test_periods(self):
        P = M.mode_periods("mom", dt.date(2026, 3, 1), T)
        self.assertEqual(P["cur"], (dt.date(2026, 3, 1), dt.date(2026, 3, 31)))
        self.assertEqual(P["prev"], (dt.date(2026, 2, 1), dt.date(2026, 2, 28)))
        self.assertEqual(P["ly"], (dt.date(2025, 3, 1), dt.date(2025, 3, 31)))
        P = M.mode_periods("qtd", dt.date(2026, 11, 1), T)        # running quarter: same number of days
        self.assertEqual(P["cur"], (dt.date(2026, 10, 1), T))
        self.assertEqual(P["prev"], (dt.date(2026, 7, 1), dt.date(2026, 8, 17)))
        self.assertEqual(P["ly"], (dt.date(2025, 10, 1), dt.date(2025, 11, 17)))
        P = M.mode_periods("ytd", dt.date(2026, 8, 1), T)
        self.assertEqual(P["cur"], (dt.date(2026, 4, 1), dt.date(2026, 8, 31)))
        self.assertTrue(P["same_prev_ly"])
        P = M.mode_periods("ttm", dt.date(2026, 3, 1), T)
        self.assertEqual(P["cur"], (dt.date(2025, 4, 1), dt.date(2026, 3, 31)))
        self.assertEqual(P["prev"], (dt.date(2024, 4, 1), dt.date(2025, 3, 31)))
        P = M.mode_periods("qtd", dt.date(2026, 2, 1), T)          # Jan-Mar quarter of FY 25-26
        self.assertEqual(P["cur"][0], dt.date(2026, 1, 1))

    def test_labels(self):
        self.assertEqual(M.short_label("ytd", dt.date(2025, 4, 1), dt.date(2026, 3, 31)), "FY 25-26")
        self.assertEqual(M.short_label("ytd", dt.date(2026, 4, 1), dt.date(2026, 8, 31)), "YTD Aug 26")
        self.assertEqual(M.short_label("mom", dt.date(2026, 3, 1), dt.date(2026, 3, 31)), "Mar 26")
        self.assertEqual(M.short_label("qtd", dt.date(2026, 1, 1), dt.date(2026, 3, 31)), "Q4 25-26")
        self.assertEqual(M.short_label("ttm", dt.date(2025, 4, 1), dt.date(2026, 3, 31)), "TTM Mar 26")

    def test_addbacks(self):
        k = lambda n, g="Indirect Expenses", c="iexp": M.addback_kind({"name": n, "parent": g, "category": c})
        self.assertEqual(k("INTEREST ON C/C ACC. 4042"), "interest")
        self.assertEqual(k("Bank Interest A/c."), "interest")
        self.assertEqual(k("Int. on Car Loan"), "interest")
        self.assertEqual(k("DEPRICIATION"), "depreciation")
        self.assertEqual(k("Deprteciation"), "depreciation")
        self.assertEqual(k("DEP ON ASSETS"), "depreciation")
        self.assertEqual(k("INCOME TAX PAID/ PROVISION"), "tax")
        self.assertEqual(k("DEFFERED TAX ASSETS"), "tax")
        for n in ("Deposit on B9 Stainless Steel", "Ministry of Health Department", "BANK CHARGES SBI", "FEES & TAXES A/C.",
                  "Property Tax", "BANK EMI TERN LOAN", "Salary"):
            self.assertIsNone(k(n), n)
        self.assertIsNone(k("Interest Income", "Indirect Incomes", "iinc"))     # incomes are never added back
        self.assertIsNone(k("Amortisation Exp", "Direct Expenses", "dexp"))     # only indirect expenses
        self.assertEqual(k("INTEREST ON CAR LOAN", "FINANCE COST"), "interest")
        self.assertIsNone(k("COMMISION ON LOAN PROCESSING", "FINANCE COST"))

    def test_month_words(self):
        for w in ("marketing", "margin", "junk", "decent", "augment", "octroi", "market"):
            self.assertIsNone(Q._mon(w), w)
        for w, m in (("mar", 3), ("march", 3), ("sept", 9), ("september", 9), ("febuary", 2), ("decmber", 12), ("novemeber", 11)):
            self.assertEqual(Q._mon(w), m, w)
        self.assertIsNone(Q.parse_period("gross margin trend", T, (dt.date(2024, 4, 1), T)))
        self.assertIsNone(Q.parse_period("marketing expenses", T, (dt.date(2024, 4, 1), T)))

    def test_trim_and_spread(self):
        s = M._trim_to([(dt.date(2026, 1, 1), 100.0), (dt.date(2026, 2, 1), 50.0)], 120.0)
        self.assertAlmostEqual(sum(a for _, a in s), 120.0)
        self.assertEqual(s[0][0], dt.date(2026, 2, 1))                       # newest first
        arr = [0.0] * 30
        M._spread(arr, 1, 28, 280.0)
        self.assertAlmostEqual(sum(arr), 280.0)
        self.assertEqual(arr[0], 0.0)


@unittest.skipUnless(os.path.exists(DB), "no warehouse")
class TestBooks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import warehouse as W, analytics as A
        cls.A = A
        cls.wh = W.Warehouse(DB)
        cls.an = A.Analytics(cls.wh)
        cls.mg = M.Mgmt(cls.an)
        cls.cids = [c["id"] for c in cls.wh.companies()]

    def tb_move(self, cid, d1, d2):
        L = self.an.ledgers([cid]); b0 = self.an.balances([cid], d1 - dt.timedelta(days=1)); b1 = self.an.balances([cid], d2)
        out = {c: 0.0 for c in PLC}
        for lid, l in L.items():
            if l["category"] in PLC:
                out[l["category"]] += PLC[l["category"]][1] * (b1.get(lid, 0) - b0.get(lid, 0))
        return out

    def test_pl_ties_to_trial_balance(self):
        """P&L (category summaries) = movement in ledger balances (running totals) for FY 25-26, every company."""
        for cid in self.cids:
            pl = self.mg.pl([cid], *FY)
            tb = self.tb_move(cid, *FY)
            for c, (k, _) in PLC.items():
                self.assertAlmostEqual(pl[k], tb[c], delta=1, msg=f"company {cid} {c}")
            self.assertAlmostEqual(pl["net_profit"], pl["gross_profit"] + pl["other_income"] - pl["indirect_expenses"], delta=1)
            self.assertAlmostEqual(pl["ebitda"], pl["net_profit"] + pl["interest"] + pl["depreciation"] + pl["tax"], delta=1)

    def test_pl_ties_to_tally_closing(self):
        """First FY of the books: our P&L = Tally's own closing balances of the P&L ledgers."""
        for cid in self.cids:
            bf = self.wh.q1("SELECT books_from FROM companies WHERE id=?", (cid,))[0]
            cd = self.wh.q1("SELECT MAX(tally_closing_date) FROM ledgers WHERE company_id=?", (cid,))[0]
            if not bf or not cd:
                continue
            pl = self.mg.pl([cid], self.A.i2d(bf), self.A.i2d(cd))
            for cat, v in self.wh.q("SELECT category, SUM(tally_closing) FROM ledgers WHERE company_id=? AND category IN "
                                    "('sales','dinc','purchase','dexp','iinc','iexp') GROUP BY category", (cid,)):
                k, sg = PLC[cat]
                self.assertAlmostEqual(pl[k], sg * (v or 0), delta=max(100, abs(v or 0) * 1e-6), msg=f"company {cid} {cat}")

    def test_stock_only_when_known(self):
        for cid in self.cids:
            pts = self.mg.stock_points(cid)
            st = self.mg.stock_change([cid], *FY)
            known = (FY[0] - dt.timedelta(days=1)) in pts and FY[1] in pts
            self.assertEqual(st["adjusted"], known)
            pl = self.mg.pl([cid], *FY)
            if not known:
                self.assertAlmostEqual(pl["gross_profit"], pl["gross_profit_before_stock"], delta=0.01)

    def test_balance_sheet_balances(self):
        for cid in self.cids:
            bs = self.mg.balance_sheet([cid], FY[1], FY[0] - dt.timedelta(days=1))
            op = sum((l["opening"] or 0) for l in self.an.ledgers([cid]).values())
            self.assertAlmostEqual(bs["total"]["asset"][0], bs["total"]["liab"][0], delta=1)
            # Tally's opening difference = ledger openings, or ledger openings + opening stock when the books-opening
            # stock is known (as in the synthetic books, where they balance like Tally's trial balance)
            bf = self.wh.q1("SELECT books_from FROM companies WHERE id=?", (cid,))[0]
            ost = self.mg.stock_points(cid).get(self.A.i2d(bf) - dt.timedelta(days=1)) if bf else None
            diffs = [abs(abs(bs["difference"][0]) - abs(op))] + ([abs(abs(bs["difference"][0]) - abs(op + ost))] if ost else [])
            self.assertLessEqual(min(diffs), 1, f"company {cid}: only Tally's opening difference may remain")

    def test_forecast_reconciles(self):
        fc = self.mg.forecast(self.cids, T)
        run = fc["opening"]
        for w in fc["weeks"]:
            run += w["collections"] - w["payments"] - w["fixed"]
            self.assertAlmostEqual(run, w["closing"], delta=1)
        for side in ("receivables", "payables"):
            s = fc[side]
            parts = s["due_in_horizon"] + s["overdue_recent"] + s["overdue_old"] + s["beyond"] + s["not_forecast"]
            self.assertAlmostEqual(parts, s["total"], delta=max(10, s["total"] * 1e-6), msg=side)
        self.assertEqual(fc["neg_weeks"], [w["label"] for w in fc["weeks"] if w["closing"] < 0])

    def test_income_statement_totals(self):
        P = M.mode_periods("ytd", dt.date(2026, 3, 1), T)
        for cid in self.cids:
            r = self.mg.income_statement([cid], P["cur"], P["prev"])
            L = {x["key"]: x for x in r["lines"]}
            gp = L["sales"]["cur"] + L["dinc"]["cur"] - L["purchase"]["cur"] - L["dexp"]["cur"] + (L["stock"]["cur"] or 0)
            self.assertAlmostEqual(gp, L["gp"]["cur"], delta=1)
            np_ = gp + L["iinc"]["cur"] - L["iexp"]["cur"]
            self.assertAlmostEqual(np_, L["np"]["cur"], delta=1)
            for k in ("sales", "purchase", "iexp"):
                self.assertAlmostEqual(sum(g["cur"] for g in L[k]["groups"]), L[k]["cur"], delta=1)

    def test_qa(self):
        import qa3
        for q, intent in (("EBITDA last quarter", "ebitda"), ("gross margin trend", "margin"), ("net margin last fy", "margin"),
                          ("cash forecast next month", "forecast"), ("what is our gp% this fy", "margin")):
            r = qa3.answer(q, self.an, self.cids[:1], T)
            self.assertTrue(r.get("ok"), q)
            self.assertEqual(r["intent"], intent, q)
        r = qa3.answer("EBITDA last quarter", self.an, self.cids[:1], T)
        self.assertEqual(r["period"]["from"], "2026-07-01")
        # dashboard period is the default when the question names none
        p = qa3.Period(dt.date(2025, 4, 1), dt.date(2026, 3, 31), "FY 2025-26", "fy")
        r = qa3.answer("ebitda", self.an, self.cids[:1], T, default_period=p)
        self.assertEqual(r["period"]["to"], "2026-03-31")
        self.assertNotEqual(qa3.answer("marketing expenses", self.an, self.cids[:1], T).get("intent"), "margin")


if __name__ == "__main__":
    unittest.main(verbosity=1)
