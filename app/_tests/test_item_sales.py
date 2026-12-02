# -*- coding: utf-8 -*-
"""Billed item-wise sales & purchases (from invoice item lines, never stock).
Run:  python -m unittest test_item_sales   (from app/_tests)"""
import datetime as dt, os, sys, tempfile, unittest, shutil

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import warehouse as W, analytics as A, qa3, item_sales as IS, tally_sync as S

TODAY = dt.date(2026, 11, 10)


def J(item, qty, amt, deemed):
    """inventory line as the lean report prints it: amount in Tally's sign (+cr / -dr)"""
    return {"K": item, "Q": qty, "U": qty, "M": f"{amt:.2f}", "Y": deemed}


def V(mid, d, vt, party, lines, ledger_amt=None, c="No", o="No", alter=1):
    amt = ledger_amt if ledger_amt is not None else sum(float(j["M"]) for j in lines)
    return {"D": str(d), "T": vt, "N": str(mid), "I": str(mid), "A": str(alter), "P": party, "C": c, "O": o,
            "E": [{"L": party, "M": f"{-amt:.2f}"}, {"L": "Sales A/c" if vt in ("Sales", "Credit Note", "GST Sale") else "Purchase A/c", "M": f"{amt:.2f}"}],
            "J": lines}


VTYPES = [{"N": n, "P": p} for n, p in [("Sales", "Sales"), ("Credit Note", "Credit Note"), ("Purchase", "Purchase"),
                                         ("Debit Note", "Debit Note"), ("Delivery Note", "Delivery Note"),
                                         ("Stock Journal", "Stock Journal"), ("Sales Order", "Sales Order"),
                                         ("GST Sale", "Sales"), ("Receipt", "Receipt")]]

ALPHA = [
    V(1, 20261005, "Sales", "Ravi Traders", [J("Steel Pipe", " 10 Nos", 1000, "No"), J("Cement Bag", " 5 Bags", 1500, "No")]),
    V(2, 20261012, "GST Sale", "Beta Builders", [J("Steel Pipe", " 20 Nos", 2000, "No")]),
    V(3, 20261020, "Credit Note", "Ravi Traders", [J("Steel Pipe", " 3 Nos", -300, "Yes")]),
    V(4, 20261015, "Sales", "Ravi Traders", [J("Bolt", " 500 Nos", 500, "No")]),
    # never counted as sold:
    V(5, 20261022, "Delivery Note", "Ravi Traders", [J("Steel Pipe", " 100 Nos", 10000, "No")]),
    V(6, 20261023, "Stock Journal", "", [J("Cement Bag", " 50 Bags", 7500, "No")]),
    V(7, 20261024, "Sales Order", "Ravi Traders", [J("Steel Pipe", " 70 Nos", 7000, "No")]),
    V(8, 20261026, "Sales", "Ravi Traders", [J("Steel Pipe", " 999 Nos", 99900, "No")], c="Yes"),
    V(9, 20261027, "Sales", "Ravi Traders", [J("Steel Pipe", " 888 Nos", 88800, "No")], o="Yes"),
    # purchases
    V(10, 20261008, "Purchase", "Iron Mills", [J("Raw Steel", " 100 Kgs", -5000, "Yes")]),
    V(11, 20261018, "Debit Note", "Iron Mills", [J("Raw Steel", " 10 Kgs", 500, "No")]),
    V(12, 20261009, "Purchase", "Paint House", [J("Paint", " 2 Ltr", -200, "Yes")]),
    V(13, 20260910, "Sales", "Ravi Traders", [J("Wire", " 1 Nos", 50, "No")]),
    # an accounting-only sales invoice (no item lines)
    V(14, 20261028, "Sales", "Ravi Traders", [], ledger_amt=900),
]
BETA = [V(101, 20261011, "Sales", "Omega Infra", [J("Steel Pipe", " 7 Nos", 700, "No")])]
GAMMA = [V(201, 20261011, "Sales", "Client X", [], ledger_amt=5000)]
DELTA = [V(301, 20261011, "Sales", "Client Y", [J("Gear", " 1 Nos", 100, "No")])]


def build(path):
    wh = W.Warehouse(path)
    ids = {}
    for name, vs in (("ALPHA TRADING PRIVATE LIMITED", ALPHA), ("BETA FOODS", BETA), ("GAMMA SERVICES", GAMMA), ("DELTA WORKS", DELTA)):
        cid = wh.company_id(name)
        ids[name.split()[0]] = cid
        wh.import_vtypes(cid, VTYPES)
        wh.import_vouchers(cid, vs, items=name != "DELTA WORKS")   # DELTA: stored before items were synced
        if name != "DELTA WORKS":
            wh.mark_inv_months(cid, {202604, 202605, 202606, 202607, 202608, 202609, 202610, 202611})
        wh.rebuild_summaries(cid, None)
    return wh, ids


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        cls.wh, cls.ids = build(os.path.join(cls.d, "w.db"))
        cls.an = A.Analytics(cls.wh)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.d, ignore_errors=True)

    def ask(self, q, *cos, default=None):
        cids = [self.ids[c] for c in (cos or ("ALPHA",))]
        return qa3.answer(q, self.an, cids, TODAY, default_period=default)

    def tot(self, cid, kind, item, d1=dt.date(2026, 10, 1), d2=dt.date(2026, 10, 31)):
        r = [x for x in IS.item_totals(self.an, [cid], kind, d1, d2) if x["name"] == item]
        return r[0] if r else None


class TestNetting(Base):
    def test_sales_credit_note_net(self):
        x = self.tot(self.ids["ALPHA"], "S", "Steel Pipe")
        self.assertEqual((x["qty"], x["amount"]), (27, 2700))           # 10 + 20 - 3 returned
        self.assertEqual((x["ret_qty"], x["ret_amt"]), (3, 300))
        self.assertEqual(x["unit"], "Nos")

    def test_purchase_debit_note_net(self):
        x = self.tot(self.ids["ALPHA"], "P", "Raw Steel")
        self.assertEqual((x["qty"], x["amount"]), (90, 4500))           # 100 bought - 10 returned
        self.assertIsNone(self.tot(self.ids["ALPHA"], "S", "Raw Steel"))

    def test_delivery_note_stock_journal_orders_cancelled_optional_not_sold(self):
        rows = self.wh.q("SELECT DISTINCT vtype FROM inv_lines")
        self.assertEqual(sorted(r[0] for r in rows), ["Credit Note", "Debit Note", "GST Sale", "Purchase", "Sales"])
        self.assertFalse(self.wh.q("SELECT 1 FROM inv_lines WHERE master_id IN (5,6,7,8,9)"))
        self.assertEqual(self.tot(self.ids["ALPHA"], "S", "Cement Bag")["qty"], 5)

    def test_parse_qty(self):
        self.assertEqual(W.parse_qty(" 2.500 Kgs"), (2.5, "Kgs"))
        self.assertEqual(W.parse_qty("1,200 Nos"), (1200, "Nos"))
        self.assertEqual(W.parse_qty("1 Box of 10 Nos"), (1, "Box"))
        self.assertEqual(W.parse_qty(""), (0, ""))


class TestQA(Base):
    def test_most_by_amount(self):
        r = self.ask("what sold most in October")
        self.assertEqual(r["intent"], "items_top")
        self.assertEqual([x["label"] for x in r["rows"]][:3], ["Steel Pipe", "Cement Bag", "Bolt"])
        self.assertIn("as billed", r["headline"])
        self.assertIn("October 2026", r["headline"])
        self.assertIn("27 Nos", r["rows"][0]["fmt"])
        self.assertIn("Not a stock position", r["note"])
        self.assertEqual(r["value"], 4700)

    def test_least_by_amount_and_qty(self):
        r = self.ask("what sold least in October")
        self.assertEqual(r["rows"][0]["label"], "Bolt")
        r = self.ask("which item sold least by quantity in October")
        self.assertEqual(r["rows"][0]["label"], "Cement Bag")
        r = self.ask("top items by quantity in October")
        self.assertEqual(r["rows"][0]["label"], "Bolt")

    def test_top_n(self):
        r = self.ask("top 2 items in October")
        self.assertEqual(len(r["rows"]), 2)

    def test_named_item_period(self):
        r = self.ask("how much of steel pipe did we sell in October")
        self.assertEqual(r["intent"], "item_named")
        self.assertEqual(r["value"], 2700)
        self.assertIn("27 Nos", r["headline"])
        self.assertIn("October 2026", r["headline"])
        self.assertIn("returns", r["headline"])
        r = self.ask("how much of steel pipe did we sell in September")
        self.assertEqual(r["value"], 0)
        self.assertIn("No billed sales of", r["headline"])

    def test_customer_for_item(self):
        r = self.ask("which customer bought the most steel pipe in October")
        self.assertEqual(r["intent"], "item_party")
        self.assertIn("Beta Builders", r["headline"])
        self.assertEqual(r["rows"][0]["value"], 2000)

    def test_purchases(self):
        r = self.ask("what did we buy most in October")
        self.assertEqual(r["intent"], "items_top")
        self.assertEqual(r["rows"][0]["label"], "Raw Steel")
        self.assertIn("90 Kgs", r["rows"][0]["fmt"])
        self.assertIn("debit notes", r["note"])
        r = self.ask("purchases of raw steel in October")
        self.assertEqual(r["intent"], "item_named")
        self.assertEqual(r["value"], 4500)

    def test_month_names_and_default_period(self):
        r = self.ask("October item sales")
        self.assertEqual(r["period"]["from"], "2026-10-01")
        lfy = qa3.Period(dt.date(2026, 9, 1), dt.date(2026, 9, 30), "September 2026", "month")
        r = self.ask("top items", default=lfy)        # dashboard period used when none named
        self.assertEqual(r["rows"][0]["label"], "Wire")
        r = self.ask("top items")                      # no dashboard period (WhatsApp): this FY
        self.assertTrue(r["period"]["label"].startswith("this FY"))

    def test_accounting_only_invoice_noted(self):
        r = self.ask("top items in October")
        self.assertIn("had no item lines", r["note"])

    def test_no_item_lines_message(self):
        r = self.ask("what sold most in October", "GAMMA")
        self.assertEqual(r["intent"], "items_none")
        self.assertIn("not in the sales invoices", r["headline"])
        self.assertEqual(r["rows"], [])
        self.assertFalse(any(ch.isdigit() for ch in r["headline"].replace("2026", "")))
        r = self.ask("what sold most in October", "DELTA")       # never read with items
        self.assertEqual(r["intent"], "items_none")
        self.assertIn("not available yet", r["headline"])

    def test_multi_company_not_merged(self):
        r = self.ask("how much of steel pipe did we sell in October", "ALPHA", "BETA")
        self.assertIn("Alpha Trading: *27 Nos*", r["headline"])
        self.assertIn("Beta Foods: *7 Nos*", r["headline"])
        self.assertNotIn("34 Nos", r["headline"])
        self.assertIsInstance(r["value"], str)
        r = self.ask("top items in October", "ALPHA", "BETA")
        heads = [x["label"] for x in r["rows"] if x.get("heading")]
        self.assertEqual(sorted(heads), ["Alpha Trading", "Beta Foods"])
        pipes = [x for x in r["rows"] if x["label"] == "Steel Pipe"]
        self.assertEqual(sorted(x["value"] for x in pipes), [700, 2700])
        self.assertTrue(all(x.get("co") for x in pipes))

    def test_existing_questions_unchanged(self):
        self.assertNotEqual(self.ask("sales last month")["intent"][:4], "item")
        self.assertNotEqual(self.ask("top customers this FY")["intent"][:4], "item")
        self.assertNotIn("item", str(self.ask("Ravi Traders balance").get("intent")))

    def test_hinglish(self):
        r = self.ask("october mein sabse zyada kya bika")
        self.assertEqual(r["rows"][0]["label"], "Steel Pipe")


class TestImporter(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.wh = W.Warehouse(os.path.join(self.d, "w.db"))
        self.cid = self.wh.company_id("ALPHA")
        self.wh.import_vtypes(self.cid, VTYPES)
        self.wh.import_vouchers(self.cid, ALPHA, items=True)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def lines(self, mid):
        return self.wh.q("SELECT item, qty, amt FROM inv_lines WHERE company_id=? AND master_id=?", (self.cid, mid))

    def test_reimport_replaces_lines(self):
        v = V(2, 20261012, "GST Sale", "Beta Builders", [J("Steel Pipe", " 5 Nos", 500, "No")], alter=9)
        self.wh.import_vouchers(self.cid, [v], items=True)
        self.assertEqual([tuple(r) for r in self.lines(2)], [("Steel Pipe", 5, 500)])
        # re-pull of the whole month (deep check path)
        oct_ = [x for x in ALPHA if x["D"].startswith("202610") and x["I"] != "2"]
        self.wh.import_vouchers(self.cid, oct_, replace_range=(20261001, 20261031), items=True)
        self.assertEqual(self.lines(2), [])                      # voucher deleted in Tally -> its items gone
        self.assertFalse(self.wh.q("SELECT 1 FROM inv_lines i WHERE NOT EXISTS (SELECT 1 FROM vouchers v "
                                   "WHERE v.company_id=i.company_id AND v.master_id=i.master_id)"))

    def test_cancel_and_delete(self):
        v = dict(ALPHA[0], C="Yes", A="5")
        self.wh.import_vouchers(self.cid, [v], items=True)
        self.assertEqual(self.lines(1), [])
        self.wh.delete_vouchers(self.cid, [4])
        self.assertEqual(self.lines(4), [])

    def test_pull_without_items_never_leaves_stale_lines(self):
        self.wh.mark_inv_months(self.cid, {202610})
        v = dict(ALPHA[1]); v.pop("J")
        self.wh.import_vouchers(self.cid, [v], items=False)
        self.assertEqual(self.lines(2), [])
        self.assertNotIn(202610, self.wh.inv_months(self.cid))   # month must be refilled

    def test_items_only_refill_keeps_ledgers(self):
        before = self.wh.q1("SELECT COUNT(*), ROUND(SUM(amt),2) FROM entries")[:]
        recs = [{k: x[k] for k in ("D", "T", "I", "A", "P", "C", "O", "J")} for x in ALPHA if x["D"].startswith("202610")]
        recs.append({"D": "20261019", "T": "Sales", "I": "999", "A": "1", "P": "Ghost", "C": "No", "O": "No",
                     "J": [J("Ghost Item", "1 Nos", 1, "No")]})       # not stored (deleted since) -> ignored
        n = self.wh.import_items(self.cid, recs, (20261001, 20261031))
        self.assertEqual(self.wh.q1("SELECT COUNT(*), ROUND(SUM(amt),2) FROM entries")[:], before)
        self.assertFalse(self.wh.q("SELECT 1 FROM inv_lines WHERE item='Ghost Item'"))
        self.assertEqual(n, self.wh.q1("SELECT COUNT(*) FROM inv_lines WHERE date BETWEEN 20261001 AND 20261031")[0])

    def test_zero_amount_line_uses_deemed_positive(self):
        rows = W.item_rows(1, 1, 20261001, "Credit Note", "X", ("S", -1), [J("Free Pen", " 2 Nos", 0, "Yes")])
        self.assertEqual(rows[0][5], -2)
        rows = W.item_rows(1, 1, 20261001, "Sales", "X", ("S", 1), [J("Free Pen", " 2 Nos", 0, "No")])
        self.assertEqual(rows[0][5], 2)


class TestTallyXML(unittest.TestCase):
    def test_request_has_inventory_lines(self):
        x = S.xml_vouchers(20261001, 20261101, "1", "ALPHA", items=True)
        for s in ("AllLedgerEntries.LedgerName", "AllInventoryEntries.StockItemName", "AllInventoryEntries.BilledQty",
                  "<EXPLODE>MisInvPart</EXPLODE>", '<XMLTAG>"J"</XMLTAG>', "$IsDeemedPositive"):
            self.assertIn(s, x)
        self.assertIn("Export", x)
        x = S.xml_vouchers(20261001, 20261101, "1", "ALPHA", items_only=True)
        self.assertNotIn("AllLedgerEntries", x)
        self.assertIn("MisInvPart", x)
        self.assertNotIn("MisInvPart", S.xml_vouchers(20261001, 20261101, "1", "ALPHA"))

    def test_parse_response(self):
        xml = (b"<MISDATA><V><D>20261005</D><T>Sales</T><N>1</N><I>1</I><A>3</A><P>Ravi &amp; Sons</P><C>No</C><O>No</O>"
               b"<E><L>Ravi &amp; Sons</L><M>-1180.00</M></E><E><L>Sales A/c</L><M>1000.00</M></E>"
               b"<J><K>Steel Pipe 2\"</K><Q> 10 Nos</Q><U> 10 Nos</U><M>1000.00</M><Y>No</Y></J></V></MISDATA>")
        r = list(W.iter_records([xml]))[0]
        self.assertEqual(r["J"][0]["K"], 'Steel Pipe 2"')
        self.assertEqual(len(r["E"]), 2)


class TestSyncWithMockTally(unittest.TestCase):
    def test_backfill_then_refill_items(self):
        import mock_tally as M
        book = M.Book()
        book.company, book.books_from = "ALPHA", 20260401
        for x in ALPHA:
            book.v[int(x["I"])] = {**{k: x[k] for k in ("D", "T", "N", "I", "A", "P", "C", "O")},
                                   "E": [(e["L"], e["M"]) for e in x["E"]],
                                   "J": [(j["K"], j["Q"], j["U"], j["M"], j["Y"]) for j in x["J"]]}
        book.max_alter = 1
        book.masters["VoucherType"] = ("<MISDATA>" + "".join(f"<R><N>{v['N']}</N><P>{v['P']}</P></R>" for v in VTYPES)
                                       + "</MISDATA>").encode()
        srv = M.serve(book, 9917)
        d = tempfile.mkdtemp()
        try:
            wh = W.Warehouse(os.path.join(d, "w.db"))
            cfg = {"tally_default_port": 9917, "sync_pause_s": 0}
            # 1) an older MIS that did not read items
            eng = S.SyncEngine(wh, dict(cfg, sync_items=False), client=S.TallyClient("127.0.0.1", 9917), log=lambda m: None)
            eng.backfill(today=TODAY)
            cid = wh.companies()[0]["id"]
            led = wh.q1("SELECT COUNT(*), ROUND(SUM(amt),2) FROM entries")[:]
            self.assertEqual(wh.q1("SELECT COUNT(*) FROM inv_lines")[0], 0)
            # 2) new MIS: one-time items fill, ledgers untouched
            eng = S.SyncEngine(wh, cfg, client=S.TallyClient("127.0.0.1", 9917), log=lambda m: None)
            rep = eng.refill_items(today=TODAY)
            self.assertTrue(rep and rep[0][2] > 0)
            self.assertEqual(wh.q1("SELECT COUNT(*), ROUND(SUM(amt),2) FROM entries")[:], led)
            self.assertIn(202610, wh.inv_months(cid))
            self.assertEqual(eng.refill_items(today=TODAY), [])      # nothing left to fill
            an = A.Analytics(wh)
            x = [r for r in IS.item_totals(an, [cid], "S", dt.date(2026, 10, 1), dt.date(2026, 10, 31)) if r["name"] == "Steel Pipe"][0]
            self.assertEqual((x["qty"], x["amount"]), (27, 2700))
            # 3) voucher altered in Tally -> incremental replaces its item lines
            book.max_alter += 1
            book.v[2]["A"] = str(book.max_alter)
            book.v[2]["J"] = [("Steel Pipe", " 4 Nos", " 4 Nos", "400.00", "No")]
            eng.incremental(today=TODAY)
            self.assertEqual([tuple(r) for r in wh.q("SELECT qty, amt FROM inv_lines WHERE master_id=2")], [(4, 400)])
            # 4) voucher deleted in Tally -> deep check removes its item lines too
            book.delete(4)
            eng.deep_check(today=TODAY)
            self.assertFalse(wh.q("SELECT 1 FROM inv_lines WHERE master_id=4"))
        finally:
            srv.shutdown()
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
