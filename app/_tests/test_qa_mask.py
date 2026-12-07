# -*- coding: utf-8 -*-
"""P4-1: the masker. For many generated questions over the synthetic masters, no master name and no amount-like
digit run survives; relative periods stay; unclear names ask "did you mean X or Y?".
Run:  python _tests/test_qa_mask.py"""
import itertools, os, re, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, HERE)
import books  # noqa: E402
import qa_mask as QM, warehouse as W  # noqa: E402

PH = re.compile(r"\b(?:COMPANY|PARTY|LEDGER|ITEM|PERSON|AMOUNT|DATE)_\d+\b")
TEMPLATES = ["How much does {p} owe us?", "kitna paisa {p} se aana hai", "Sales to {p} in the last 3 months",
             "Show bills of {p} above ₹{a}", "Did {p} pay {a} on {d}?", "{p} ka balance batao",
             "Which customers owe more than {a} lakh for over 60 days?", "Sales of {i} this month",
             "{i} kitna bika {d} ko", "Top 10 items in {c} for FY 2025-26", "Expenses of {c} from {d} to {d2}",
             "Payments made by {per} last week", "Compare {p} and {i} for Rs. {a}"]
AMOUNTS = ["5,00,000", "12345.50", "2.5", "75000", "1"]
DATES = ["2026-11-20", "20/11/2026", "20 Nov 2026", "Nov 2026", "5th March"]


class Mask(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not books.IS_FIXTURE:
            raise unittest.SkipTest("needs the synthetic books")
        cls.m = QM.masters_from(W.Warehouse(books.DB), people=["Owner Person", "Asha Rao"])
        cls.mk = QM.Masker(cls.m)

    def leaks(self, text, names):
        low = text.lower()
        bad = [n for n in names if QM.core(n) and QM.core(n) in QM.norm(low)]
        for n in names:                                     # distinctive words of a name must go too
            for t in QM.core(n).split():
                if len(t) >= 4 and t not in QM.COMMON and re.search(rf"\b{re.escape(t)}\b", QM.norm(low)):
                    bad.append(f"{n} ({t})")
        return bad

    def test_generated_questions(self):
        parties = self.m["PARTY"][:25]
        items = sorted(set(self.m["ITEM"]) - {"Plywood 12mm", "Plywood 18mm"})       # those two are ambiguous alone
        n = 0
        for t, p, a, d in itertools.product(TEMPLATES, parties, AMOUNTS, DATES[:3]):
            q = t.format(p=p, a=a, d=d, d2=DATES[3], i=items[n % len(items)], c=self.m["COMPANY"][n % 3],
                         per="Asha Rao")
            r = self.mk.mask(q)
            n += 1
            self.assertIsNone(r["clarify"], q)
            s = r["masked"]
            self.assertEqual(self.leaks(s, self.m["PARTY"] + self.m["ITEM"] + self.m["COMPANY"] + ["Asha Rao"]), [], (q, s))
            self.assertFalse(re.search(r"\d", PH.sub("", s)), (q, s))          # no digits outside placeholders
            for k, v in r["map"].items():                                     # every placeholder maps back
                self.assertIn(k, s)
                self.assertIn(v, q)
        self.assertGreater(n, 900)

    def test_examples(self):
        r = self.mk.mask("Sales to Delta Traders in the last 3 months above ₹5,00,000 since 2026-04-01")
        self.assertEqual(r["masked"], "Sales to PARTY_1 in the last three months above AMOUNT_1 since DATE_1")
        self.assertEqual(r["map"], {"PARTY_1": "Delta Traders", "AMOUNT_1": "₹5,00,000", "DATE_1": "2026-04-01"})
        r = self.mk.mask("Delta ne kitna diya last month? Delta Traders ka balance")
        self.assertEqual(r["masked"], "PARTY_1 ne kitna diya last month? PARTY_1 ka balance")
        r = self.mk.mask("cash balance this year and rent last quarter")      # generic words stay
        self.assertEqual(r["masked"], "cash balance this year and rent last quarter")
        self.assertEqual(r["map"], {})
        r = self.mk.mask("acme trading sales today")                          # company, any case
        self.assertTrue(r["masked"].startswith("COMPANY_1"), r)
        r = self.mk.mask("Who owes us more than 1 lakh for over 60 days?")
        self.assertEqual(r["masked"], "Who owes us more than AMOUNT_1 for over sixty days?")

    def test_ambiguous_name_asks(self):
        r = self.mk.mask("plywood sales this month")
        self.assertIsNone(r["masked"])
        self.assertTrue({"Plywood 12mm", "Plywood 18mm"} <= set(r["clarify"]["options"]), r)   # (and the party Alpha Plywood)
        self.assertTrue(r["clarify"]["question"].startswith("Did you mean "))
        mk = QM.Masker({"PARTY": ["Alpha Plywood", "Alpha Traders"]})
        r = mk.mask("dues of Alpha")
        self.assertEqual(r["clarify"]["options"], ["Alpha Plywood", "Alpha Traders"])
        self.assertEqual(mk.mask("dues of Alpha Traders")["masked"], "dues of PARTY_1")

    def test_fuzzy_typo(self):
        r = self.mk.mask("how much does Epsilon Bulders owe")                 # typo still matched
        self.assertEqual(r["masked"], "how much does PARTY_1 owe")
        self.assertEqual(r["map"]["PARTY_1"], "Epsilon Builders")


if __name__ == "__main__":
    unittest.main()
