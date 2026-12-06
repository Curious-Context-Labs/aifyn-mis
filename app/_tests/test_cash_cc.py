"""CC / OD rule, rename-safe ledgers and branding.
  python _tests/test_cash_cc.py          (unit part needs nothing; the HTTP part needs the dashboard on 127.0.0.1:8766)"""
import os, sys, json, tempfile, unittest, urllib.request, urllib.parse
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(HERE, ".."))
import warehouse as W
import analytics as A
import books
URL = books.url()                  # running dashboard, else a throw-away one on the test books (_tests/books.py)


def get(path, raw=False, **q):
    with urllib.request.urlopen(URL + path + ("?" + urllib.parse.urlencode(q) if q else ""), timeout=120) as r:
        b = r.read().decode("utf-8")
    return b if raw else json.loads(b)


def up():
    try:
        get("/api/meta"); return True
    except Exception:
        return False


class Classification(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.wh = W.Warehouse(os.path.join(self.d, "t.db")); self.cid = self.wh.company_id("Test Co")
        self.wh.import_groups(self.cid, [{"N": "Bank Accounts", "P": "Primary", "PG": "Bank Accounts"},
                                         {"N": "Bank OD A/c", "P": "Primary", "PG": "Bank OD A/c"},
                                         {"N": "Cash-in-Hand", "P": "Primary", "PG": "Cash-in-Hand"},
                                         {"N": "Secured Loans", "P": "Primary", "PG": "Secured Loans"},
                                         {"N": "Cash Credit Limits", "P": "Bank Accounts", "PG": "Bank Accounts"},
                                         {"N": "Current Accounts", "P": "Bank Accounts", "PG": "Bank Accounts"}])
        self.wh.import_ledgers(self.cid, [
            {"N": "Canra Bank- 0906", "P": "Bank OD A/c", "O": "19944869", "I": "1"},          # Tally sign: credit = +
            {"N": "SBI CC A/c", "P": "Bank Accounts", "O": "500000", "I": "2"},                 # CC kept under Bank Accounts
            {"N": "PNB 11807", "P": "Cash Credit Limits", "O": "300000", "I": "3"},             # CC by its sub-group
            {"N": "HDFC Current ACCOUNT", "P": "Current Accounts", "O": "-250000", "I": "4"},   # 'ACCOUNT' is not 'CC'
            {"N": "Axis Bank", "P": "Bank Accounts", "O": "10000", "I": "5"},                    # overdrawn bank
            {"N": "Cash in Hand", "P": "Cash-in-Hand", "O": "-555575", "I": "6"},
            {"N": "Canara Bank - Car Loan", "P": "Secured Loans", "O": "799053", "I": "7"}])
        self.cat = {r[0]: r[1] for r in self.wh.q("SELECT name, category FROM ledgers WHERE company_id=?", (self.cid,))}

    def test_cc_detection(self):
        self.assertEqual(self.cat["Canra Bank- 0906"], "od")          # Bank OD A/c
        self.assertEqual(self.cat["SBI CC A/c"], "od")                # CC under Bank Accounts by name
        self.assertEqual(self.cat["PNB 11807"], "od")                 # CC under a Bank Accounts sub-group named Cash Credit
        self.assertEqual(self.cat["HDFC Current ACCOUNT"], "bank")
        self.assertEqual(self.cat["Axis Bank"], "bank")
        self.assertEqual(self.cat["Canara Bank - Car Loan"], "loans")
        for t, want in [("HDFC Cash Credit", True), ("C.C. Account", True), ("Canara O/D", True), ("Axis O.D.", True), ("SBI CC Limit", True),
                        ("Bank ACCOUNT", False), ("ACCOUNTS", False), ("Goods", False), ("Accrued", False), ("HDFC Bank", False)]:
            self.assertEqual(W.cc_named(t), want, t)

    def test_cash_split_never_nets(self):
        it = lambda n, b, k: {"name": n, "bal": b, "kind": k}
        r = A.cash_split([it("cash", 555575, "cash")], [it("hdfc", 250000, "bank"), it("axis", -10000, "bank")],
                         [it("cc", -19944869, "od"), it("cc2", 5000, "od")])
        self.assertEqual(r["cash_in_hand"], 555575); self.assertEqual(r["bank"], 255000)
        self.assertEqual(r["cash_bank"], 810575)                       # cash + banks in credit only
        self.assertEqual(r["od_used"], 19954869)                       # CC drawn + overdrawn bank, positive, separate
        self.assertTrue(all(x["bal"] > 0 for x in r["cash_items"] if x["kind"] != "cash"))

    def test_rename_in_tally_is_one_ledger(self):
        # same MasterID, only the case changed in Tally: must stay ONE row (no double counting)
        self.wh.import_ledgers(self.cid, [{"N": "CASH IN HAND", "P": "Cash-in-Hand", "O": "-555575", "I": "6"}])
        rows = self.wh.q("SELECT id, name FROM ledgers WHERE company_id=? AND master_id=6", (self.cid,))
        self.assertEqual(len(rows), 1); self.assertEqual(rows[0][1], "CASH IN HAND")

    def test_dedupe_existing_duplicates(self):
        c = self.wh.conn()
        c.execute("INSERT INTO ledgers(company_id,name,parent,category,is_cash,opening,master_id) VALUES (?,?,?,?,?,?,?)",
                  (self.cid, "CASH IN HAND", "Cash-in-Hand", "cash", 1, 555575, 6)); c.commit()
        old = self.wh.q1("SELECT id FROM ledgers WHERE company_id=? AND name='Cash in Hand'", (self.cid,))[0]
        c.execute("INSERT INTO entries VALUES (?,?,?,?,?)", (self.cid, 99, old, 20260410, 1000)); c.commit()
        self.assertEqual(self.wh.dedupe_ledgers(self.cid), 1)
        rows = self.wh.q("SELECT id, name FROM ledgers WHERE company_id=? AND master_id=6", (self.cid,))
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.wh.q1("SELECT COUNT(*) FROM entries WHERE company_id=? AND ledger_id=?", (self.cid, rows[0][0]))[0], 1)


@unittest.skipUnless(up(), "dashboard not running on 127.0.0.1:8766")
class Live(unittest.TestCase):
    def test_cash_is_never_netted(self):
        for c in [x["id"] for x in get("/api/meta")["companies"]] + ["all"]:
            o = get("/api/overview", c=c); P = o["positions"]; f = get("/api/mgmt/forecast", c=c)
            self.assertGreaterEqual(P["od"]["total"], -0.01, c)
            for i in P["cash_bank"]["items"]:
                self.assertTrue(i["kind"] == "cash" or i["bal"] > 0, (c, i))
            self.assertAlmostEqual(f["opening"], P["cash_bank"]["total"], delta=1, msg=c)      # runway starts from cash, not cash - CC
            b = get("/api/ux/brief", c=c)
            t = next(x["text"] for x in b["lines"] if x["key"] == "cash")
            self.assertNotIn("net of CC", t); self.assertNotRegex(t, r"is −₹|is -₹")
            a = get("/api/v2/ask", q="cash", c=c)
            self.assertAlmostEqual(a["totals"]["total"], P["cash_bank"]["total"], delta=1, msg=c)

    def test_no_old_branding(self):
        for p in ["/", "/v2", "/companies", "/access", "/classic"]:
            h = get(p, raw=True)
            self.assertNotIn("Client MIS", h, p); self.assertNotIn("Management MIS</title>", h, p)
            self.assertNotIn("Aifyn", h, p)


if __name__ == "__main__":
    unittest.main(verbosity=1)
