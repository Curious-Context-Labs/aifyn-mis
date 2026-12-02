"""Independent cross-check of the v3 Q&A against the RAW Tally XML.
The expected numbers here are computed from scratch with a separate, simple
parser (regex over the XML files) - no warehouse / analytics code is used."""
import sys, os, re, glob, datetime as dt
from collections import defaultdict
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(HERE, ".."))
RAW = sys.argv[1]; DB = sys.argv[2]
TODAY = dt.date(2026, 11, 9)

def txt(b):
    return b.decode("utf-8", "replace")
def unesc(s):
    s = re.sub(r"&#\d+;", " ", s)
    return re.sub(r"\s+", " ", s.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&apos;", "'")).strip()
# groups / ledgers
G = {}
for m in re.finditer(r"<R>\s*<N>(.*?)</N>\s*<P>(.*?)</P>\s*<R>(.*?)</R>", txt(open(f"{RAW}/groups_lean.xml", "rb").read()), re.S):
    G[unesc(m.group(1))] = unesc(m.group(3))
LED = {}
for m in re.finditer(r"<R>\s*<N>(.*?)</N>\s*<P>(.*?)</P>\s*<O>(.*?)</O>\s*<C>(.*?)</C>", txt(open(f"{RAW}/ledgers_lean.xml", "rb").read()), re.S):
    LED[unesc(m.group(1))] = {"parent": unesc(m.group(2)), "open": -float(m.group(3) or 0)}
def prim(l):
    p = LED.get(l, {}).get("parent", "")
    return G.get(p, p)
CASH = {l for l in LED if prim(l) in ("Bank Accounts", "Cash-in-Hand")}
REV = {"Sales Accounts": "sales", "Purchase Accounts": "purchase", "Direct Expenses": "exp", "Indirect Expenses": "exp",
       "Direct Incomes": "inc", "Indirect Incomes": "inc"}
V = []
for f in sorted(glob.glob(f"{RAW}/vch_*.xml")):
    for m in re.finditer(r"<V>(.*?)</V>", txt(open(f, "rb").read()), re.S):
        b = m.group(1)
        g = lambda t: unesc((re.search(rf"<{t}>(.*?)</{t}>", b, re.S) or [None, ""])[1])
        if g("C") == "Yes" or g("O") == "Yes" or g("T") in ("Delivery Note", "Sales Order", "Stock Journal"):
            continue
        d = dt.datetime.strptime(g("D"), "%Y%m%d").date()
        es = [(unesc(e.group(1)), -float(e.group(2))) for e in re.finditer(r"<L>(.*?)</L>\s*<M>(.*?)</M>", b, re.S)]
        V.append((d, g("T"), es))

def bal(l, d=TODAY):
    return LED[l]["open"] + sum(a for vd, t, es in V if vd <= d for x, a in es if x == l)
def flow(cat, d1, d2):  # sign: sales/inc credit positive; purchase/exp debit positive
    s = sum(a for vd, t, es in V if d1 <= vd <= d2 for l, a in es if REV.get(prim(l)) == cat)
    return -s if cat in ("sales", "inc") else s
def cashv(d1, d2):
    return [(vd, es) for vd, t, es in V if d1 <= vd <= d2 and any(l in CASH for l, a in es)]
def collections(d1, d2):
    return sum(-a for vd, es in cashv(d1, d2) for l, a in es if prim(l) == "Sundry Debtors" and a < 0)
def paid_to(party, d1, d2):
    return sum(a for vd, es in cashv(d1, d2) for l, a in es if l == party and a > 0)
def recv_from(party, d1, d2):
    return sum(-a for vd, es in cashv(d1, d2) for l, a in es if l == party and a < 0)
def heads(pred, d1, d2):
    return sum(a for vd, t, es in V if d1 <= vd <= d2 for l, a in es if REV.get(prim(l)) == "exp" and pred(l))
def M(y, m):
    a = dt.date(y, m, 1); b = (dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)); return a, b
def mx(a, b): return a, min(b, TODAY)
cash_now = sum(bal(l) for l in CASH)
deb = [bal(l) for l in LED if prim(l) == "Sundry Debtors"]
cre = [bal(l) for l in LED if prim(l) == "Sundry Creditors"]
fy = dt.date(2026, 4, 1)
VAR = next(l for l in LED if l.startswith("VARAV"))
MEL = next(l for l in LED if l.startswith("MELEK"))
ABIL = next(l for l in LED if l.startswith("ABIL"))
tax = -sum(bal(l) for l in LED if prim(l) == "Duties & Taxes")
sal = lambda l: "salary" in l.lower() or "salary" in LED[l]["parent"].lower() or "wages" in l.lower()
EXP = {
    "how much money do I have": cash_now,
    "who owes us": sum(x for x in deb if x > 0),
    "whom do we owe": -sum(x for x in cre if x < 0),
    "advances from customers": -sum(x for x in deb if x < 0),
    "advances to suppliers": sum(x for x in cre if x > 0),
    "December sales": flow("sales", *M(2025, 12)),
    "October expenses": flow("exp", *M(2026, 10)),
    "salary expenses in October": heads(sal, *M(2026, 10)),
    "collections this week": collections(TODAY - dt.timedelta(days=TODAY.weekday()), TODAY),
    "collection today": collections(TODAY, TODAY),
    "collections last month": collections(*M(2026, 10)),
    "sale last month": flow("sales", *M(2026, 10)),
    "payments to VARAV in September": paid_to(VAR, *M(2026, 9)),
    "Nov vs Oct sales": flow("sales", *mx(*M(2026, 11))) - flow("sales", *M(2026, 10)),
    "Sept vs Aug sales": flow("sales", *M(2026, 9)) - flow("sales", *M(2026, 8)),
    "profit this FY": flow("sales", fy, TODAY) + flow("inc", fy, TODAY) - flow("purchase", fy, TODAY) - flow("exp", fy, TODAY),
    "cash flow last month": sum(bal(l, M(2026, 10)[1]) - bal(l, M(2026, 9)[1]) for l in CASH),
    "purchases in July 2026": flow("purchase", *M(2026, 7)),
    "sales in May": flow("sales", *M(2026, 5)),
    "receipts from melek in July 2026": recv_from(MEL, *M(2026, 7)),
    "ABIL balance": abs(bal(ABIL)),
    "Abhijit Jena balance": abs(bal("Abhijit Jena")),
    "GST position": tax,
    "expenses in FY 2025-26": flow("exp", dt.date(2025, 4, 1), dt.date(2026, 3, 31)),
    "sales FY 2025-26": flow("sales", dt.date(2025, 4, 1), dt.date(2026, 3, 31)),
    "collections in March 2026": collections(*M(2026, 3)),
    "rent expenses this FY": heads(lambda l: "rent" in re.findall(r"[a-z]+", (l + " " + LED[l]["parent"]).lower()), fy, TODAY),
    "freight expenses in August": heads(lambda l: any(w in (l + " " + LED[l]["parent"]).lower() for w in ("freight", "transport", "cartage", "courier", "logistic", "shipping")), *M(2026, 8)),
    "sales this month": flow("sales", *mx(*M(2026, 11))),
    "how much did we pay ABIL in May 2026": paid_to(ABIL, *M(2026, 5)),
    "purchases last quarter": flow("purchase", dt.date(2026, 7, 1), dt.date(2026, 9, 30)),
    "kitna paisa hai bank mein": cash_now,
    "pichle mahine ka kharcha": flow("exp", *M(2026, 10)),
}
import warehouse as W, analytics as A, qa3
an = A.Analytics(W.Warehouse(DB))
ok = 0
for q, exp in EXP.items():
    r = qa3.answer(q, an, [1], TODAY)
    got = r.get("value")
    good = isinstance(got, (int, float)) and abs(got - exp) < 1.0
    ok += good
    print(f"{'PASS' if good else 'FAIL'}  {q:42s} expected {exp:>16,.2f}  got {got if not isinstance(got,(int,float)) else f'{got:,.2f}':>16}  | {r.get('headline','')[:110]}")
# bridge reconciliation and ledger tie-out
cf = an.cash_flow([1], fy, TODAY)
print("Bridge FY26-27: opening", cf["opening"], "+ net", cf["net_change"], "= closing", cf["closing"], "| diff", cf["difference"])
indep_open = sum(bal(l, fy - dt.timedelta(days=1)) for l in CASH)
print("Independent opening", round(indep_open, 2), "closing", round(cash_now, 2))
print(f"\n{ok}/{len(EXP)} answers match the independent calculation")
