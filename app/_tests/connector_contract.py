# -*- coding: utf-8 -*-
"""Reusable contract tests every connector must pass (WORKPLAN P1-6). See connectors/base.py for the rules.

A connector's test file makes a Harness (the connector, its warehouse, and hooks that change the SOURCE the way a
user would) and calls run(testcase, harness). test_connectors.py runs it for Tally (mock Tally) and a fake source."""
import os, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from connectors.base import CAPABILITIES


class Harness:
    """connector, wh, today; add() -> id of a new voucher at the source; delete(id); source_writes() -> count of
    write requests the source received (must stay 0)."""
    connector = wh = today = None

    def add(self): raise NotImplementedError
    def delete(self, vid): raise NotImplementedError
    def source_writes(self): raise NotImplementedError


def _totals(wh):
    return (wh.q1("SELECT COUNT(*) FROM vouchers")[0], round(wh.q1("SELECT COALESCE(SUM(amt),0) FROM entries")[0], 2),
            round(wh.q1("SELECT COALESCE(SUM(amt),0) FROM entries WHERE amt > 0")[0], 2))


def _consistent(t, wh, when):
    """Summaries equal the entries they are built from; every entry points at a known ledger and voucher."""
    sm = round(wh.q1("SELECT COALESCE(SUM(dr-cr),0) FROM sum_month")[0], 2)
    en = round(wh.q1("SELECT COALESCE(SUM(amt),0) FROM entries")[0], 2)
    t.assertAlmostEqual(sm, en, places=2, msg=f"{when}: sum_month != entries")
    t.assertEqual(wh.q1("SELECT COUNT(*) FROM entries e LEFT JOIN ledgers l ON l.id=e.ledger_id WHERE l.id IS NULL")[0],
                  0, f"{when}: entry with unknown ledger")
    t.assertEqual(wh.q1("SELECT COUNT(*) FROM entries e LEFT JOIN vouchers v ON v.company_id=e.company_id AND "
                        "v.master_id=e.master_id WHERE v.master_id IS NULL")[0], 0, f"{when}: entry without voucher")


def run(t, h):
    c, wh, today = h.connector, h.wh, h.today
    # declared identity
    t.assertTrue(c.source and isinstance(c.source, str))
    t.assertTrue(c.capabilities and set(c.capabilities) <= set(CAPABILITIES), c.capabilities)
    st = c.status()
    for k in ("reachable", "running", "error"):
        t.assertIn(k, st)
    t.assertTrue(st["reachable"])
    books = c.discover()
    t.assertTrue(books)
    for b in books:
        t.assertTrue(b.get("name") and b.get("source_ref"), b)

    # full copy: every book stamped with its source; data consistent
    c.full(today=today)
    rows = {r["name"]: r for r in wh.companies()}
    for b in books:
        r = rows.get(b["name"])
        t.assertIsNotNone(r, f"book {b['name']} not copied")
        t.assertEqual((r["source"], r["source_ref"], r["capabilities"], r["enabled"]),
                      (c.source, b["source_ref"], ",".join(c.capabilities), 1))
    first = _totals(wh)
    t.assertGreater(first[0], 0, "full copy wrote no vouchers")
    _consistent(t, wh, "after full")

    # repeating changes nothing
    c.full(today=today)
    c.incremental(today=today)
    t.assertEqual(_totals(wh), first, "repeating full / incremental changed the data")

    # a new voucher at the source arrives with incremental()
    vid = h.add()
    c.incremental(today=today)
    t.assertEqual(_totals(wh)[0], first[0] + 1, "incremental did not copy the new voucher")
    _consistent(t, wh, "after incremental")

    # a voucher deleted at the source disappears with reconcile()
    h.delete(vid)
    c.reconcile(today=today)
    t.assertEqual(_totals(wh), first, "reconcile did not remove the deleted voucher")
    _consistent(t, wh, "after reconcile")

    t.assertEqual(h.source_writes(), 0, "connector sent a write request to the source")
