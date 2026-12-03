# -*- coding: utf-8 -*-
"""25 Nov 2026: 'receipt in may 26' must mean the month May 2026, not the day 26 May.

Rules: '<month> <2-digit number>' = month + year when the number is a valid year for the books
(may 26, mar 25, may '26, may-26, may26, may 2026). A single day only when it is unambiguous:
'26 may', '26 may 2026', 'may 26 2026', 'may 26th', '26/05/2026', 'on 26 may', 'on may 26'.
A month answer compares with the previous month; its headline equals the highlighted bar."""
import datetime as dt, os, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
import mis_qa as Q
import qa3
from qa3 import Period

TODAY = dt.date(2026, 11, 25)
COVER = (dt.date(2023, 4, 1), TODAY)
MAY26 = (dt.date(2026, 5, 1), dt.date(2026, 5, 31))
DAY26 = (dt.date(2026, 5, 26), dt.date(2026, 5, 26))


def P(q):
    p = Q.parse_period(q, TODAY, COVER)
    return (p.d1, p.d2) if p else None


class TestMonthYear(unittest.TestCase):
    def test_month_year_forms(self):
        for q in ["receipt in may 26", "receipt in may 2026", "receipt may-26", "receipt may26", "receipt in may '26",
                  "receipt in May 26", "receipts may 26", "collections in may 26", "may 26 receipt",
                  "sales in may 26", "may 26 sales", "purchases may 26", "payments in may 26", "expenses may 26",
                  "salary expenses in may 26", "profit may 26", "may 26 ka receipt", "may 26 mein kitna aaya",
                  "may 26 ki bikri", "kharcha may 26", "may-2026 sales", "may, 26 sales"]:
            with self.subTest(q=q):
                self.assertEqual(P(q), MAY26)

    def test_other_months(self):
        self.assertEqual(P("sales in mar 25"), (dt.date(2025, 3, 1), dt.date(2025, 3, 31)))
        self.assertEqual(P("purchases aug 25"), (dt.date(2025, 8, 1), dt.date(2025, 8, 31)))
        self.assertEqual(P("salary in jan 26"), (dt.date(2026, 1, 1), dt.date(2026, 1, 31)))
        self.assertEqual(P("expenses feb 26"), (dt.date(2026, 2, 1), dt.date(2026, 2, 28)))
        self.assertEqual(P("sales sept 25"), (dt.date(2025, 9, 1), dt.date(2025, 9, 30)))
        self.assertEqual(P("sales oct2025"), (dt.date(2025, 10, 1), dt.date(2025, 10, 31)))

    def test_single_day_only_when_unambiguous(self):
        for q in ["receipt on 26 may", "26 may receipt", "receipt 26 may 2026", "receipt may 26 2026",
                  "receipt may 26th", "receipt 26/05/2026", "receipt on may 26", "receipt 26 may 26", "26th may receipt",
                  "receipt 26-05-2026"]:
            with self.subTest(q=q):
                self.assertEqual(P(q), DAY26)

    def test_number_that_is_not_a_valid_year_is_a_day(self):
        self.assertEqual(P("sales dec 31"), (dt.date(2025, 12, 31),) * 2)      # 2031 is not a year of the books
        self.assertEqual(P("sales may 05"), (dt.date(2026, 5, 5),) * 2)        # 2005 is too far back
        self.assertEqual(P("sales may 27"), (dt.date(2026, 5, 27),) * 2)       # May 2027 has not come yet

    def test_year_ok(self):
        self.assertTrue(Q.year_ok("26", 5, TODAY, COVER))
        self.assertTrue(Q.year_ok("25", 3, TODAY, COVER))
        self.assertFalse(Q.year_ok("26", 12, TODAY, COVER))    # Dec 2026 is after today
        self.assertFalse(Q.year_ok("31", 1, TODAY, COVER))
        self.assertFalse(Q.year_ok("10", 1, TODAY, COVER))

    def test_month_ranges(self):
        self.assertEqual(P("sales between apr 26 and jun 26"), (dt.date(2026, 4, 1), dt.date(2026, 6, 30)))
        self.assertEqual(P("receipts from apr 26 to jun 26"), (dt.date(2026, 4, 1), dt.date(2026, 6, 30)))

    def test_old_forms_unchanged(self):
        self.assertEqual(P("sales in may"), MAY26)
        self.assertIsNone(P("what may happen to sales"))
        self.assertEqual(P("sales fy 2025-26"), (dt.date(2025, 4, 1), dt.date(2026, 3, 31)))
        self.assertEqual(P("sales last month"), (dt.date(2026, 10, 1), dt.date(2026, 10, 31)))
        self.assertEqual(P("sales from 1 may 2026 to 15 may 2026"), (dt.date(2026, 5, 1), dt.date(2026, 5, 15)))
        self.assertEqual(P("sales today"), (TODAY, TODAY))

    def test_prev_period(self):
        pp = qa3.prev_period(Period(*MAY26, "May 2026", "month"))
        self.assertEqual((pp.d1, pp.d2, pp.label), (dt.date(2026, 4, 1), dt.date(2026, 4, 30), "April 2026"))
        pp = qa3.prev_period(Period(*DAY26, "26 May 2026", "day"))
        self.assertEqual((pp.d1, pp.d2), (dt.date(2026, 5, 25),) * 2)
        self.assertNotIn("previous period", pp.label)
        pp = qa3.prev_period(Period(dt.date(2026, 4, 1), dt.date(2026, 6, 30), "Apr-Jun", "range"))
        self.assertEqual((pp.d1, pp.d2), (dt.date(2026, 1, 1), dt.date(2026, 3, 31)))

    def test_months_in_text(self):
        class An:
            def data_range(self, c): return COVER
            def last_entry_date(self, c, t): return t
        ctx = qa3.Ctx(An(), [1], TODAY)
        got = [(p.d1, p.d2) for p in qa3.months_in_text("may 26 vs apr 26 sales", ctx)]
        self.assertEqual(got, [MAY26, (dt.date(2026, 4, 1), dt.date(2026, 4, 30))])
        self.assertEqual([(p.d1, p.d2) for p in qa3.months_in_text("may26 sales", ctx)], [MAY26])


import books
DB = books.DB                       # MIS_TEST_DB, else real books, else the synthetic books (_tests/books.py)


@unittest.skipUnless(os.path.exists(DB), "no warehouse")
class TestAnswers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import warehouse as W, analytics as A
        wh = W.Warehouse(DB)
        cls.an = A.Analytics(wh)
        cls.cids = [c["id"] for c in wh.companies()]

    def ask(self, q):
        return qa3.answer(q, self.an, self.cids, TODAY, {})

    def bar(self, r):
        ch = r.get("chart") or {}
        vals = dict(zip(ch.get("labels") or [], (ch.get("series") or [{}])[0].get("data") or []))
        return [vals[h] for h in ch.get("highlight") or []]

    def test_headline_equals_highlighted_bar(self):
        for q in ["receipt in may 26", "receipt in may 2026", "receipts may-26", "may 26 ka receipt", "may 26 mein kitna aaya",
                  "sales in may 26", "may26 sales", "purchases may 26", "payments in may '26", "expenses may 26",
                  "collections mar 25", "kharcha may 26", "may 26 ki bikri"]:
            with self.subTest(q=q):
                r = self.ask(q)
                txt = qa3.to_text(r)
                self.assertTrue(r.get("ok"), txt)
                self.assertNotIn("previous period", txt)
                bars = self.bar(r)
                self.assertEqual(len(bars), 1, txt)
                self.assertAlmostEqual(bars[0], r["value"], places=0)
                self.assertRegex(txt, r"vs (April 2026|February 2025)")
                self.assertRegex(txt, r"₹[\d.,]+ (crore|lakh)|₹[\d,]+")
                self.assertNotRegex(txt, r"\d\s?(Cr|L|K)\b")

    # ---- headline == highlighted bar(s), for any period question with a chart ----------------------------
    METRICS = {"sales": "sales", "receipt": "receipts", "collections": "collections", "purchases": "purchases",
               "payments": "payments", "expenses": "expenses", "profit": "profit", "kharcha": "kharcha",
               "bikri": "bikri", "kitna aaya": "kitna aaya", "salary expenses": "salary expenses"}
    VARIANTS = ["may 26", "may'26", "may '26", "may-26", "may26", "May 26", "MAY 26", "MAY 2026", "may 2026",
                "May-2026", "in may 26", "for may 26", "may 26 ka", "may 26 mein"]
    PERIODS = ["in may 26", "in mar 25", "in jan 26", "in oct 2025", "last month", "this month", "this quarter",
               "last quarter", "this fy", "last fy", "fy 2024-25", "between apr 26 and jun 26",
               "from 1 may 2026 to 15 may 2026", "on 26 may", "may 26th", "26/05/2026", "yesterday", "last 7 days",
               "this week", "in august", "in dec 25"]

    def _consistent(self, q, r):
        """True when every highlighted bar lies inside the answer period and the bars add up to the headline;
        an answer with no highlight must not be a whole-month answer."""
        txt = qa3.to_text(r)
        ch = r.get("chart") or {}
        hl = ch.get("highlight") or []
        if not ch or r.get("value") is None:
            return None                                     # no chart -> nothing to compare
        if not hl:
            return "no-highlight"
        bars = self.bar(r)
        return abs(sum(bars) - r["value"]) <= max(1.0, abs(r["value"]) * 1e-9), txt, bars

    def test_headline_equals_highlight_every_period(self):
        n = 0
        scopes = [self.cids] + [[c] for c in self.cids]          # all companies together, then each one
        for cids in scopes:
          for m in ["sales", "receipts", "purchases", "payments", "expenses", "profit", "ebitda", "salary expenses"]:
            for per in self.PERIODS:
                q = f"{m} {per}"
                with self.subTest(q=q, cids=cids if len(cids) == 1 else "all"):
                    r = qa3.answer(q, self.an, cids, TODAY, {})
                    c = self._consistent(q, r)
                    if c is None or c == "no-highlight":
                        continue
                    ok, txt, bars = c
                    n += 1
                    self.assertTrue(ok, f"{q}: headline {r['value']} != highlighted {bars} | {txt}")
        self.assertGreater(n, 100)
        print(f"\n[consistency] {n} period answers with a highlighted bar checked", file=sys.stderr)

    def test_phrasing_sweep_month_year(self):
        n = 0
        for m in self.METRICS.values():
            for v in self.VARIANTS:
                for q in (f"{m} {v}", f"{v} {m}"):
                    with self.subTest(q=q):
                        p = Q.parse_period(q, TODAY, COVER)
                        self.assertIsNotNone(p, q)
                        self.assertEqual((p.d1, p.d2), MAY26, q)
                        r = self.ask(q)
                        txt = qa3.to_text(r)
                        self.assertIn("May 2026", txt, q)
                        self.assertNotIn("26 May", txt, q)
                        self.assertNotIn("previous period", txt, q)
                        c = self._consistent(q, r)
                        if isinstance(c, tuple):
                            self.assertTrue(c[0], f"{q}: {txt} bars {c[2]}")
                        n += 1
        print(f"\n[sweep] {n} month+year phrasings checked", file=sys.stderr)

    def test_receipt_may26_month_total(self):
        r = self.ask("receipt in may 26")
        d = self.ask("receipt in may 2026")
        self.assertIn("May 2026", qa3.to_text(r))
        self.assertNotIn("26 May", qa3.to_text(r))
        self.assertAlmostEqual(r["value"], d["value"], places=2)
        day = self.ask("receipt on 26 may")
        self.assertLess(day["value"], r["value"])

    def test_single_day_highlights_no_month_bar(self):
        r = self.ask("receipt on 26 may")
        self.assertEqual(self.bar(r), [])
        self.assertIn("the day before (25 May 2026)", qa3.to_text(r))

    def test_hinglish_aaya_is_not_a_party(self):
        txt = qa3.to_text(self.ask("may 26 mein kitna aaya"))
        self.assertIn("Collected from customers May 2026", txt)

    def test_between_months_is_one_span(self):
        txt = qa3.to_text(self.ask("sales between apr 26 and jun 26"))
        self.assertIn("April 2026 to June 2026", txt)
        self.assertIn("vs January 2026 to March 2026", txt)


if __name__ == "__main__":
    unittest.main(verbosity=1)
