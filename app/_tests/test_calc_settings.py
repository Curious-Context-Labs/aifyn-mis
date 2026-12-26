# -*- coding: utf-8 -*-
"""P2-1: per-client calculation settings ("How figures are worked out").
Run:  python _tests/test_calc_settings.py

On a copy of the synthetic books: with no settings file every figure is today's; each wired setting moves its
figure the right way when flipped (install-wide and per company); a change is a new cache key; bad values are
refused; books without the stock capability show expiry as not available."""
import datetime as dt, json, os, shutil, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, HERE)
import books  # noqa: E402
import analytics as A, calc_settings as CS, mgmt as MG, parties as PT, ratios as RA, ux as UXmod, warehouse as W  # noqa: E402

T = dt.date.fromisoformat(books.FIXTURE_TODAY)


class CalcSettingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not books.IS_FIXTURE:
            raise unittest.SkipTest("needs the synthetic books")
        cls.tmp = tempfile.mkdtemp(prefix="miscalc_")
        db = os.path.join(cls.tmp, "books.db")
        shutil.copy(books.DB, db)
        cls.wh = W.Warehouse(db)
        cls.path = os.path.join(cls.tmp, "data", "calc_settings.json")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def engines(self, calc=True):
        an = A.Analytics(self.wh)
        if calc:
            an.calc = CS.CalcSettings(self.path)
        mgm = MG.Mgmt(an)
        ux = UXmod.UX(an, mgm, RA.Ratios(mgm), self.wh)
        return an, PT.Parties(an, mgm, ux)

    def setUp(self):
        if os.path.exists(self.path):
            os.remove(self.path)
        self.cids = [c["id"] for c in self.wh.companies()]
        self.main = books.cid("main")

    def test_defaults_are_todays_figures(self):
        a0, p0 = self.engines(calc=False)
        a1, p1 = self.engines()
        d1, d2 = dt.date(2026, 4, 1), T
        for cids in ([self.main], self.cids):
            self.assertEqual(a0.pl(cids, d1, d2), a1.pl(cids, d1, d2))
            for side in ("rec", "pay"):
                self.assertEqual(p0.summary(cids, T, side), p1.summary(cids, T, side))
        self.assertEqual(a1.version(), a0.version())     # no settings file -> same cache key as before
        self.assertFalse(os.path.exists(self.path))

    def test_gst_including_sales(self):
        an, _ = self.engines()
        d1, d2 = dt.date(2026, 4, 1), T
        ex = an.pl([self.main], d1, d2)
        v0 = an.version()
        an.calc.save({"gst_in_sales": "including"})
        self.assertNotEqual(an.version(), v0)
        inc = an.pl([self.main], d1, d2)
        self.assertGreater(inc["sales"], ex["sales"])                       # GST-inclusive > exclusive
        self.assertEqual(inc["net_profit_before_stock"], ex["net_profit_before_stock"])   # profit unchanged
        self.assertEqual(inc["gross_profit_before_stock"], ex["gross_profit_before_stock"])
        # per company: only the company set to "including" moves
        an.calc.save({"gst_in_sales": None})
        other = [c for c in self.cids if c != self.main][0]
        an.calc.save({"gst_in_sales": "including"}, company_id=other)
        self.assertEqual(an.pl([self.main], d1, d2), ex)
        both_ex = A.Analytics(self.wh).pl([self.main, other], d1, d2)["sales"]
        self.assertGreater(an.pl([self.main, other], d1, d2)["sales"], both_ex)

    def test_overdue_after_days(self):
        an, pt = self.engines()
        base = {s: pt.summary([self.main], T, s) for s in ("rec", "pay")}
        self.assertNotIn("overdue_days", base["rec"])
        prev = None
        for days in (180, 90, 60, 30):
            an.calc.save({"overdue_after_days": days})
            for side in ("rec", "pay"):
                s = pt.summary([self.main], T, side)
                self.assertEqual(s["total"], base[side]["total"])           # what is owed does not change
                self.assertLessEqual(s["overdue"], s["total"] + 0.01)
                if days == 90:
                    self.assertEqual(s["overdue"], base[side]["overdue"])
                    self.assertNotIn("overdue_days", s)
                else:
                    self.assertEqual(s["overdue_days"], days)
            rec = pt.summary([self.main], T, "rec")["overdue"]
            if prev is not None:
                self.assertGreaterEqual(rec, prev)                         # shorter period -> more is overdue
            prev = rec
        self.assertGreater(prev, base["rec"]["overdue"])                    # 30 days catches more than 90 here

    def test_company_override_and_combined_view(self):
        c = CS.CalcSettings(self.path)
        c.save({"overdue_after_days": 60})
        c.save({"overdue_after_days": 30}, company_id=self.main)
        self.assertEqual(c.get("overdue_after_days", self.main), 30)
        others = [x for x in self.cids if x != self.main]
        self.assertEqual(c.get("overdue_after_days", others[0]), 60)
        self.assertEqual(c.for_cids("overdue_after_days", others), 60)
        self.assertEqual(c.for_cids("overdue_after_days", self.cids), 60)   # disagree -> install default
        c.save({"overdue_after_days": ""}, company_id=self.main)           # back to the default
        self.assertEqual(c.load()["companies"], {})

    def test_bad_values_refused(self):
        c = CS.CalcSettings(self.path)
        for vals in ({"overdue_after_days": 45}, {"gst_in_sales": "maybe"}, {"nope": 1},
                     {"financial_year_start_month": 13}, {"expiry_window_days": 0}):
            with self.assertRaises(ValueError):
                c.save(vals)
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w") as f:                                    # a hand-edited bad file is ignored
            json.dump({"defaults": {"overdue_after_days": 7, "gst_in_sales": "including"}}, f)
        self.assertEqual(c.get("overdue_after_days"), 90)
        self.assertEqual(c.get("gst_in_sales"), "including")
        with open(self.path, "w") as f:
            f.write("not json")
        self.assertEqual(c.get("gst_in_sales"), "excluding")

    def test_public_and_expiry(self):
        c = CS.CalcSettings(self.path)
        p = c.public(self.wh.companies())
        self.assertEqual(p["defaults"], CS.DEFAULTS)
        self.assertEqual(set(p["wired"]), {"gst_in_sales", "overdue_after_days", "expiry_window_days"})
        for co in self.wh.companies():                                     # Tally books have no stock capability
            self.assertEqual(p["notes"][str(co["id"])]["expiry_window_days"], CS.NO_EXPIRY)
        p = c.public([{"id": 9, "capabilities": "accounts,stock"}])
        self.assertEqual(p["notes"], {})


if __name__ == "__main__":
    unittest.main()
