"""Build a warehouse DB from a folder of captured Tally responses, through the
real sync engine (talking to mock_tally) - same code path as a live sync."""
import sys, os, time, datetime as dt
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import warehouse as W, tally_sync as S, mock_tally as M
folder, db = sys.argv[1], sys.argv[2]
for ext in ("", "-wal", "-shm"):
    if os.path.exists(db + ext): os.remove(db + ext)
b = M.Book(); b.load_folder(folder); srv = M.serve(b, 9903)
wh = W.Warehouse(db)
e = S.SyncEngine(wh, {"sync_pause_s": 0}, client=S.TallyClient("127.0.0.1", 9903), log=lambda m: None)
t = time.time(); e.backfill(today=dt.date(2026, 11, 9) if len(sys.argv) < 4 else dt.date.fromisoformat(sys.argv[3]))
print("built", db, round(time.time() - t, 2), "s", wh.stats())
wh.conn().execute("PRAGMA wal_checkpoint(TRUNCATE)")
srv.shutdown()
