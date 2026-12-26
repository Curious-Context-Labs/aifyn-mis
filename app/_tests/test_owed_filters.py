# -*- coding: utf-8 -*-
"""Questions the rules used to misread: amount / days filters on dues, "kisko paise dene hain", and "sale and
collection" together. Checked against the ageing report and the single questions on the synthetic books."""
import datetime as dt, os, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import books  # noqa: E402
import analytics as A, qa3, warehouse as W  # noqa: E402

OLDER = {30: ("31-60", "61-90", "91-180", "180+"), 60: ("61-90", "91-180", "180+"), 90: ("91-180", "180+"), 180: ("180+",)}


class ParseFilters(unittest.TestCase):
    def test_parse(self):
        for q, want in {
            "Who owes us more than 1 lakh for over 60 days?": {"min": 1e5, "days": 60},
            "who owes us more than 50k": {"min": 5e4}, "above Rs. 1,50,000": {"min": 150000.0},
            "1.5 crore se zyada kisne dena hai": {"min": 1.5e7}, "60 din se purana": {"days": 60},
            "older than 2 months": {"days": 60}, "less than 10,000": {"max": 1e4}, "2 lakh se kam": {"max": 2e5},
            "who owes us": {}, "top 10 customers": {}, "more than 5": None, "less than 30 days": None,
        }.items():
            self.assertEqual(qa3.parse_filters(q), want, q)


@unittest.skipUnless(books.IS_FIXTURE, "needs the synthetic books")
class Answers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.an = A.Analytics(W.Warehouse(books.DB))
        cls.cids = [c["id"] for c in cls.an.wh.companies()]
        cls.today = dt.date.fromisoformat(books.FIXTURE_TODAY)

    def ask(self, q):
        return qa3.answer(q, self.an, self.cids, self.today)

    def test_older_part_matches_the_ageing_report(self):
        ctx = qa3.Ctx(self.an, self.cids, self.today)
        for kind in ("debtors", "creditors"):
            b = self.an.aging(self.cids, self.today, kind)["buckets"]
            for days, names in OLDER.items():
                v = qa3.ans_owed_filtered("", ctx, kind, {"days": days})["value"]
                self.assertAlmostEqual(v, sum(b[n] for n in names), delta=20, msg=f"{kind} {days}")

    def test_amount_and_days(self):
        want = {}
        for p in self.an.aging(self.cids, self.today, "debtors")["parties"]:
            old = sum(p["buckets"][n] for n in OLDER[60])
            if old > 100000:
                want[p["id"]] = old
        r = self.ask("Who owes us more than 1 lakh for over 60 days?")
        self.assertTrue(want)
        self.assertAlmostEqual(r["value"], sum(want.values()), delta=20)
        self.assertIn(f"across {len(want)} parties", r["headline"])

    def test_amount_only(self):
        items = self.an.positions(self.cids, self.today)["payables"]["items"]
        r = self.ask("whom do we owe more than 2 lakh")
        self.assertAlmostEqual(r["value"], sum(i["bal"] for i in items if i["bal"] > 200000), delta=1)
        self.assertTrue(self.ask("receivables over 100 crore")["headline"].startswith("No customer owes us"))

    def test_direction_in_hinglish(self):
        for q, intent in {"kisko paise dene hain": "payables", "kisko paisa dena hai": "payables",
                          "kisse paise lene hain": "receivables", "1 lakh se zyada kisne dena hai": "receivables",
                          "kitna paisa bank mein hai": "cash_bank"}.items():
            self.assertEqual(self.ask(q)["intent"], intent, q)

    def test_sale_and_collection(self):
        for q, when in {"today's sale and collection": "today", "aaj ki sale aur collection": "today",
                        "collection and sales last month": "last month", "sale and collection": "this month"}.items():
            r = self.ask(q)
            self.assertEqual(r["intent"], "sales_collections", q)
            self.assertEqual([x["value"] for x in r["rows"]],
                             [self.ask(f"sales {when}")["value"], self.ask(f"collection {when}")["value"]], q)


if __name__ == "__main__":
    unittest.main(verbosity=1)
