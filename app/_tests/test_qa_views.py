# -*- coding: utf-8 -*-
"""P4-2: business views for AI-written SQL. Every view column has a description (and no description is stale), the
views hold no data of their own, and known answers worked out from the views equal the engine's figures on the
synthetic books (sales and purchases last month, collections, expenses, balances, top party owed, item sales).
Run:  python _tests/test_qa_views.py"""
import datetime as dt, os, shutil, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, HERE)
import books  # noqa: E402
import analytics as A, qa_views as QV, warehouse as W  # noqa: E402

T = dt.date.fromisoformat(books.FIXTURE_TODAY)
LM1, LM2 = dt.date(2026, 10, 1), dt.date(2026, 10, 31)       # "last month" on the synthetic books


def ymd(d):
    return d.year * 10000 + d.month * 100 + d.day


class ViewsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not books.IS_FIXTURE:
            raise unittest.SkipTest("needs the synthetic books")
        cls.tmp = tempfile.mkdtemp(prefix="misviews_")
        db = os.path.join(cls.tmp, "books.db")
        shutil.copy(books.DB, db)
        cls.wh = W.Warehouse(db)
        cls.an = A.Analytics(cls.wh)
        cls.main = books.cid("main")
        cls.cids = [c["id"] for c in cls.wh.companies()]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def v(self, sql, args=()):
        return self.wh.q1(sql, args)[0]

    def test_descriptions_match_views(self):
        have = {r[0] for r in self.wh.q("SELECT name FROM sqlite_master WHERE type='view'")}
        self.assertEqual(have, set(QV.VIEWS), "every view has descriptions and every description has a view")
        for name, (desc, cols) in QV.VIEWS.items():
            self.assertTrue(desc.strip())
            real = [r[1] for r in self.wh.q(f"PRAGMA table_info({name})")]
            self.assertEqual(real, list(cols), name)
            for c, t in cols.items():
                self.assertTrue(t.strip(), f"{name}.{c} has no description")
        d = QV.describe()
        self.assertEqual(d["version"], QV.VIEWS_VERSION)
        self.assertEqual(len(d["views"]), len(QV.VIEWS))

    def test_no_data_in_views_or_descriptions(self):
        sqls = [r[0] for r in self.wh.q("SELECT sql FROM sqlite_master WHERE type='view'")]
        text = " ".join(sqls) + repr(QV.describe())
        for n in books.FIXTURE_NAMES:
            self.assertNotIn(n, text)
        for p in ("Delta", "Plywood 18mm"):
            self.assertNotIn(p, text)

    def test_every_view_runs(self):
        for name in QV.VIEWS:
            self.wh.q(f"SELECT * FROM {name} LIMIT 5")

    def test_sales_and_purchases_last_month(self):
        for cids in ([self.main], self.cids):
            q = f"company_id IN ({','.join(map(str, cids))}) AND ymd BETWEEN ? AND ?"
            args = (ymd(LM1), ymd(LM2))
            sales = self.v(f"SELECT SUM(amount) FROM v_sales WHERE {q}", args)
            self.assertNotEqual(round(sales or 0), 0)
            self.assertAlmostEqual(sales, self.an.metric_total(cids, "sales", LM1, LM2), places=1)
            self.assertAlmostEqual(sales, self.an.pl(cids, LM1, LM2)["sales"], places=1)
            self.assertAlmostEqual(self.v(f"SELECT SUM(amount) FROM v_purchases WHERE {q}", args),
                                   self.an.metric_total(cids, "purchases", LM1, LM2), places=1)
            self.assertAlmostEqual(self.v(f"SELECT SUM(amount) FROM v_expenses WHERE {q}", args),
                                   self.an.metric_total(cids, "expenses", LM1, LM2), places=1)
            got, refunds = self.an.collections(cids, LM1, LM2)
            self.assertAlmostEqual(self.v(f"SELECT SUM(amount) FROM v_receipts WHERE category='debtors' AND {q}", args),
                                   got, places=1)
            paid, _ = self.an.supplier_payments(cids, LM1, LM2)
            self.assertAlmostEqual(self.v(f"SELECT SUM(amount) FROM v_payments WHERE category='creditors' AND {q}",
                                          args), paid, places=1)
            ct = self.an.cash_totals(cids, LM1, LM2)
            self.assertAlmostEqual(self.v(f"SELECT SUM(amount) FROM v_receipts WHERE {q}", args), ct["total_in"], places=1)
            self.assertAlmostEqual(self.v(f"SELECT SUM(amount) FROM v_payments WHERE {q}", args), ct["total_out"], places=1)

    def test_gst_column(self):
        inc, exc = self.wh.q1("SELECT SUM(amount + gst_amount), SUM(amount) FROM v_sales WHERE company_id=? "
                              "AND ymd BETWEEN ? AND ?", (self.main, ymd(LM1), ymd(LM2)))
        self.assertGreaterEqual(inc, exc)
        self.assertAlmostEqual(inc - exc, self.wh.q1(
            """SELECT -SUM(e.amt) FROM entries e JOIN ledgers l ON l.id=e.ledger_id WHERE e.company_id=? AND e.date
               BETWEEN ? AND ? AND l.category='tax' AND EXISTS (SELECT 1 FROM entries e2 JOIN ledgers l2 ON
               l2.id=e2.ledger_id WHERE e2.company_id=e.company_id AND e2.master_id=e.master_id AND l2.category='sales')""",
            (self.main, ymd(LM1), ymd(LM2)))[0] or 0, places=1)

    def test_balances_and_top_party_owed(self):
        last = max(self.wh.q1("SELECT MAX(date) FROM entries")[0], ymd(T))
        d = dt.date(last // 10000, last // 100 % 100, last % 100)
        bal = self.an.balances([self.main], d)
        for lid, b in self.wh.q("SELECT ledger_id, closing_balance FROM v_ledger_balances WHERE company_id=?",
                                (self.main,)):
            self.assertAlmostEqual(b, bal.get(lid, b), places=1)
        pos = self.an.positions([self.main], d)
        top = pos["receivables"]["items"][0]
        row = self.wh.q1("SELECT party, they_owe_us FROM v_party_balances WHERE company_id=? AND party_type='customer' "
                         "ORDER BY they_owe_us DESC LIMIT 1", (self.main,))
        self.assertEqual(row[0], top["name"])
        self.assertAlmostEqual(row[1], top["bal"], places=1)
        self.assertAlmostEqual(self.v("SELECT SUM(they_owe_us) FROM v_party_balances WHERE company_id=? AND "
                                      "party_type='customer'", (self.main,)), pos["receivables"]["total"], places=1)
        self.assertAlmostEqual(self.v("SELECT SUM(we_owe_them) FROM v_party_balances WHERE company_id=? AND "
                                      "party_type='supplier'", (self.main,)), pos["payables"]["total"], places=1)

    def test_item_lines_and_bills(self):
        n, amt = self.wh.q1("SELECT COUNT(*), SUM(amount) FROM v_item_lines WHERE kind='sale' AND company_id=?",
                            (self.main,))
        raw = self.wh.q1("SELECT COUNT(*), SUM(amt) FROM inv_lines WHERE kind='S' AND company_id=?", (self.main,))
        self.assertEqual(n, raw[0])
        self.assertAlmostEqual(amt, raw[1], places=1)
        self.assertEqual(self.v("SELECT COUNT(*) FROM v_outstanding_bills"), self.v("SELECT COUNT(*) FROM bills"))
        r = self.wh.q1("SELECT bill_date, age_days, party_type FROM v_outstanding_bills WHERE bill_ymd > 0 LIMIT 1")
        self.assertEqual(r[1], (dt.date.today() - dt.date.fromisoformat(r[0])).days)
        self.assertIn(r[2], ("customer", "supplier", "other"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
