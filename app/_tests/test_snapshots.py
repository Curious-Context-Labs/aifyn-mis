# -*- coding: utf-8 -*-
"""Snapshot tests: what the app answers today on the synthetic books is the reference (WORKPLAN P0-5).

Builds the synthetic books fresh (tools/make_fixture_db.py, fixed today 2026-11-20), starts the app in-process on a
throw-away copy of app/ (own port, no Tally, no Telegram, no Ollama), calls every GET endpoint of v2_api.md and the
original /api/* endpoints for every company set and period, asks the Q&A questions (qa3.HELP, the Ask bar's Ideas
catalogue as used by test_sample_questions.py, the voice samples' index.json, Hinglish variants) and compares the
replies with the JSON stored under _tests/snapshots/. Volatile fields (timings, sync times, process ids, paths,
whether Tally / voice happen to be available on this PC) are removed before storing or comparing.

Run from app/:     python3 -m pytest _tests/test_snapshots.py -q
Old server:        MIS_SNAPSHOT_SERVER=legacy python3 -m pytest _tests/test_snapshots.py -q   (FastAPI by default)
Write snapshots:   MIS_SNAPSHOT_UPDATE=1 python3 -m pytest _tests/test_snapshots.py -q
                   (only when a WORKPLAN task changes behaviour on purpose; say why in PROGRESS.md)"""
import datetime as dt, json, os, re, shutil, socket, subprocess, sys, tempfile, threading, urllib.parse, urllib.request
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
ROOT = os.path.dirname(APP)
SNAP = os.path.join(HERE, "snapshots")
UPDATE = os.environ.get("MIS_SNAPSHOT_UPDATE") == "1"
TODAY = dt.date(2026, 11, 20)                     # = TODAY in tools/make_fixture_db.py

# company sets (synthetic ids: 1 Acme Trading = main, 2 Alpha Plywood = books from this FY, 3 Beta Infra = stale)
SETS = {"all": "all", "c1": "1", "c2": "2", "c3": "3", "c1-2": "1,2"}
# dashboard periods (from, to) as the page sends them
PERIODS = {"mtd": ("2026-11-01", "2026-11-20"), "lm": ("2026-10-01", "2026-10-31"), "qtd": ("2026-10-01", "2026-11-20"),
           "fy": ("2026-04-01", "2026-11-20"), "lfy": ("2025-04-01", "2026-03-31")}
# the same periods on the Performance / Statements / Ratios screens (mode, month), plus trailing twelve months
MG_PERIODS = {"mtd": ("mom", ""), "lm": ("mom", "2026-10"), "qtd": ("qtd", ""), "fy": ("ytd", ""),
              "lfy": ("ytd", "2026-03"), "ttm": ("ttm", "")}
DRILL = ["sales", "purchases", "expenses", "other_income", "collections", "supplier_payments", "cash_in", "cash_out",
         "net_cash", "profit"]
LIST_KINDS = ["receivables", "payables", "cash_bank", "fixed_deposits", "od", "customer_advances", "supplier_advances",
              "loans_taken", "loans_advances_given", "taxes", "fixed_assets", "investments", "capital"]
# questions whose answer depends on the dashboard period (asked once per period)
PERIOD_QUESTIONS = ["Sales", "Profit", "Expenses", "Collections", "Top customers", "Top 5 expenses", "Cash flow",
                    "Purchases", "Gross margin", "Supplier payments"]
HINGLISH = [
    "kitna cash hai", "bank mein kitna paisa hai", "cash aur bank balance batao", "kaun kitna dena hai",
    "kisko paisa dena hai", "hume kisko payment karna hai", "is mahine ki sales kitni hai", "pichle mahine ki sales",
    "october ki sales batao", "is saal ka profit kitna hai", "pichle saal ka munafa", "october mein kharcha kitna hua",
    "salary ka kharcha october mein", "top 5 kharche is mahine", "aaj ki collection", "is hafte ki collection kitni hai",
    "sabse zyada kya bika is saal", "top 5 suppliers is saal", "sabse bada customer kaun hai", "overdue kitna hai",
    "90 din se purana bakaya", "customers se advance kitna hai", "agle mahine ka cash forecast", "current ratio kya hai",
    "pichle saal ka current ratio", "ebitda pichli quarter ka", "gross margin ka trend dikhao", "nov vs oct sales",
    "data kab tak hai", "entries kab tak hai", "freight ka kharcha october mein", "stock kitna hai",
    "september mein kitna payment kiya", "suppliers ko kitna dena hai", "kitne din mein paisa aata hai",
    "is quarter ki sales", "pichle quarter ka profit", "sales kitni badhi", "gst kitna dena hai", "loan kitna hai",
    "od kitna use hua hai", "fd kitni hai", "rent ka kharcha is saal", "bijli ka kharcha", "top 10 customers is saal",
    "sabse zyada kis cheez ki kharid hui", "pichle hafte ki sales", "kal ki sales", "aaj kitni sales hui",
    "net profit margin kya hai", "debtors days kitne hai", "dscr batao", "mpbf kitna hai", "working capital kitna hai",
]
# plain-English variants of the catalogue questions
ENGLISH = [
    "What is our bank balance?", "How much cash do we have?", "Who are our top debtors?", "List overdue customers",
    "Total payables", "Sales this month", "Sales yesterday", "Sales this quarter", "Purchases last month",
    "Net profit last FY", "Interest expense this year", "Debtor days", "Creditor days", "Quick ratio",
    "Debt equity ratio", "Working capital", "Inventory days", "Closing stock", "GST payable", "Loans outstanding",
]
VOLATILE = {"ms", "pid", "folder", "last_sync", "last_full_sync", "last_deep_sync", "sync", "tally_reachable", "voice",
            "db_mb", "fetch"}
DATETIME = re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?")


def scrub(o):
    """Drop volatile fields; date-times with a time of day (sync / fetch times) become '<time>'."""
    if isinstance(o, dict):
        return {k: scrub(v) for k, v in o.items() if k not in VOLATILE}
    if isinstance(o, list):
        return [scrub(v) for v in o]
    if isinstance(o, str):
        return DATETIME.sub("<time>", o)
    return o


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


@pytest.fixture(scope="module")
def app():
    """The app in this process, on a fresh copy of the synthetic books; returns get(path, **query) -> scrubbed JSON."""
    work = tempfile.mkdtemp(prefix="missnap_")
    copy = os.path.join(work, "app")
    shutil.copytree(APP, copy, ignore=shutil.ignore_patterns("data", "models", "_backup*", "tally_exports", "__pycache__",
                                                             "_tests", "*.log"))
    os.makedirs(os.path.join(copy, "data"))
    db = os.path.join(copy, "data", "mis_warehouse.db")
    subprocess.run([sys.executable, os.path.join(ROOT, "tools", "make_fixture_db.py"), db], check=True,
                   stdout=subprocess.DEVNULL)
    cfg = json.load(open(os.path.join(APP, "config.json"), encoding="utf-8"))
    cfg.update(db_path="data/mis_warehouse.db", auto_sync_minutes=0, today_override=TODAY.isoformat(), ollama="off",
               tally_default_port=_free_port(), voice="off", server_port=_free_port())
    json.dump(cfg, open(os.path.join(copy, "config.json"), "w", encoding="utf-8"), indent=1)
    os.environ.pop("MIS_TELEGRAM_TOKEN", None)
    sys.path.insert(0, copy)
    import mis                                     # the copy's mis.py: reads the copy's config.json and books
    assert os.path.dirname(os.path.abspath(mis.__file__)) == copy
    if os.environ.get("MIS_SNAPSHOT_SERVER") == "legacy":     # the old standard-library server (until P1-3 removes it)
        httpd = mis.MisServer(("127.0.0.1", 0), mis.Handler)
    else:                                                  # FastAPI + uvicorn (WORKPLAN P1-3)
        import web_app
        httpd = web_app.FastServer(0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def get(path, **q):
        u = base + path + ("?" + urllib.parse.urlencode(q) if q else "")
        with urllib.request.urlopen(u, timeout=300) as r:
            body = r.read().decode("utf-8")
        return scrub(json.loads(body))
    yield get
    httpd.shutdown()
    httpd.server_close()
    shutil.rmtree(work, ignore_errors=True)


# ------------------------------------------------------------------ what is asked (one snapshot file per entry)
def calls_for_set(get, c):
    """{snapshot name: [(key, path, query), ...]} for one company set."""
    out = {}

    def add(name, path, **q):
        out.setdefault(name, []).append((path + "?" + urllib.parse.urlencode(sorted(q.items())), path, q))
    for p, (f, t) in PERIODS.items():
        for v in ("/api", "/api/v2"):
            add("overview", v + "/overview", c=c, **{"from": f, "to": t})
            add("bridge", v + "/bridge", c=c, **{"from": f, "to": t})
            for m in DRILL:
                add("drill", v + "/drill", c=c, metric=m, **{"from": f, "to": t})
            for k in LIST_KINDS:
                add("list", v + "/list", c=c, kind=k, asof=t)
        add("aging", "/api/aging", c=c, **{"from": f, "to": t})
        add("attention", "/api/attention", c=c, **{"from": f, "to": t})
    for p, (mode, month) in MG_PERIODS.items():
        mq = {"mode": mode, **({"month": month} if month else {})}
        for v in ("/api", "/api/v2"):
            add("mgmt", v + "/mgmt", c=c, **mq)
            for cmp in ("prev", "ly"):
                add("mgmt_is", v + "/mgmt/is", c=c, cmp=cmp, **mq)
                add("mgmt_bs", v + "/mgmt/bs", c=c, cmp=cmp, **mq)
                add("mgmt_ratios", v + "/mgmt/ratios", c=c, cmp=cmp, **mq)
    for v in ("/api", "/api/v2"):
        for fy in ("", "2024", "2025", "2026"):
            add("mgmt_stock", v + "/mgmt/stock", c=c, **({"fy": fy} if fy else {}))
        add("forecast", v + "/mgmt/forecast", c=c)
        add("sample_questions", v + "/sample_questions", c=c)
        add("search", v + "/search", c=c, q="bank")
        add("search", v + "/search", c=c, q="a")
    add("ux", "/api/ux/brief", c=c)
    add("ux", "/api/ux/movers", c=c)
    add("ux", "/api/ux/alerts", c=c)
    add("ux", "/api/ux/alerts", c=c, since="2026-11-01")
    for side in ("rec", "pay"):
        add("ux_parties", "/api/ux/parties", c=c, side=side)
        for tab in ("owe", "adv"):
            for sort in ("bal", "overdue", "oldest_days", "name"):
                add("ux_parties", "/api/ux/parties/list", c=c, side=side, tab=tab, sort=sort)
        add("ux_parties", "/api/ux/parties/list", c=c, side=side, q="a", sort="name", dir="1", limit="10")
        add("ux_parties", "/api/ux/parties/list", c=c, side=side, offset="5", limit="5")
        rows = get("/api/ux/parties", c=c, side=side).get("rows") or []
        for r in rows[:3]:                       # the party side panel for the three largest parties
            add("ux_parties", "/api/ux/party", c=c, side=side, id=str(r["id"]))
    return out


def questions(get):
    """Every question to ask (no dashboard period), in a fixed order."""
    import qa3
    qs = list(qa3.HELP)
    for c in SETS.values():
        for g in get("/api/v2/sample_questions", c=c)["groups"]:
            qs += [x["q"] for x in g["questions"]]
    qs += [x["text"] for x in json.load(open(os.path.join(HERE, "voice", "index.json"), encoding="utf-8"))]
    qs += HINGLISH + ENGLISH
    seen, out = set(), []
    for q in qs:
        if q not in seen:
            seen.add(q); out.append(q)
    return out


def ask_calls(get, c):
    out = []
    for q in questions(get):
        for v in ("/api", "/api/v2"):
            out.append((f"{v}/ask {q}", v + "/ask", {"q": q, "c": c}))
    for q in PERIOD_QUESTIONS:
        for p, (f, t) in PERIODS.items():
            for v in ("/api", "/api/v2"):
                out.append((f"{v}/ask {q} [{p}]", v + "/ask", {"q": q, "c": c, "from": f, "to": t, "period": p}))
    return out


def ledger_calls(get):
    """One account's entries for the largest receivable, payable, bank and expense of each company, every period."""
    ids = []
    for c in ("1", "2", "3"):
        for k in ("receivables", "payables", "cash_bank"):
            ids += [i["id"] for i in get("/api/list", c=c, kind=k)["items"][:1]]
        ids += [x["id"] for x in get("/api/drill", c=c, metric="expenses")["top"][:1]]
    out = []
    for lid in ids:
        for p, (f, t) in PERIODS.items():
            for v in ("/api", "/api/v2"):
                q = {"id": str(lid), "from": f, "to": t}
                out.append((f"{v}/ledger id={lid} {p}", v + "/ledger", q))
    return out


CASES = [f"{s}__{n}" for s in SETS for n in ("overview", "bridge", "drill", "list", "aging", "attention", "mgmt",
                                              "mgmt_is", "mgmt_bs", "mgmt_ratios", "mgmt_stock", "forecast",
                                              "sample_questions", "search", "ux", "ux_parties", "ask")] + ["meta", "ledger"]


def _check(name, got):
    path = os.path.join(SNAP, name + ".json")
    # one reply per line: compact files, and a diff shows which reply changed
    text = "{\n" + ",\n".join(json.dumps(k, ensure_ascii=False) + ": " + json.dumps(v, ensure_ascii=False, sort_keys=True)
                              for k, v in sorted(got.items())) + "\n}\n"
    if UPDATE:
        os.makedirs(SNAP, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        return
    assert os.path.exists(path), f"no snapshot {name}.json (write with MIS_SNAPSHOT_UPDATE=1 only if the task says so)"
    want = json.load(open(path, encoding="utf-8"))
    got = json.loads(text)                         # same JSON round trip as the stored file
    if got != want:
        diff = [k for k in sorted(set(want) | set(got)) if want.get(k) != got.get(k)]
        pytest.fail(f"{name}: {len(diff)} of {len(want)} replies differ from the snapshot, first: {diff[:5]}")


_CACHE = {}


@pytest.mark.parametrize("name", CASES)
def test_snapshot(app, name):
    get = app
    if name == "meta":
        got = {p: get(p) for p in ("/api/meta", "/api/v2/meta")}
    elif name == "ledger":
        got = {k: get(p, **q) for k, p, q in ledger_calls(get)}
    else:
        s, n = name.split("__")
        c = SETS[s]
        if n == "ask":
            assert len(questions(get)) >= 150, "WORKPLAN P0-5 asks for at least 150 questions"
            got = {k: get(p, **q) for k, p, q in ask_calls(get, c)}
        else:
            if s not in _CACHE:
                _CACHE[s] = calls_for_set(get, c)
            got = {k: get(p, **q) for k, p, q in _CACHE[s].get(n, [])}
    _check(name, got)


if __name__ == "__main__":                         # also runs as a plain script, like the other test files
    sys.exit(pytest.main([os.path.abspath(__file__), "-q"]))
