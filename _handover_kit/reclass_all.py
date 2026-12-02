import sys, os
APP = r"C:\Users\owner\Desktop\CLIENT\TOOLS FOR CLIENT GROUP\NEW CASH FLOW TOOL v3\app"
sys.path.insert(0, APP); os.chdir(APP)
import warehouse as W
w = W.Warehouse(os.path.join(APP, "data", "mis_warehouse.db"))
for (cid,) in w.conn().execute("SELECT id FROM companies").fetchall():
    print(cid, "changed" if w.reclassify(cid) else "same")
w.kv_set("data_version", "reclass")
import analytics as A
AN = A.Analytics(w)
try:
    r = AN.cash_flow([5], __import__("datetime").date(2025,4,1), __import__("datetime").date(2026,3,31))
    print({k: r.get(k) for k in ("opening", "closing")})
    for sec, v in r["sections"].items(): print(sec, round(v.get("net", 0)), [(l["line"], round(l["net"])) for l in v["lines"]])
except Exception as e:
    print("cf err", repr(e))
