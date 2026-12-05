# -*- coding: utf-8 -*-
"""Ratios (ratios.py), the closing-stock store (warehouse/mgmt) and the
'Fetch closing stock from Tally' stub (tally_sync).
Book-based tests run on a temporary COPY of data/mis_warehouse.db (never the
original). Run:  python _tests/test_ratios.py   (from app/)"""
import datetime as dt, json, os, shutil, sqlite3, sys, tempfile, unittest, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
import warehouse as W, analytics as A, mgmt as M, ratios as R, tally_sync as S
import books

DB = books.DB                       # real books if present, else the synthetic books (_tests/books.py)
OLD_DB = os.path.join(APP, "_backup", "before_mgmt_dashboard", "mis_warehouse_small_orig.db")
FY = (dt.date(2025, 4, 1), dt.date(2026, 3, 31))
PY = (dt.date(2024, 4, 1), dt.date(2025, 3, 31))
T = dt.date(2026, 11, 17)


class TestPure(unittest.TestCase):
    def test_loan_kind(self):
        k = lambda n, g, pg="Loans (Liability)": R.loan_kind({"name": n, "parent": g, "primary_group": pg})
        self.assertEqual(k("CAR LOAN (BMW)", "Secured Loans", "Secured Loans"), "term")
        self.assertEqual(k("HDFC TERM LOAN.879", "Loans (Liability)"), "term")
        self.assertEqual(k("Bajaj Finance Business Loan", "Unsecured Loans", "Unsecured Loans"), "term")
        self.assertEqual(k("ARJUN MEHTA (DIRECTOR LOAN A/C)", "Unsecured Loans", "Unsecured Loans"), "unsecured")
        self.assertEqual(k("Sarthak (Unsecured Loan)", "Unsecured Loans", "Unsecured Loans"), "unsecured")

    def test_stock_xml_is_group_level_only(self):
        x = S.xml_stock_group("ACME LTD", 20260331)
        self.assertIn("<TYPE>Group</TYPE>", x)
        self.assertIn('$Name = "Stock-in-Hand"', x)
        self.assertIn("<SVTODATE>20260331</SVTODATE>", x)
        self.assertIn("<SVFROMDATE>20250401</SVFROMDATE>", x)
        for bad in ("StockItem", "AsOnDateStock", "ClosingValue", "BatchAllocations"):
            self.assertNotIn(bad, x)
        self.assertEqual(S.parse_stock_group([{"N": "Stock-in-Hand", "C": "-1234567.50"}]), 1234567.5)
        self.assertIsNone(S.parse_stock_group([{"N": "Sundry Debtors", "C": "-5"}]))

    def test_migration_on_old_db(self):
        if not os.path.exists(OLD_DB):
            self.skipTest("no old db")
        tmp = tempfile.mkdtemp()
        p = os.path.join(tmp, "old.db")
        shutil.copy(OLD_DB, p)
        c = sqlite3.connect(p)
        c.execute("DROP TABLE IF EXISTS closing_stock"); c.commit(); c.close()
        W.Warehouse(p)
        c = sqlite3.connect(p)
        self.assertTrue(c.execute("SELECT 1 FROM sqlite_master WHERE name='closing_stock'").fetchone())
        n = c.execute("SELECT COUNT(*) FROM ledgers").fetchone()[0]
        c.close()
        self.assertGreater(n, 0)
        W.Warehouse(p)          # second start: no error, nothing lost
        shutil.rmtree(tmp, ignore_errors=True)


class TestDataVersion(unittest.TestCase):
    def test_version_changes_even_when_clock_repeats(self):
        """Windows clock moves in ~15 ms steps: two writes in one tick must still drop cached answers."""
        d = tempfile.mkdtemp()
        try:
            wh = W.Warehouse(os.path.join(d, "v.db"))
            real = W.time.time
            W.time.time = lambda: 1000.5
            try:
                seen = []
                for _ in range(3):
                    wh.bump_data_version(); seen.append(wh.kv_get("data_version"))
            finally:
                W.time.time = real
            self.assertEqual(len(set(seen)), 3, seen)
        finally:
            shutil.rmtree(d, ignore_errors=True)


@unittest.skipUnless(os.path.exists(DB), "no warehouse")
class TestBooks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.db = os.path.join(cls.tmp, "w.db")
        src = sqlite3.connect(DB); dst = sqlite3.connect(cls.db)
        src.backup(dst); src.close(); dst.close()
        cls.wh = W.Warehouse(cls.db)
        cls.an = A.Analytics(cls.wh)
        cls.mg = M.Mgmt(cls.an)
        cls.rt = R.Ratios(cls.mg)
        cls.cids = [c["id"] for c in cls.wh.companies()]
        for c in cls.cids:
            for r in cls.wh.stock_rows([c]):
                cls.wh.stock_set(c, r["as_of"], None, r["source"])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def books_from(self, cid):
        """Date the company's books start."""
        return A.i2d(self.wh.q1("SELECT books_from FROM companies WHERE id=?", (cid,))[0])

    def R(self, cid, cur=FY, cmp_=PY):
        return {r["key"]: r for r in self.rt.sheet([cid], cur, cmp_)["ratios"]}

    def test_bs_identity(self):
        """Regrouped assets - (net worth + outside liabilities) = only Tally's opening difference."""
        for cid in self.cids:
            b = self.rt.bs_parts([cid], FY[1])
            op = sum((l["opening"] or 0) for l in self.an.ledgers([cid]).values())
            self.assertAlmostEqual(abs(b["difference"]), abs(op), delta=2, msg=f"company {cid}")

    def _hand(self, cid, d):
        """Independent working from the trial balance at d: classify each ledger
        balance by Tally category and sign (simple rules written separately)."""
        L = self.an.ledgers([cid]); bal = self.an.balances([cid], d)
        ca = cl = debt = nw = 0.0
        pl = 0.0
        for lid, b in bal.items():
            c = L[lid]["category"]
            if c in M.PL_CATS or c == "pl":
                pl += b
            elif c == "capital":
                nw += -b
            elif c in ("loans",):
                if b < 0:
                    debt += -b
            elif c == "od":
                if b < 0:
                    debt += -b; cl += -b
                else:
                    ca += b
            elif c == "bank":
                if b < 0:
                    debt += -b; cl += -b
                else:
                    ca += b
            elif c in ("cash", "stock", "debtors", "adv", "cur_assets", "creditors", "tax", "cur_liab"):
                if c in ("cash", "stock"):
                    ca += b
                elif b > 0:
                    ca += b
                else:
                    cl += -b
            elif c == "deposits" and b < 0:
                cl += -b
        nw += -pl
        return ca, cl, debt, nw

    def test_hand_check_delta_and_beverages(self):
        names = {c["id"]: c["short"].lower() for c in self.wh.companies()}
        picks = [c for c in self.cids if "delta" in names[c] or "beverage" in names[c]]
        if books.IS_FIXTURE:            # synthetic books: the two companies with full books for FY 25-26
            picks = [books.cid("main"), books.cid("stale")]
        self.assertEqual(len(picks), 2)
        for cid in picks:
            ca, cl, debt, nw = self._hand(cid, FY[1])
            r = self.R(cid)
            self.assertAlmostEqual(r["s3_current"]["cur"], round(ca / cl, 2), delta=0.011, msg=f"current ratio {cid}")
            if nw > 0:
                self.assertAlmostEqual(r["s3_de"]["cur"], round(debt / nw, 2), delta=0.011, msg=f"D/E {cid}")
            else:
                self.assertIsNone(r["s3_de"]["cur"])
            pl = self.mg.pl([cid], *FY)
            if pl["interest"] > 0:
                self.assertAlmostEqual(r["b_iscr"]["cur"], round(pl["ebitda"] / pl["interest"], 2), delta=0.011)
            self.assertAlmostEqual(r["s3_npr"]["cur"], round(pl["net_profit"] / pl["revenue"] * 100, 1), delta=0.06)
            # DSCR components tie to the income statement
            t = {x["label"]: x["value"] for x in r["s3_dscr"]["terms_cur"] if x["side"] == "num"}
            self.assertAlmostEqual(sum(t.values()), pl["net_profit"] + pl["depreciation"] + pl["interest"], delta=1)

    def test_mpbf_and_flags(self):
        for cid in self.cids:
            if self.books_from(cid) > FY[0]:
                continue                # books start after FY 25-26 (synthetic 'new this FY' company): nothing to check
            F = self.rt.figures([cid], *FY)["v"]
            r = self.R(cid)
            self.assertAlmostEqual(r["b_mpbf2"]["cur"], round(0.75 * F["c.CA"] - F["c.OCL"], 2), delta=1)
            self.assertAlmostEqual(r["b_mpbf1"]["cur"], round(0.75 * (F["c.CA"] - F["c.OCL"]), 2), delta=1)
            self.assertAlmostEqual(r["b_nayak"]["cur"], round(0.2 * F["rev_ann"], 2), delta=1)
            for x in r.values():
                if x["sec"] == "sch3" and x["change"] is not None:
                    self.assertEqual(x["flag"], abs(x["change"]) > 25, x["key"])
                if x["sec"] != "sch3":
                    self.assertFalse(x["flag"])

    def test_odd_signs_regrouped(self):
        """A supplier in debit is an advance (current asset), never a negative payable."""
        for cid in self.cids:
            b = self.rt.bs_parts([cid], FY[1])
            for k in ("payables", "receivables", "customer_adv", "supplier_adv", "wc_bank", "term_debt"):
                self.assertGreaterEqual(b["parts"].get(k, 0), -0.01, f"{cid} {k}")
            L = self.an.ledgers([cid]); bal = self.an.balances([cid], FY[1])
            adv = sum(v for lid, v in bal.items() if L[lid]["category"] == "creditors" and v > 0.5)
            self.assertAlmostEqual(b["parts"].get("supplier_adv", 0), adv, delta=1)

    def test_stock_store_priority_and_effect(self):
        if books.IS_FIXTURE:
            self.skipTest("needs a company with a Stock-in-Hand ledger (opening stock from the ledger); the synthetic books have none")
        names = {c["id"]: c["short"].lower() for c in self.wh.companies()}
        cid = next(c for c in self.cids if "delta" in names[c])
        r0 = self.R(cid)
        self.assertIsNone(r0["s3_inv"]["cur"])                      # stock at 31 Mar 2026 unknown
        self.assertFalse(self.mg.pl([cid], *FY)["gp_adjusted"])
        open_v = self.mg.stock_points(cid)[dt.date(2025, 3, 31)]      # Tally's own value (ledger)
        # tally-fetched value for 31 Mar 2026, then a manual value that must win
        self.wh.stock_set(cid, 20260331, 9000000, "tally", "test")
        self.assertEqual(self.mg.stock_source(cid, FY[1]), "tally")
        self.wh.stock_set(cid, 20260331, 10000000, "manual", "test")
        self.assertEqual(self.mg.stock_source(cid, FY[1]), "manual")
        self.assertEqual(self.mg.stock_points(cid)[FY[1]], 10000000)
        pl = self.mg.pl([cid], *FY)
        self.assertTrue(pl["gp_adjusted"])
        self.assertAlmostEqual(pl["gross_profit"], pl["gross_profit_before_stock"] + 10000000 - open_v, delta=1)
        bs = self.mg.balance_sheet([cid], FY[1], PY[1])
        self.assertAlmostEqual(bs["total"]["asset"][0], bs["total"]["liab"][0], delta=1)
        r1 = self.R(cid)
        self.assertIsNotNone(r1["s3_inv"]["cur"])
        self.assertTrue(r1["s3_npr"]["stock_ok"])
        # a manual value for the books-opening date overrides Tally's ledger value
        self.wh.stock_set(cid, 20250331, open_v + 100000, "manual", "test")
        self.assertEqual(self.mg.stock_source(cid, dt.date(2025, 3, 31)), "manual")
        self.wh.stock_set(cid, 20250331, None, "manual")
        self.assertEqual(self.mg.stock_source(cid, dt.date(2025, 3, 31)), "ledger")
        # monthly trend: adjusted only where both month-ends are known
        self.wh.stock_set(cid, 20260228, 10500000, "manual", "test")
        ms = {m["ym"]: m for m in self.mg.monthly([cid], dt.date(2026, 1, 1), dt.date(2026, 3, 31))}
        self.assertTrue(ms[202603]["stock_adj"]); self.assertFalse(ms[202602]["stock_adj"]); self.assertFalse(ms[202601]["stock_adj"])
        self.assertAlmostEqual(ms[202603]["stock_change"], -500000, delta=0.01)
        # removing the manual value falls back to the tally value
        self.wh.stock_set(cid, 20260331, None, "manual")
        self.assertEqual(self.mg.stock_source(cid, FY[1]), "tally")
        for d8 in (20260331, 20260228):
            for src in ("manual", "tally"):
                self.wh.stock_set(cid, d8, None, src)
        self.assertFalse(self.mg.pl([cid], *FY)["gp_adjusted"])

    def test_company_without_stock_ledger(self):
        cid = next(c for c in self.cids if not self.mg.has_stock_ledger(c))
        r = self.R(cid)
        self.assertIn("no stock", (r["s3_inv"]["na_cur"] or "").lower())
        bs0 = self.mg.balance_sheet([cid], FY[1], PY[1])
        self.wh.stock_set(cid, 20250331, 500000, "manual"); self.wh.stock_set(cid, 20260331, 800000, "manual")
        pl = self.mg.pl([cid], *FY)
        self.assertTrue(pl["gp_adjusted"])
        bs = self.mg.balance_sheet([cid], FY[1], PY[1])
        self.assertAlmostEqual(bs["total"]["asset"][0], bs["total"]["liab"][0], delta=1)
        # the entered books-opening stock explains that much of Tally's opening difference
        bf = self.wh.q1("SELECT books_from FROM companies WHERE id=?", (cid,))[0]
        if A.i2d(bf) == dt.date(2025, 4, 1):
            self.assertAlmostEqual(bs["difference"][0], bs0["difference"][0] + 500000, delta=1)
        self.wh.stock_set(cid, 20250331, None, "manual"); self.wh.stock_set(cid, 20260331, None, "manual")

    def test_fetch_stub_with_fake_tally(self):
        cid = self.cids[0]

        class Fake:
            timeout = 5
            def records(self, xml):
                import re
                d = re.search(r"<SVTODATE>(\d+)", xml).group(1)
                if d == "20250630":
                    raise TimeoutError("slow")
                pt = dt.datetime.strptime(d, "%Y%m%d").strftime("%d-%b-%y") if d != "20250731" else "30-Jun-25"
                return iter([{"N": "Stock-in-Hand", "C": "-%d" % (int(d) % 10000 * 100), "PT": pt}])
        out = S.fetch_closing_stock("X", [dt.date(2025, 4, 30), 20250531, 20250630, 20250731], client=Fake(), wh=self.wh, cid=cid, pause=0)
        self.assertEqual([o["value"] for o in out], [43000.0, 53100.0, None, None])
        self.assertIn("slow", out[2]["error"]); self.assertIn("instead of", out[3]["error"])
        self.assertEqual(self.mg.stock_source(cid, dt.date(2025, 4, 30)), "tally")
        self.wh.stock_set(cid, 20250430, 1.0, "manual")
        self.assertEqual(self.mg.stock_points(cid)[dt.date(2025, 4, 30)], 1.0)
        for d8 in (20250430, 20250531):
            self.wh.stock_set(cid, d8, None, "manual"); self.wh.stock_set(cid, d8, None, "tally")

    def test_speed_and_shape(self):
        import time
        allc = self.cids
        t0 = time.time()
        s = self.rt.sheet(allc, FY, PY)
        self.assertLess(time.time() - t0, 5)
        self.assertEqual(len({r["key"] for r in s["ratios"]}), len(R.SPECS))
        json.dumps(s)

    def test_qa_routing(self):
        import qa3
        for q, k in (("current ratio last fy", "Current ratio"), ("DSCR", "DSCR"), ("debt equity ratio", "Debt-equity"),
                     ("TOL/TNW last year", "TOL / TNW"), ("MPBF", "MPBF"), ("interest coverage", "Interest coverage")):
            r = qa3.answer(q, self.an, self.cids[:1], T)
            self.assertEqual(r["intent"], "ratio", q)
            self.assertIn(k.lower(), r["headline"].lower(), q)
        self.assertNotEqual(qa3.answer("current month sales", self.an, self.cids[:1], T)["intent"], "ratio")


class TestHttp(unittest.TestCase):
    """Only when the dashboard is running on this computer (127.0.0.1:8766)."""
    URL = "http://127.0.0.1:8766"          # setUp: the running dashboard, else a throw-away one on the test books

    def setUp(self):
        self.URL = books.url()
        try:
            urllib.request.urlopen(self.URL + "/api/version", timeout=2).read()
        except Exception:
            self.skipTest("dashboard not running")

    def post(self, path, body, hdr=True):
        rq = urllib.request.Request(self.URL + path, data=json.dumps(body).encode(), method="POST",
                                    headers=dict({"Content-Type": "application/json"}, **({"X-MIS": "1"} if hdr else {})))
        try:
            with urllib.request.urlopen(rq, timeout=10) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, {}

    def test_post_guard_and_validation(self):
        self.assertEqual(self.post("/api/mgmt/stock", {"company_id": books.cid("main", 5), "as_of": "2025-04-30", "value": 1}, hdr=False)[0], 403)
        self.assertFalse(self.post("/api/mgmt/stock", {"company_id": books.cid("main", 5), "as_of": "2025-04-15", "value": 1})[1]["ok"])
        self.assertFalse(self.post("/api/mgmt/stock", {"company_id": books.cid("main", 5), "as_of": "2025-04-30", "value": "abc"})[1]["ok"])
        self.assertFalse(self.post("/api/mgmt/stock", {"company_id": 999, "as_of": "2025-04-30", "value": 1})[1]["ok"])
        st = json.loads(urllib.request.urlopen(self.URL + "/api/mgmt/ratios?c=%s&" % books.cid("main", 5) + "mode=ytd&month=2026-03").read())
        self.assertEqual(len(st["ratios"]), len(R.SPECS))


if __name__ == "__main__":
    unittest.main(verbosity=1)
