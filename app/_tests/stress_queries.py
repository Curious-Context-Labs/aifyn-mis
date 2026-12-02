# Re-run only the query timings on an existing stress database:  python stress_queries.py stress.db 3
import sys, os, time, datetime as dt, json
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(HERE, "..")); sys.path.insert(0, HERE)
import warehouse as W, analytics as A, qa3
DB, YEARS = sys.argv[1], int(sys.argv[2])
START = dt.date(2024, 4, 1); END = dt.date(2024 + YEARS, 3, 31)
wh = W.Warehouse(DB)
print(json.dumps(wh.stats()))
an = A.Analytics(wh)
today = END
def timed(label, fn, n=1):
    an._cache.clear()
    t = time.time(); r = fn(); dt1 = (time.time() - t) * 1000
    t = time.time(); fn(); dt2 = (time.time() - t) * 1000
    print(f"{label:55s} first {dt1:8.0f} ms   cached {dt2:6.1f} ms")
    return r
fy = A.fy_start(today)
timed("positions (all balances, 26k ledgers) as of today", lambda: an.positions([1], today))
timed("P&L for the FY", lambda: an.pl([1], fy, today))
timed("cash-flow bridge for the FY", lambda: an.cash_flow([1], fy, today))
timed("cash-flow bridge for one month", lambda: an.cash_flow([1], dt.date(2026, 12, 1), dt.date(2026, 12, 31)))
timed("monthly series (36 months)", lambda: an.monthly([1], START, today))
timed("receivable ageing FIFO (20k customers)", lambda: an.aging([1], today, "debtors"))
timed("top customers by billing (FY)", lambda: qa3.party_billing(qa3.Ctx(an, [1], today), qa3.Period(fy, today, ""), "sales", 10))
timed("ledger statement, page 1 (busiest bank)", lambda: an.ledger_statement(wh.q1("SELECT id FROM ledgers WHERE name='HDFC Bank CA'")[0], fy, today, 100))

for q in ["December sales", "October expenses", "collections last month", "who owes us", "payments to Supplier 00042 in August",
          "Nov vs Oct sales", "top 5 expenses in August", "cash flow last month", "profit this fy"]:
    timed(f"Q&A: {q}", lambda q=q: qa3.answer(q, an, [1], today))
