# -*- coding: utf-8 -*-
"""Closing stock entered in one view must show in every figure of both views.

Runs a throw-away copy of the MIS (temp folder, copy of the books DB) and enters stock through the
same API the Stock values page uses (POST /api/mgmt/stock - identical in the original and the new
dashboard), then checks the original view's APIs, the new view's APIs (/api/v2/..., Today tiles,
Ask bar / Telegram engine, ratios) and, if Playwright + Chrome are available, the rendered new page.
Every test value is removed again at the end.

  python _tests/test_stock_sync.py            (uses app/data/mis_warehouse.db)
  MIS_TEST_DB=path\\to\\mis_warehouse.db python _tests/test_stock_sync.py"""
import json, os, re, shutil, socket, sqlite3, subprocess, sys, tempfile, time, urllib.parse, urllib.request, urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, HERE)
import books                         # test books: real ones if present, else the synthetic books
RES = {"pass": 0, "fail": 0, "fails": []}


def check(name, ok, detail=""):
    RES["pass" if ok else "fail"] += 1
    if not ok:
        RES["fails"].append(f"{name} | {str(detail)[:300]}")
    print("PASS" if ok else "FAIL", name, "" if ok else "| " + str(detail)[:300], flush=True)
    return ok


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


WORK = tempfile.mkdtemp(prefix="stktest_")
COPY = os.path.join(WORK, "app")
shutil.copytree(APP, COPY, ignore=shutil.ignore_patterns("data", "models", "_backup*", "tally_exports", "__pycache__", "_tests", "*.log"))
os.makedirs(os.path.join(COPY, "data"))
DB = os.path.join(COPY, "data", "mis_warehouse.db")
shutil.copy2(books.DB, DB)
if books.IS_FIXTURE:                 # the synthetic books carry month-end stock fetched from "Tally"; this test starts
    with sqlite3.connect(DB) as _c:  # from books without stock values, as the real books have, and adds its own
        _c.execute("DELETE FROM closing_stock")
PORT = free_port()
cfg = json.load(open(os.path.join(APP, "config.json"), encoding="utf-8"))
cfg.update(server_port=PORT, db_path=DB, auto_sync_minutes=0, stock_edit_enabled=True, **books.config_extra())
json.dump(cfg, open(os.path.join(COPY, "config.json"), "w"), indent=1)
BASE = f"http://127.0.0.1:{PORT}"


def get(p, **q):
    with urllib.request.urlopen(BASE + p + ("?" + urllib.parse.urlencode(q) if q else ""), timeout=120) as r:
        return json.load(r)


def post(p, d):
    r = urllib.request.Request(BASE + p, data=json.dumps(d).encode(), headers={"Content-Type": "application/json", "X-MIS": "1"})
    with urllib.request.urlopen(r, timeout=60) as x:
        return json.load(x)


def put_stock(cid, date, value):
    return post("/api/mgmt/stock", {"company_id": cid, "as_of": date, "value": value, "note": "TEST stock sync"})


env = dict(os.environ)
env.pop("MIS_TELEGRAM_TOKEN", None)
proc = subprocess.Popen([sys.executable, "mis.py", "--no-sync", "--no-browser"], cwd=COPY, env=env,
                        stdout=open(os.path.join(WORK, "mis.log"), "w"), stderr=subprocess.STDOUT)
try:
    for _ in range(120):
        try:
            get("/api/meta"); break
        except Exception:
            time.sleep(0.5)
    import qa3
    F = qa3._fmt
    today = get("/api/meta").get("today") or time.strftime("%Y-%m-%d")
    FY = int(today[:4]) if int(today[5:7]) >= 4 else int(today[:4]) - 1
    OPEN, SEP, OCT, AUG = f"{FY}-03-31", f"{FY}-09-30", f"{FY}-10-31", f"{FY}-08-31"
    MON_OCT, YTD_NOW = f"{FY}-10", today[:7]
    with sqlite3.connect(DB) as c:
        cos = [r[0] for r in c.execute("SELECT id FROM companies ORDER BY id")]
        PRE = c.execute("SELECT COUNT(*) FROM closing_stock").fetchone()[0]     # the PC's own entries (e.g. Veya) stay untouched
        check("setup:no stock entries for the two test companies before the test",
              c.execute("SELECT COUNT(*) FROM closing_stock WHERE company_id IN (?, ?)", (books.cid("new_fy", 10), books.cid("main", 11))).fetchone()[0] == 0)
    A_, B_ = books.cid("main", 11), books.cid("new_fy", 10)   # real: ALPHA PLYWOOD, Beta Infra and Energy; synthetic: Acme, Alpha Plywood (books this FY)
    SA, SB, SAB = str(A_), str(B_), f"{A_},{B_}"
    VALS = {A_: {OPEN: 15000000, SEP: 18000000, OCT: 20000000}, B_: {OPEN: 5000000, SEP: 6000000, OCT: 6500000}}

    def mg(c, mode, month, v2=True):
        return get("/api/v2/mgmt" if v2 else "/api/mgmt", c=c, mode=mode, month=month)["headline"]["periods"]["cur"]["pl"]

    base = {c: {"oct": mg(c, "mom", MON_OCT), "ytd_oct": mg(c, "ytd", MON_OCT), "kpi": get("/api/overview", c=c, **{"from": f"{FY}-04-01", "to": today})["kpi"]}
            for c in (SA, SB, SAB, "all")}
    check("setup:before entry, October P&L is before stock", not base[SA]["oct"]["gp_adjusted"])

    # ---------------------------------------------------------------- enter stock (the Stock values page's API)
    for cid, vs in VALS.items():
        for d, v in vs.items():
            check(f"enter:{cid} {d} = {v}", put_stock(cid, d, v).get("ok") is True)

    # both views read the same table through the same endpoint
    st = get("/api/mgmt/stock", c=SAB, fy=FY)
    for co in st["companies"]:
        got = {r["date"]: (r["value"], r["source"]) for r in co["rows"] if r["value"] is not None}
        exp = {d: (float(v), "manual") for d, v in VALS[co["company_id"]].items()}
        check(f"panel:/api/mgmt/stock lists the entries for {co['name']}", got == exp, got)

    # ---------------------------------------------------------------- P&L (Statements in both views)
    for c, chg_oct, chg_ytd in ((SA, 2000000, 5000000), (SB, 500000, 1500000), (SAB, 2500000, 6500000)):
        o, y = mg(c, "mom", MON_OCT), mg(c, "ytd", MON_OCT)
        bo, by = base[c]["oct"], base[c]["ytd_oct"]
        check(f"pl:[{c}] October is stock-adjusted, change = {chg_oct}", o["gp_adjusted"] and abs(o["stock"]["change"] - chg_oct) < 1, o["stock"])
        check(f"pl:[{c}] October net profit = before-stock + change", abs(o["net_profit"] - (bo["net_profit"] + chg_oct)) < 1, (o["net_profit"], bo["net_profit"]))
        check(f"pl:[{c}] YTD to Oct net profit = before-stock + change", y["gp_adjusted"] and abs(y["net_profit"] - (by["net_profit"] + chg_ytd)) < 1)
        old = mg(c, "ytd", MON_OCT, v2=False)
        check(f"pl:[{c}] original view and new view give the same YTD-Oct profit", abs(old["net_profit"] - y["net_profit"]) < 0.01)
    s1, s2, s12 = (mg(c, "ytd", MON_OCT)["net_profit"] for c in (SA, SB, SAB))
    check(f"pl:{A_}+{B_} total = Alpha + Beta", abs(s12 - (s1 + s2)) < 1, (s12, s1, s2))
    isd = get("/api/v2/mgmt/is", c=SA, mode="ytd", month=YTD_NOW)
    stl = [l for l in isd.get("lines", []) if l.get("key") == "stock"]
    if YTD_NOW != MON_OCT:
        check("pl:FY-to-date to this month says 'stock known to 31 Oct' (link to that period)", stl and stl[0].get("cur_upto") == OCT, stl[0] if stl else isd.keys())

    # ---------------------------------------------------------------- new view's Today tiles (/api/overview kpi + monthly)
    for c in (SA, SB, SAB):
        ov = get("/api/overview", c=c, **{"from": f"{FY}-04-01", "to": today})
        ps = ov["kpi"]["profit_stock"]
        y = mg(c, "ytd", MON_OCT)
        want = "after_stock" if today == OCT else "after_stock_upto"
        check(f"today:[{c}] Profit tile is after stock ({want}, to {OCT})", ps["basis"] == want and ps["to"] == OCT and abs(ps["value"] - y["net_profit"]) < 1, ps)
        oc = [m for m in ov["monthly"] if m["ym"] == int(MON_OCT.replace("-", ""))]
        check(f"today:[{c}] October in the profit trend is after stock", oc and oc[0]["profit_stock_adj"] and abs(oc[0]["profit"] - mg(c, "mom", MON_OCT)["net_profit"]) < 1, oc)
        dr = get("/api/drill", c=c, metric="profit", **{"from": f"{FY}-04-01", "to": today})
        check(f"today:[{c}] profit drill carries the after-stock figure", dr.get("after_stock", {}).get("basis") == want)
    ps_all = get("/api/overview", c="all", **{"from": f"{FY}-04-01", "to": today})["kpi"]["profit_stock"]
    check("today:[All] stays before stock while other companies have no stock values (no guessing)", ps_all["basis"] == "before_stock", ps_all)

    # ---------------------------------------------------------------- Ask bar / Telegram engine (qa3 via /api/v2/ask)
    def ask(q, c):
        return get("/api/v2/ask", q=q, c=c, **{"from": f"{FY}-04-01", "to": today, "period": "fy"})
    for c in (SA, SAB):
        r = ask("profit in October", c)
        o = mg(c, "mom", MON_OCT)
        check(f"ask:[{c}] 'profit in October' is after closing stock and matches the P&L", "after closing stock" in r["headline"] and F(abs(o["net_profit"])) in r["headline"], r["headline"])
        r = ask("profit this year", c)
        y = mg(c, "ytd", MON_OCT)
        check(f"ask:[{c}] 'profit this year' adds the after-stock figure to 31 Oct", "after closing stock to 31 Oct" in r["headline"] and F(y["net_profit"]) in r["headline"], r["headline"])
        r = ask("gross margin in October", c)
        check(f"ask:[{c}] 'gross margin in October' uses the stock-adjusted gross profit", F(o["gross_profit"]) in r["headline"], r["headline"])
        r = ask("inventory days in October", c)
        check(f"ask:[{c}] 'inventory days in October' is worked out", re.search(r"\*[\d.]+ days\*", r["headline"]) is not None, r["headline"])
    r = ask("profit this year", "all")
    check("ask:[All] note says which companies have stock and how to complete it", "entered for" in (r.get("note") or "") and "enter 0" in (r.get("note") or ""), r.get("note"))

    # ---------------------------------------------------------------- ratios (both views use /api/.../mgmt/ratios)
    R = {x["key"]: x for x in get("/api/v2/mgmt/ratios", c=SA, mode="ytd", month=MON_OCT)["ratios"]}
    check("ratios:inventory turnover worked out with the entered stock", R["s3_inv"]["cur"] is not None, R["s3_inv"])
    check("ratios:inventory days worked out with the entered stock", R["b_stockdays"]["cur"] is not None, R["b_stockdays"])

    # ---------------------------------------------------------------- All companies once every company has stock
    others = [c for c in cos if c not in VALS]
    with sqlite3.connect(DB) as c:      # the PC's own entries on these dates are put back afterwards
        KEEP = c.execute(f"SELECT company_id, as_of, value FROM closing_stock WHERE source='manual' AND as_of IN ({OPEN.replace('-', '')}, {OCT.replace('-', '')})").fetchall()
    for c in others:
        put_stock(c, OPEN, 0); put_stock(c, OCT, 0)
    y = mg("all", "ytd", MON_OCT)
    by = base["all"]["ytd_oct"]
    check("all:All companies YTD-Oct is stock-adjusted once every company has stock (0 = holds none)", y["gp_adjusted"] and abs(y["stock"]["change"] - 6500000) < 1, y["stock"]["change"])
    check("all:All companies net profit = before-stock + 65 L", abs(y["net_profit"] - (by["net_profit"] + 6500000)) < 1)
    ps_all = get("/api/overview", c="all", **{"from": f"{FY}-04-01", "to": today})["kpi"]["profit_stock"]
    check("all:All companies Profit tile is after stock to 31 Oct", ps_all["basis"].startswith("after_stock") and abs(ps_all["value"] - y["net_profit"]) < 1, ps_all)
    for c in others:
        put_stock(c, OPEN, None); put_stock(c, OCT, None)
    for cid, d, v in KEEP:
        put_stock(cid, f"{str(d)[:4]}-{str(d)[4:6]}-{str(d)[6:]}", v)

    # ---------------------------------------------------------------- change is live (no restart) + precedence
    put_stock(A_, OCT, 21000000)
    check("live:changing a value shows at once (no restart)", abs(mg(SA, "mom", MON_OCT)["stock"]["change"] - 3000000) < 1)
    put_stock(A_, OCT, 20000000)
    with sqlite3.connect(DB) as c:      # a value 'fetched from Tally' for two dates
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        c.execute("INSERT INTO closing_stock(company_id, as_of, source, value, note, updated_at) VALUES (?,?,?,?,?,?)", (A_, int(AUG.replace("-", "")), "tally", 17000000, "TEST", now))
        c.execute("INSERT INTO closing_stock(company_id, as_of, source, value, note, updated_at) VALUES (?,?,?,?,?,?)", (A_, int(OCT.replace("-", "")), "tally", 19000000, "TEST", now))
    put_stock(A_, SEP, 18000000)        # any save refreshes the figures
    rows = {r["date"]: r for r in get("/api/mgmt/stock", c=SA, fy=FY)["companies"][0]["rows"]}
    check("rule:entered value wins over a fetched one (31 Oct)", rows[OCT]["value"] == 20000000 and rows[OCT]["source"] == "manual" and rows[OCT]["tally"] == 19000000, rows[OCT])
    check("rule:fetched value used where nothing is entered (31 Aug)", rows[AUG]["value"] == 17000000 and rows[AUG]["source"] == "tally", rows[AUG])
    check("rule:September P&L now stock-adjusted (Aug fetched, Sep entered)", mg(SA, "mom", f"{FY}-09")["gp_adjusted"])
    with sqlite3.connect(DB) as c:
        c.execute("DELETE FROM closing_stock WHERE source='tally' AND note='TEST'")

    # ---------------------------------------------------------------- a company with no books this FY (e.g. Veya: books till 31 Mar)
    STALE, ADDED = None, []
    fy0 = f"{FY}-04-01"
    for co in get("/api/meta").get("companies", []):
        to = str((co.get("stats") or {}).get("to") or "")
        if len(to) == 8 and f"{to[:4]}-{to[4:6]}-{to[6:]}" < fy0 and to[4:] == "0331":
            with sqlite3.connect(DB) as c:
                own = c.execute("SELECT COUNT(*) FROM closing_stock WHERE company_id=?", (co["id"],)).fetchone()[0]
            key = (to, own)        # the most recent such company, preferring one with its own stock entries (Veya on the PC)
            if not STALE or key > SKEY:
                STALE, SKEY = (co["id"], f"{to[:4]}-{to[4:6]}-{to[6:]}"), key
    if STALE:
        sc, sto = STALE
        SFY0, sopen = f"{int(sto[:4]) - 1}-04-01", f"{int(sto[:4]) - 1}-03-31"
        with sqlite3.connect(DB) as c:
            have = {r[0] for r in c.execute("SELECT as_of FROM closing_stock WHERE company_id=?", (sc,))}
        for d, v in ((sopen, 800000), (sto, 1200000)):         # use the PC's own values when present
            if int(d.replace("-", "")) not in have:
                put_stock(sc, d, v); ADDED.append(d)
        P = {"from": SFY0, "to": sto, "period": "fy"}
        ov = get("/api/overview", c=str(sc), **P)["kpi"]
        mgp = get("/api/v2/mgmt", c=str(sc), mode="ytd", month=sto[:7])["headline"]["periods"]["cur"]["pl"]
        SPL = mgp["net_profit"]
        check(f"stale:[{sc}] FY P&L is stock-adjusted (stock known at both ends)", mgp["gp_adjusted"], mgp.get("stock"))
        check(f"stale:[{sc}] Profit tile = after-stock profit", ov["profit_stock"]["basis"] == "after_stock" and abs(ov["profit_stock"]["value"] - SPL) < 1, ov["profit_stock"])
        pr = get("/api/v2/ask", q="profit", c=str(sc), **P)
        gm = get("/api/v2/ask", q="gross margin", c=str(sc), **P)
        check(f"stale:[{sc}] Ask 'profit' is after closing stock, same as Statements", "after closing stock" in pr["headline"] and F(abs(SPL)) in pr["headline"], pr["headline"])
        check(f"stale:[{sc}] Ask 'profit' names the period 'books till ...'", "books till" in pr["headline"], pr["headline"])
        check(f"stale:[{sc}] 'gross margin' and 'profit' agree on the basis (both after stock)", "after closing stock" in pr["headline"] and abs(pr["value"] - SPL) < 1 and gm.get("value") is not None, (pr["headline"], gm["headline"]))
        sm = get("/api/v2/ask", q="summary", c=str(sc))
        check(f"stale:[{sc}] summary shows last FY with books, not 'sales this FY ₹0'", "books till" in sm["headline"] and "this FY *₹0*" not in sm["headline"], sm["headline"])
    else:
        print("SKIP stale-company checks (no company whose books end on 31 Mar before this FY)")

    # ---------------------------------------------------------------- the new page really shows the table (Playwright, optional)
    try:
        from playwright.sync_api import sync_playwright
        chrome = next((p for p in ("/opt/google/chrome/chrome", r"C:\Program Files\Google\Chrome\Application\chrome.exe") if os.path.exists(p)), None)
        with sync_playwright() as p:
            b = p.chromium.launch(executable_path=chrome, args=["--no-sandbox"]) if chrome else p.chromium.launch()
            pg = b.new_page(viewport={"width": 1400, "height": 1000})
            pg.goto(BASE + f"/v2?c={SAB}"); pg.wait_for_timeout(3000)
            pg.click("text=Statements"); pg.wait_for_timeout(2000)
            pg.get_by_role("tab", name="Stock values").first.click(); pg.wait_for_timeout(2500)
            vis = pg.evaluate("()=>[...document.querySelectorAll('input[data-stin]')].filter(e=>e.offsetParent!==null).map(e=>[e.dataset.stin,e.value])")
            shot = os.path.join(WORK, "v2_stock_values.png"); pg.screenshot(path=shot, full_page=True)
            vals = dict(vis)
            check("page:new view's Stock values table is visible with the entered values",
                  vals.get(f"{A_}|{OCT}", "").replace(",", "") == "20000000" and vals.get(f"{B_}|{OPEN}", "").replace(",", "") == "5000000", list(vals.items())[:4])
            # enter one value in the new page and read it back through the original view's API
            box = pg.locator(f'input[data-stin="{A_}|{AUG}"]'); box.fill("1700000"); box.press("Enter"); pg.wait_for_timeout(2500)
            rows = {r["date"]: r for r in get("/api/mgmt/stock", c=SA, fy=FY)["companies"][0]["rows"]}
            check("page:a value typed in the new view reaches the original view's API", rows[AUG]["value"] == 1700000 and rows[AUG]["source"] == "manual", rows[AUG])
            put_stock(A_, AUG, None)
            pg.goto(BASE + f"/v2?c={SA}"); pg.wait_for_timeout(3000)
            pg.get_by_text("Today", exact=True).first.click(); pg.wait_for_timeout(2500)     # the page remembers the last view
            pg.wait_for_selector("text=Profit ·", timeout=20000)
            tile = pg.evaluate("()=>{const b=[...document.querySelectorAll('button')].find(x=>/Profit ·/.test(x.innerText));return b?b.innerText:''}")
            check("page:Today's Profit tile says 'after stock to 31 Oct'", "after stock to 31 Oct" in tile, tile)
            print("  screenshot:", shot)
            # a company whose books end before this FY opens on the latest FY with data, not on zeros
            if STALE:
                sc, sto = STALE
                pg.goto(BASE + f"/v2?c={sc}"); pg.wait_for_timeout(3000)
                pg.get_by_text("Today", exact=True).first.click(); pg.wait_for_timeout(3000)
                st_ = pg.evaluate("()=>[S.from,S.to,periodName()]")
                check(f"stale:[{sc}] new view opens on the FY that has books, to the last entry", st_[0] == SFY0 and st_[1] == sto, st_)
                check(f"stale:[{sc}] period is named 'books till ...'", "books till" in st_[2], st_)
                tile = pg.evaluate("()=>{const b=[...document.querySelectorAll('button')].find(x=>/Profit ·/.test(x.innerText));return b?b.innerText:''}")
                check(f"stale:[{sc}] Profit tile is after stock and not zero", "after stock" in tile and "₹0\n" not in tile + "\n", (tile, F(SPL)))
                shot2 = os.path.join(WORK, "v2_stale_company.png"); pg.screenshot(path=shot2)
                pg2 = b.new_page(viewport={"width": 1400, "height": 1000})
                pg2.goto(BASE + f"/?c={sc}"); pg2.wait_for_timeout(3500)
                st2 = pg2.evaluate("()=>[S.from,S.to,periodName()]")
                check(f"stale:[{sc}] original view opens on the same period", st2[:2] == st_[:2], st2)
                print("  screenshot:", shot2)
            b.close()
    except ImportError:
        print("SKIP page checks (Playwright not installed)")
    except Exception as e:
        check("page:checks ran without a browser error", False, repr(e))

    # ---------------------------------------------------------------- clean up: remove every test value
    for cid, vs in VALS.items():
        for d in vs:
            put_stock(cid, d, None)
    for d in ADDED:
        put_stock(STALE[0], d, None)
    with sqlite3.connect(DB) as c:
        n = c.execute("SELECT COUNT(*) FROM closing_stock").fetchone()[0]
    check("cleanup:all test stock values removed (the PC's own entries kept)", n == PRE, (n, PRE))
    after = mg(SA, "mom", MON_OCT)
    check("cleanup:figures back to the before-stock values", not after["gp_adjusted"] and abs(after["net_profit"] - base[SA]["oct"]["net_profit"]) < 0.01)
finally:
    proc.terminate()
    try:
        proc.wait(10)
    except Exception:
        proc.kill()

print(f"\nTOTAL: {RES['pass']} passed, {RES['fail']} failed  (work folder {WORK})")
for f in RES["fails"]:
    print("  FAILED:", f)
sys.exit(1 if RES["fail"] else 0)
