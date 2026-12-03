# -*- coding: utf-8 -*-
"""Standing rule: any cash / bank question lists cash in hand AND every bank account
separately, CC/OD separately, with the total (company tags when 2+ companies).
Also guards the dashboard layout fixes (ask bar never covers the footer).  Run from app/."""
import datetime as dt, os, re, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.dirname(HERE); sys.path.insert(0, APP)
import warehouse as W, analytics as A, qa3
import books

DB = books.DB                       # real books if present, else the synthetic books (_tests/books.py)
T = dt.date(2026, 11, 17)
PHRASES = ["cash today", "cash balance", "cash position", "bank balance", "bank balances", "cash in hand",
           "how much cash do we have", "cash and bank", "cash", "liquidity position", "kitna paisa hai bank mein",
           "cash & bank balance", "how much money do we have", "petty cash", "cash position as on 31 march 2026"]


@unittest.skipUnless(os.path.exists(DB), "no warehouse")
class TestCashBank(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.an = A.Analytics(W.Warehouse(DB))
        cls.all = [c["id"] for c in cls.an.wh.companies()]

    def check(self, q, cids):
        r = qa3.answer(q, self.an, cids, T)
        self.assertEqual(r["intent"], "cash_bank", q)
        d = T if "31 march" not in q else dt.date(2026, 3, 31)
        pos = self.an.positions(cids, d)
        want = {i["id"] for i in pos["cash_bank"]["items"] + pos["od"]["items"] if abs(i["bal"]) >= 0.5}
        items = [x for x in r["rows"] if not x.get("heading") and x.get("section") not in ("ref", "fd")]    # FDs: own section beside cash
        self.assertEqual({x["id"] for x in items}, want, f"every cash, bank and CC/OD ledger listed: {q}")
        secs = {x["section"] for x in items}
        self.assertIn("cash", secs, q)
        if any(i.get("kind") in ("bank", "od") and abs(i["bal"]) >= 0.5 for i in pos["cash_bank"]["items"] + pos["od"]["items"]):
            self.assertTrue(secs & {"bank", "od"}, q)
        if len(cids) == 1:
            self.assertEqual([x["label"] for x in r["rows"] if x.get("heading")][:2], ["Cash in hand", "Bank accounts"], q)
        tot = r["totals"]
        self.assertAlmostEqual(sum(x["value"] for x in items), tot["net"], delta=1, msg=q)
        self.assertAlmostEqual(tot["cash"] + tot["bank"] + tot["od"], tot["net"], delta=1)
        # Cash & bank = cash in hand + banks in credit; CC / OD used is borrowing, shown separately, never netted
        trow = [x for x in r["rows"] if x.get("total") and x.get("section") != "cbfd"]
        self.assertEqual(len(trow), 1, "one total line"); self.assertAlmostEqual(trow[0]["value"], tot["cash"] + tot["bank"], delta=1)
        # t255: fixed deposits beside cash & bank - own section + 'Cash, bank & FDs' total, never inside the cash total
        fdr = [x for x in r["rows"] if x.get("section") == "fd" and not x.get("heading")]
        cb_fd = [x for x in r["rows"] if x.get("section") == "cbfd"]
        fd_t = pos["fixed_deposits"]["total"] if not re.search(r"in hand|petty", q) else 0
        if fd_t >= 0.5:
            self.assertEqual({x["id"] for x in fdr}, {i["id"] for i in pos["fixed_deposits"]["items"]}, q)
            self.assertEqual(len(cb_fd), 1, q); self.assertAlmostEqual(cb_fd[0]["value"], tot["total"] + fd_t, delta=1)
            self.assertAlmostEqual(tot["cash_bank_fd"], tot["total"] + fd_t, delta=1)
        else:
            self.assertFalse(fdr or cb_fd, q)
        self.assertAlmostEqual(tot["total"], tot["cash"] + tot["bank"], delta=1)
        self.assertGreaterEqual(tot["od_used"], -0.01)
        self.assertTrue(all(x["value"] > 0 for x in items if x["section"] == "bank"), "an overdrawn bank / CC is never in the bank section")
        labels = [t["label"] for t in r["summary_tiles"]]
        self.assertEqual(labels[:3], ["Cash in hand", "Bank", "Total cash & bank"])
        if tot["od_used"] >= 0.5:
            self.assertEqual(labels[3], "CC / OD used"); self.assertIn("cc / od used", r["headline"].lower())
        hl = r["headline"].lower()
        self.assertIn("cash in hand", hl, q); self.assertIn("bank", hl, q)
        self.assertTrue("total" in hl or hl.startswith("cash & bank"), q)
        return r, items

    def test_single_company_all_phrasings(self):
        for cid in self.all:
            for q in PHRASES:
                self.check(q, [cid])

    def test_cash_today_delta_lists_banks_and_ccod(self):
        r, items = self.check("cash today", [books.cid("main", 5)])
        self.assertTrue(r["headline"].startswith("Cash & bank today"))
        self.assertIn("od", {x["section"] for x in items})
        self.assertGreaterEqual(sum(1 for x in items if x["section"] == "bank"), books.pick(3, 2))   # synthetic books: two banks

    def test_multi_company_tags(self):
        for q in ("cash today", "bank balance", "cash in hand"):
            r, items = self.check(q, self.all)
            self.assertTrue(all(x.get("co") for x in items), "every account carries its company tag")
            heads = [x for x in r["rows"] if x.get("heading") and not x.get("total") and x.get("section") not in ("loans", "fd")]
            self.assertGreaterEqual(len(heads), 2)
            for h in heads:
                mine = [x for x in items if x["co"] == h["label"] and x["section"] != "od"]
                self.assertAlmostEqual(sum(x["value"] for x in mine), h["value"], delta=1)

    def test_chat_text_lists_every_account(self):
        for cids in ([books.cid("main", 5)], self.all):
            r = qa3.answer("cash today", self.an, cids, T)
            txt = qa3.to_text(r)
            for x in r["rows"]:
                self.assertIn(x["label"], txt)
            self.assertIn("Total cash & bank", txt)

    def test_other_questions_not_hijacked(self):
        for q, bad in (("cash flow last month", "cash_bank"), ("cash sales last month", "cash_bank"),
                       ("cash forecast next month", "cash_bank"), ("payments to suppliers last month", "cash_bank"),
                       ("current ratio last fy", "cash_bank")):
            self.assertNotEqual(qa3.answer(q, self.an, [books.cid("new_fy", 2)], T).get("intent"), bad, q)


class TestLayoutRules(unittest.TestCase):
    """Static guards for the floating-ask-bar fixes in mis_dashboard.html."""
    @classmethod
    def setUpClass(cls):
        cls.h = open(os.path.join(APP, "mis_dashboard.html"), encoding="utf-8").read()

    def test_footer_clears_ask_bar(self):
        self.assertIn("--askclear:calc(60px + 22px", self.h)
        self.assertRegex(self.h, r"body\.mgmt \.foot\{padding-bottom:var\(--askclear\)")
        self.assertNotRegex(self.h, r"\.mgv\{max-width:1360px;margin:0 auto;padding:6px 32px 110px\}")

    def test_tiles_fit_above_ask_bar(self):
        self.assertIn("calc((100vh - 96px - var(--askclear) - 28px)/3)", self.h)

    def test_answer_tile_layout(self):
        self.assertIn("summary_tiles", self.h)
        self.assertIn("function fitAtt", self.h); self.assertIn("function fitBig", self.h)
        self.assertNotIn('<div class="mini" id="tma"></div>`}`;\n  if(!rows.length', self.h)


if __name__ == "__main__":
    unittest.main(verbosity=1)
