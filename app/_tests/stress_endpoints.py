# Times the dashboard's own API calls (cold cache) on the stress database.
import sys, os, time, datetime as dt
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(HERE, ".."))
sys.argv = [sys.argv[0], "--no-sync"] + sys.argv[1:]
import web_core, web_dashboard as mis, warehouse as W, analytics as A   # routes moved out of mis.py (P1-2)
DB = sys.argv[-1] if sys.argv[-1].endswith(".db") else "/workspace/stress.db"
mis.WH = web_core.WH = W.Warehouse(DB); mis.AN = web_core.AN = A.Analytics(mis.WH); web_core.CFG["today_override"] = "2027-03-31"
def run(label, fn):
    mis.AN._cache.clear(); t = time.time(); fn(); a = (time.time() - t) * 1000
    t = time.time(); fn(); b = (time.time() - t) * 1000
    print(f"{label:55s} first {a:7.0f} ms   again {b:6.1f} ms")
q = lambda **k: {x: [str(v)] for x, v in k.items()}
run("dashboard: KPIs, positions, months, bridge (this FY)", lambda: mis.overview(q(lite=1)))
run("dashboard: KPIs, positions, months, bridge (last month)", lambda: mis.overview(q(lite=1, **{"from": "2027-02-01", "to": "2027-02-28"})))
run("dashboard: receivable + payable ageing", lambda: mis.aging_api(q()))
def page():
    mis.overview(q(lite=1)); mis.aging_api(q()); mis.attention(q())
run("whole first screen: overview + ageing + attention, in turn", page)
run("attention cards (alone, cold)", lambda: mis.attention(q()))
run("drill: expenses FY", lambda: mis.drill(q(metric="expenses")))
run("drill: sales FY (top customers)", lambda: mis.drill(q(metric="sales")))
run("list: receivables with ageing (20k parties)", lambda: mis.listing(q(kind="receivables")))
run("meta (companies, checks)", lambda: mis.meta())
wh = mis.WH
t = time.time(); wh.rebuild_summaries(1, {202703}); print(f"{'re-summarise one month after an incremental sync':55s} {(time.time()-t)*1000:7.0f} ms")
