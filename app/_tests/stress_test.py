"""Stress test: a synthetic 'Rs 1000 Cr turnover' company served by a mock
Tally (same lean XML format), synced with the REAL sync engine into a fresh
warehouse, then timing the dashboard + Q&A queries.
usage: python stress_test.py <db> <vouchers_per_day> <years>"""
import sys, os, time, random, threading, datetime as dt, json
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(HERE, "..")); sys.path.insert(0, HERE)
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import warehouse as W, tally_sync as S, analytics as A, qa3

DB, VPD, YEARS = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
START = dt.date(2024, 4, 1); END = dt.date(2024 + YEARS, 3, 31)
N_DEB, N_CRE, N_EXP = 20000, 6000, 400
DEB = [f"Customer {i:05d} Pvt Ltd" for i in range(N_DEB)]
CRE = [f"Supplier {i:05d} Industries" for i in range(N_CRE)]
EXP = [f"Expense Head {i:03d}" for i in range(N_EXP)]
BANKS = ["HDFC Bank CA", "ICICI Bank CA", "SBI CC A/c", "Cash"]
SALES = ["Sales Domestic", "Sales Export"]; PURCH = ["Purchase Local", "Purchase Import"]
GST = ["Output IGST", "Input IGST"]
GROUPS = [("Sundry Debtors", "Current Assets", "Sundry Debtors", "No", "Yes"), ("Sundry Creditors", "Current Liabilities", "Sundry Creditors", "No", "No"),
          ("Bank Accounts", "Current Assets", "Bank Accounts", "No", "Yes"), ("Cash-in-Hand", "Current Assets", "Cash-in-Hand", "No", "Yes"),
          ("Sales Accounts", "Primary", "Sales Accounts", "Yes", "No"), ("Purchase Accounts", "Primary", "Purchase Accounts", "Yes", "Yes"),
          ("Indirect Expenses", "Primary", "Indirect Expenses", "Yes", "Yes"), ("Duties & Taxes", "Current Liabilities", "Duties & Taxes", "No", "No")]
LED = [(n, "Sundry Debtors") for n in DEB] + [(n, "Sundry Creditors") for n in CRE] + [(n, "Indirect Expenses") for n in EXP] + \
      [(b, "Cash-in-Hand" if b == "Cash" else "Bank Accounts") for b in BANKS] + [(s, "Sales Accounts") for s in SALES] + \
      [(p, "Purchase Accounts") for p in PURCH] + [(g, "Duties & Taxes") for g in GST]

def day_vouchers(d):
    """Deterministic vouchers for one day (same output every time it is asked)."""
    rnd = random.Random(d.toordinal())
    base = (d - START).days * VPD
    out = []
    for k in range(VPD):
        mid = base + k + 1
        r = rnd.random()
        if r < 0.40:   # sales invoice: Dr customer, Cr sales, Cr GST
            amt = round(rnd.lognormvariate(11.3, 1.0), 2); g = round(amt * .18, 2)
            es = [(rnd.choice(DEB), -(amt + g)), (rnd.choice(SALES), amt), ("Output IGST", g)]; t = "Sales"
        elif r < 0.65:  # purchase
            amt = round(rnd.lognormvariate(11.1, 1.0), 2); g = round(amt * .18, 2)
            es = [(rnd.choice(PURCH), -amt), ("Input IGST", -g), (rnd.choice(CRE), amt + g)]; t = "Purchase"
        elif r < 0.82:  # receipt
            amt = round(rnd.lognormvariate(11.5, 1.0), 2)
            es = [(rnd.choice(BANKS[:3]), -amt), (rnd.choice(DEB), amt)]; t = "Receipt"
        elif r < 0.95:  # payment to supplier
            amt = round(rnd.lognormvariate(11.3, 1.0), 2)
            es = [(rnd.choice(CRE), -amt), (rnd.choice(BANKS[:3]), amt)]; t = "Payment"
        else:           # expense
            amt = round(rnd.lognormvariate(9.5, 1.0), 2)
            es = [(rnd.choice(EXP), -amt), (rnd.choice(BANKS), amt)]; t = "Payment"
        out.append((mid, t, es))
    return out

def vxml(lo, hi, alter_gt, ids_only):
    yield b"<MISDATA>\r\n"
    d = max(START, dt.date(lo // 10000, lo // 100 % 100, lo % 100)); e = min(END, dt.date(hi // 10000, hi // 100 % 100, hi % 100))
    while d <= e:
        di = d.year * 10000 + d.month * 100 + d.day
        buf = []
        for mid, t, es in day_vouchers(d):
            if mid <= alter_gt:
                continue
            if ids_only:
                buf.append(f" <V>\r\n  <D>{di}</D>\r\n  <I>{mid}</I>\r\n  <A>{mid}</A>\r\n </V>\r\n")
            else:
                buf.append(f" <V>\r\n  <D>{di}</D>\r\n  <T>{t}</T>\r\n  <N>{mid}</N>\r\n  <I>{mid}</I>\r\n  <A>{mid}</A>\r\n  <P>{es[0][0]}</P>\r\n  <C>No</C>\r\n  <O>No</O>\r\n"
                           + "".join(f"  <E>\r\n   <L>{l}</L>\r\n   <M>{m:.2f}</M>\r\n  </E>\r\n" for l, m in es) + " </V>\r\n")
        yield "".join(buf).encode()
        d += dt.timedelta(days=1)
    yield b"</MISDATA>\r\n"

STATS = {"bytes": 0, "requests": 0}
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    def log_message(self, *a): pass
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        STATS["requests"] += 1
        self.send_response(200); self.end_headers()
        def w(b): STATS["bytes"] += len(b); self.wfile.write(b)
        if "<ID>MisCo</ID>" in body:
            nlast = ((END - START).days + 1) * VPD
            return w(f'<ENVELOPE><BODY><DATA><COLLECTION><COMPANY NAME="SYNTHETIC 1000 CR LTD"><LASTVOUCHERDATE>{END:%Y%m%d}</LASTVOUCHERDATE><BOOKSFROM>{START:%Y%m%d}</BOOKSFROM><ALTVCHID> {nlast}</ALTVCHID><ALTMSTID> 1</ALTMSTID></COMPANY></COLLECTION></DATA></BODY></ENVELOPE>'.encode())
        if "<ID>MisMRpt</ID>" in body:
            kind = re.search(r'<COLLECTION NAME="MisMColl"><TYPE>(\w+)</TYPE>', body).group(1)
            if kind == "Group":
                return w(("<MISDATA>" + "".join(f"<R><N>{a}</N><P>{b}</P><PG>{c}</PG><Y>{y}</Y><DB>{z}</DB></R>" for a, b, c, y, z in GROUPS) + "</MISDATA>").encode().replace(b"&", b"&amp;"))
            if kind == "Ledger":
                return w(("<MISDATA>" + "".join(f"<R><N>{n}</N><P>{p}</P><O></O><C></C><A>1</A><I>{i}</I></R>" for i, (n, p) in enumerate(LED)) + "</MISDATA>").encode().replace(b"&", b"&amp;"))
            return w(b"<MISDATA></MISDATA>")
        lo = re.search(r"&gt;= (\d{8})", body); hi = re.search(r"&lt;= (\d{8})", body); ag = re.search(r"\$AlterID &gt; (\d+)", body)
        for ch in vxml(int(lo.group(1)) if lo else 0, int(hi.group(1)) if hi else 99991231, int(ag.group(1)) if ag else -1, "MvT" not in body):
            w(ch)

srv = ThreadingHTTPServer(("127.0.0.1", 9911), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
for ext in ("", "-wal", "-shm"):
    if os.path.exists(DB + ext): os.remove(DB + ext)
wh = W.Warehouse(DB)
eng = S.SyncEngine(wh, {"sync_pause_s": 0}, client=S.TallyClient("127.0.0.1", 9911, timeout=300), log=lambda m: None)
t0 = time.time()
eng.backfill(today=END)
t_sync = time.time() - t0
wh.conn().execute("PRAGMA wal_checkpoint(TRUNCATE)")
st = wh.stats()
months = wh.q("SELECT ym, vouchers, ms, bytes FROM month_state ORDER BY ym")
print(json.dumps({"vouchers": st["vouchers"], "entries": st["entries"], "ledgers": st["ledgers"], "db_mb": st["db_mb"],
                  "backfill_s": round(t_sync, 1), "xml_mb": round(STATS["bytes"] / 1048576, 1), "requests": STATS["requests"],
                  "vouchers_per_s": round(st["vouchers"] / t_sync), "entries_per_s": round(st["entries"] / t_sync),
                  "avg_month_s": round(sum(m[2] for m in months) / len(months) / 1000, 2)}, indent=1))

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
