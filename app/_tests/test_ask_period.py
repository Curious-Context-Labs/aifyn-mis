# -*- coding: utf-8 -*-
"""Dashboard period is the default for Q&A only when the question names no date."""
import datetime as dt, os, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import qa3
from qa3 import Period

TODAY = dt.date(2026, 11, 10)
LFY = Period(dt.date(2025, 4, 1), dt.date(2026, 3, 31), "last FY (FY 25-26)", "fy")


class DummyAn:
    def data_range(self, cids):
        return dt.date(2024, 4, 1), TODAY

    def last_entry_date(self, cids, today):
        return today


def ctx(default=None):
    return qa3.Ctx(DummyAn(), [1], TODAY, default_period=default)


class TestAskPeriod(unittest.TestCase):
    def test_bank_uses_dashboard_last_fy(self):
        p, has = qa3.get_period("bank", ctx(LFY), "day")
        self.assertFalse(has)
        self.assertEqual(p.d2, dt.date(2026, 3, 31))
        self.assertEqual(min(p.d2, TODAY), dt.date(2026, 3, 31))

    def test_explicit_today_overrides_dashboard(self):
        p, has = qa3.get_period("bank today", ctx(LFY), "day")
        self.assertTrue(has)
        self.assertEqual(p.d2, TODAY)

    def test_explicit_last_fy_still_works(self):
        p, has = qa3.get_period("bank last FY", ctx(LFY), "day")
        self.assertTrue(has)
        self.assertEqual(p.d1, dt.date(2025, 4, 1))
        self.assertEqual(p.d2, dt.date(2026, 3, 31))

    def test_no_dashboard_period_bank_is_today(self):
        p, has = qa3.get_period("bank", ctx(None), "day")
        self.assertFalse(has)
        self.assertEqual(p.d2, TODAY)

    def test_sales_uses_dashboard_last_fy(self):
        p, has = qa3.get_period("sales", ctx(LFY), "fytd")
        self.assertFalse(has)
        self.assertEqual((p.d1, p.d2), (LFY.d1, LFY.d2))

    def test_sales_without_dashboard_is_this_fy(self):
        p, has = qa3.get_period("sales", ctx(None), "fytd")
        self.assertFalse(has)
        self.assertEqual(p.d1, dt.date(2026, 4, 1))
        self.assertEqual(p.d2, TODAY)


if __name__ == "__main__":
    unittest.main()
