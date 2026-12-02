import sys, os, time, datetime as dt
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import warehouse as W, tally_sync as S, mock_tally as M
folder = sys.argv[1]; db = sys.argv[2]
if os.path.exists(db): os.remove(db)
book = M.Book(); book.load_folder(folder); M.serve(book, 9901)
wh = W.Warehouse(db)
eng = S.SyncEngine(wh, {"tally_default_port": 9901, "sync_pause_s": 0}, client=S.TallyClient("127.0.0.1", 9901), log=lambda m: None)
today = dt.date(2026, 11, 9)
t = time.time(); eng.backfill(today=today); print("backfill s", round(time.time() - t, 2), wh.stats())
cid = wh.companies()[0]["id"]
print("incremental (no change):", eng.incremental(today=today), "requests so far", len(book.requests))
# simulate edits in Tally
mids = sorted(book.v)
book.alter(mids[10]); book.delete(mids[20]); nm = book.add(20261105, "HDFC BANK C/A - 3979", "ACORN CHEMPHARMA PVT LTD", 12345)
print("incremental after edits:", eng.incremental(today=today))
print("altered present:", wh.q1("SELECT alter_id FROM vouchers WHERE company_id=? AND master_id=?", (cid, mids[10]))[0] == int(book.v[mids[10]]["A"]),
      "| deleted still present (expected until deep check):", bool(wh.q1("SELECT 1 FROM vouchers WHERE master_id=?", (mids[20],))),
      "| new present:", bool(wh.q1("SELECT 1 FROM vouchers WHERE master_id=?", (nm,))))
print("deep:", eng.deep_check(today=today))
print("deleted gone:", not wh.q1("SELECT 1 FROM vouchers WHERE master_id=?", (mids[20],)), wh.stats(cid))
# integrity: DB == book
tot_book = sum(1 for v in book.v.values())
print("vouchers book", tot_book, "db", wh.q1("SELECT COUNT(*) FROM vouchers")[0])
print("summary == entries:", wh.q1("SELECT ROUND(SUM(dr-cr),2) FROM sum_month")[0], wh.q1("SELECT ROUND(SUM(amt),2) FROM entries")[0])
