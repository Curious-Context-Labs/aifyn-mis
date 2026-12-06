"""Sync engine end to end against the mock Tally: backfill, incremental, deep check, DB == book.

  python _tests/test_sync.py                       (synthetic company from tools/make_fixture_db.py, temp DB)
  python _tests/test_sync.py <export folder> <db>  (a folder of responses captured from Tally)
Exits non-zero when a check below is False."""
import sys, os, time, tempfile, datetime as dt
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import warehouse as W, tally_sync as S, mock_tally as M
if len(sys.argv) > 2:
    folder = sys.argv[1]; db = sys.argv[2]
    book = M.Book(); book.load_folder(folder)
    today = dt.date(2026, 11, 9)
    new_dr, new_cr = "HDFC BANK C/A - 3979", "ACORN CHEMPHARMA PVT LTD"
else:                                   # no folder: the main synthetic company (placeholder names only)
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
    import make_fixture_db as F
    book = F.Gen(F.COMPANIES[0]).run()
    db = os.path.join(tempfile.mkdtemp(prefix="synctest_"), "sync.db")
    today = F.TODAY
    new_dr, new_cr = F.L_B1, "Delta Traders"
if os.path.exists(db): os.remove(db)
srv = M.serve(book, 0); port = srv.server_address[1]
wh = W.Warehouse(db)
eng = S.SyncEngine(wh, {"tally_default_port": port, "sync_pause_s": 0}, client=S.TallyClient("127.0.0.1", port), log=lambda m: None)
t = time.time(); eng.backfill(today=today); print("backfill s", round(time.time() - t, 2), wh.stats())
cid = wh.companies()[0]["id"]
print("incremental (no change):", eng.incremental(today=today), "requests so far", len(book.requests))
# simulate edits in Tally
mids = sorted(book.v)
book.alter(mids[10]); book.delete(mids[20]); nm = book.add(20261105, new_dr, new_cr, 12345)
print("incremental after edits:", eng.incremental(today=today))
ok = [wh.q1("SELECT alter_id FROM vouchers WHERE company_id=? AND master_id=?", (cid, mids[10]))[0] == int(book.v[mids[10]]["A"]),
      bool(wh.q1("SELECT 1 FROM vouchers WHERE master_id=?", (mids[20],))),
      bool(wh.q1("SELECT 1 FROM vouchers WHERE master_id=?", (nm,)))]
print("altered present:", ok[0], "| deleted still present (expected until deep check):", ok[1], "| new present:", ok[2])
print("deep:", eng.deep_check(today=today))
ok.append(not wh.q1("SELECT 1 FROM vouchers WHERE master_id=?", (mids[20],)))
print("deleted gone:", ok[-1], wh.stats(cid))
# integrity: DB == book
tot_book = sum(1 for v in book.v.values())
ndb = wh.q1("SELECT COUNT(*) FROM vouchers")[0]
print("vouchers book", tot_book, "db", ndb)
sm, en = wh.q1("SELECT ROUND(SUM(dr-cr),2) FROM sum_month")[0], wh.q1("SELECT ROUND(SUM(amt),2) FROM entries")[0]
print("summary == entries:", sm, en)
ok += [tot_book == ndb, abs((sm or 0) - (en or 0)) < 0.01]
srv.shutdown()
print("OK" if all(ok) else f"FAILED checks: {[i for i, x in enumerate(ok) if not x]}")
sys.exit(0 if all(ok) else 1)
