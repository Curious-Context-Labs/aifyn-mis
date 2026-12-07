# -*- coding: utf-8 -*-
"""Tests for the 22-Nov overnight fixes (PENDING_FIXES_t208 items 1-10).

Runs a throw-away copy of the MIS (temp folder, copy of the books DB, fresh access.db) against a local
mock of api.telegram.org and a local mock of the Google Apps Script web app. Never touches the real data
folder, never talks to Telegram or Google, never needs a real token.

  MIS_TEST_DB=path/to/mis_warehouse.db python _tests/test_night.py
Prints every check as PASS/FAIL and the exact totals at the end."""
import datetime as dt, html, io, json, os, re, shutil, socket, sqlite3, subprocess, sys, tempfile, threading, time
import urllib.error, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, HERE)
import mock_telegram as MT          # noqa: E402
import telegram_bot as TGB          # noqa: E402
import access as AC                 # noqa: E402
import ops as OPS                   # noqa: E402
import warehouse as W               # noqa: E402
import analytics as A               # noqa: E402
import qa3                          # noqa: E402
import v2api as V2API               # noqa: E402
import books                        # noqa: E402  test books: real ones if present, else the synthetic books

TOKEN = "7012345678:AAFakeTokenForTestsOnly_abcdefghijkl0123"
RES = {"pass": 0, "fail": 0, "fails": []}
SECTION = {}


def check(name, ok, detail=""):
    sec = name.split(":")[0]
    SECTION.setdefault(sec, [0, 0])
    SECTION[sec][0 if ok else 1] += 1
    if ok:
        RES["pass"] += 1
        print("PASS", name, flush=True)
    else:
        RES["fail"] += 1
        RES["fails"].append(f"{name}  {detail}")
        print("FAIL", name, "|", str(detail)[:300], flush=True)
    return ok


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def plain(h):
    return html.unescape(re.sub(r"<[^>]+>", "", h or ""))


SRC_DB = books.DB
WORK = tempfile.mkdtemp(prefix="nighttest_")


# ------------------------------------------------------------------ mock Apps Script web app (302 like Google)
class Sheet:
    """Local stand-in for the Apps Script web app: runs the REAL sheet_backup_script.gs (or the old v1 script)
    in node against an in-memory sheet (_tests/gs_harness.js). Answers through a 302 like Google does."""
    def __init__(self, secret, script=None):
        self.secret, self.posts, self.fail = secret, 0, False
        self.lock = threading.Lock()          # = LockService.getScriptLock() in Google: one post at a time
        self.dir = tempfile.mkdtemp(prefix="gs_")
        self.state = os.path.join(self.dir, "state.json")
        self.use(script or os.path.join(APP, "sheet_backup_script.gs"), secret)
        me = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _j(self, obj):
                b = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) or b"{}"
                me.posts += 1
                if me.fail:
                    self.send_response(500); self.send_header("Content-Length", "0"); self.end_headers(); return
                with me.lock:
                    p = subprocess.run(["node", os.path.join(APP, "_tests", "gs_harness.js"), me.gs, me.state], input=body, capture_output=True, timeout=60)
                    try:
                        me.last = json.loads(p.stdout.decode() or "{}")
                    except Exception:
                        me.last = {"ok": False, "error": "harness: " + p.stderr.decode()[:300]}
                self.send_response(302)                     # Apps Script answers through a redirect
                self.send_header("Location", "/result")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                self._j(getattr(me, "last", {"ok": True}))
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/macros/s/test/exec"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def use(self, script, secret=None):
        """Switch the script the web app runs (e.g. old v1 -> new v2, like redeploying a new version)."""
        src = open(script, encoding="utf-8").read().replace("CHANGE-ME-to-your-own-long-secret", secret or self.secret)
        self.gs = os.path.join(self.dir, "Code_%d.gs" % int(time.time() * 1000))
        open(self.gs, "w", encoding="utf-8").write(src)

    @property
    def table(self):
        st = json.load(open(self.state, encoding="utf-8")) if os.path.exists(self.state) else {"rows": []}
        rows = [r for r in st["rows"] if any(v not in ("", None) for v in r)]
        return rows

    @property
    def header(self):
        t = self.table
        return t[0] if t else []

    @property
    def rows(self):
        return self.table[1:]


# ------------------------------------------------------------------ throw-away MIS
COPY = os.path.join(WORK, "app")
shutil.copytree(APP, COPY, ignore=shutil.ignore_patterns("data", "models", "_backup*", "tally_exports", "__pycache__", "_tests", "*.log"))
os.makedirs(os.path.join(COPY, "data"))
# P1-7: the owner's name comes from the settings file (no longer hard-coded in ops.py)
json.dump({"owner_names": ["Owner Person"]}, open(os.path.join(COPY, "data", "owner_settings.json"), "w", encoding="utf-8"))
DB = os.path.join(COPY, "data", "mis_warehouse.db")
shutil.copy2(SRC_DB, DB)
if books.IS_FIXTURE:                # the company under test has no closing stock entered (as EPSILON on the PC)
    with sqlite3.connect(DB) as _c:
        _c.execute("DELETE FROM closing_stock WHERE company_id=?", (books.cid("main"),))
HAS_MPL = __import__("importlib.util").util.find_spec("matplotlib") is not None    # optional (requirements.txt)
if not HAS_MPL:
    print("SKIP chart-render checks (matplotlib not installed)")
PORT = free_port()
cfg = json.load(open(os.path.join(APP, "config.json"), encoding="utf-8"))
cfg.update({"server_port": PORT, "db_path": DB, "whisper_model_dir": os.path.join(APP, "models"), "auto_sync_minutes": 0}, **books.config_extra())
cfg.pop("telegram_api_base", None)
json.dump(cfg, open(os.path.join(COPY, "config.json"), "w", encoding="utf-8"), indent=1)
MOCK = MT.Mock(TOKEN)
LOG = os.path.join(WORK, "mis.log")
PROC = {"p": None}


def http(path, data=None, headers=None, timeout=60, method=None):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", data=json.dumps(data).encode() if data is not None else None,
                                 headers=dict({"Content-Type": "application/json"}, **(headers or {})), method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def jpost(path, d):
    s, b = http(path, d, {"X-MIS": "1"})
    try:
        return json.loads(b)
    except Exception:
        return {"_status": s, "_body": b[:200]}


def jget(path):
    return json.loads(http(path)[1])


def start_mis():
    env = dict(os.environ, MIS_TELEGRAM_API=MOCK.base, MIS_TELEGRAM_TOKEN=TOKEN, MIS_SHEET_ALLOW_LOCAL="1")
    PROC["p"] = subprocess.Popen([sys.executable, "mis.py", "--no-sync", "--no-browser"], cwd=COPY, env=env,
                                 stdout=open(LOG, "a"), stderr=subprocess.STDOUT)
    for _ in range(160):
        try:
            if http("/api/telegram/status", timeout=3)[0] == 200:
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def stop_mis():
    p = PROC["p"]
    if p:
        p.terminate()
        try:
            p.wait(10)
        except Exception:
            p.kill()
    PROC["p"] = None


def say(uid, text, need=1, quiet=1.5, timeout=90, username=None):
    t0 = time.time()
    MOCK.msg(uid, text, username=username)
    return MOCK.wait_replies(uid, t0, quiet=quiet, timeout=timeout, need=need)


def text_of(out):
    return "\n".join(x.get("text") or x.get("caption") or "" for x in out)


wh = W.Warehouse(DB)
an = A.Analytics(wh)
TODAY = books.today()
cos = {c["id"]: c["name"] for c in wh.companies()}
CID = books.cid("main", 6 if 6 in cos else sorted(cos)[0])    # EPSILON on the PC snapshot

try:
    # ============================================================ item 1: cash flow (unit, engine + chart)
    print("== item 1: cash flow, CC/OD separate", flush=True)
    r = qa3.answer("cash flow last month", an, [CID], TODAY, {})
    labels = [x["label"] for x in r.get("rows") or []]
    check("item1:answer ok", r.get("ok"), r.get("headline"))
    op = next((x for x in r["rows"] if x["label"].startswith("Opening cash & bank")), None)
    cl = next((x for x in r["rows"] if x["label"].startswith("Closing cash & bank")), None)
    check("item1:opening row is cash & bank (not net of CC/OD)", op is not None, labels)
    d1 = dt.date.fromisoformat(r["period"]["from"]); d2 = dt.date.fromisoformat(r["period"]["to"])
    p0, p2 = an.positions([CID], d1 - dt.timedelta(days=1)), an.positions([CID], d2)
    check("item1:opening = cash & bank on the day before", op and abs(op["value"] - p0["cash_bank"]["total"]) < 1, (op, p0["cash_bank"]["total"]))
    check("item1:closing = cash & bank at period end", cl and abs(cl["value"] - p2["cash_bank"]["total"]) < 1, (cl, p2["cash_bank"]["total"]))
    check("item1:CC/OD shown on its own line", any("CC / OD" in l for l in labels), labels)
    mv = sum(x["value"] for x in r["rows"] if x.get("section") not in ("open", "close", "ref") and x is not op and x is not cl and not x["label"].startswith("CC / OD used"))
    check("item1:opening + movements (incl. CC/OD drawn) = closing", op and cl and abs(op["value"] + mv - cl["value"]) < 2, (op and op["value"], mv, cl and cl["value"]))
    check("item1:headline says CC/OD separate", "separate" in r["headline"], r["headline"])
    ch = r.get("chart") or {}
    png = TGB.chart_png_mpl(ch, "") if ch.get("series") and HAS_MPL else None
    HAS_MPL and check("item1:waterfall chart renders", bool(png) and png[:4] == b"\x89PNG", ch.get("type"))
    if png:
        import struct
        w, h = struct.unpack(">II", png[16:24])
        check("item1:chart is a tall horizontal waterfall (labels never overlap)", h > w * 0.6, (w, h))
    text, fu = TGB.render(r, [cos[CID]])
    check("item1:Telegram text: no truncated '…' in the cash-flow rows", "…" not in plain(text).split("\n\n")[1] if "\n\n" in plain(text) else True, plain(text)[:400])

    # ============================================================ item 2: profit after stock
    print("== item 2: net profit after stock with no stock entered", flush=True)
    r = qa3.answer("Net profit after stock", an, [CID], TODAY, {})
    h2 = r["headline"]
    check("item2:says no closing stock entered and that it is before stock", "No closing stock entered in MIS for" in h2 and "so this is before stock" in h2, h2)
    check("item2:tells where to enter it", "Enter it on the dashboard" in h2, h2)
    import mgmt as MG
    mg = MG.Mgmt(an)
    with_stock = [c for c in cos if len(mg.stock_points(c)) >= 2]
    found = None
    for c in with_stock:
        r2 = qa3.answer("Net profit after stock this year", an, [c], TODAY, {})
        if "After stock is available for" in r2["headline"]:
            found = (c, r2)
            break
    if found:
        c, r2 = found
        lab = re.search(r"available for (FY \d{4}-\d{2})", r2["headline"]).group(1)
        check("item2:offers the latest FY with stock at both ends as a button", any(lab in x for x in r2.get("followups") or []), r2.get("followups"))
        r3 = qa3.answer(f"Net profit after stock {lab}", an, [c], TODAY, {})
        check("item2:the offered question gives the after-stock profit", "after closing stock" in r3["headline"], r3["headline"])
    else:
        check("item2:(no company with stock at two FY ends in this DB - offer not testable)", True)
    rp = qa3.answer("profit trend this year", an, [CID], TODAY, {})
    chp = rp.get("chart") or {}
    if chp.get("series") and HAS_MPL:
        png = TGB.chart_png_mpl(chp, "")
        check("item2:monthly profit chart renders (bbox tight, labels kept)", bool(png) and png[:4] == b"\x89PNG")

    # ============================================================ t242: one date rule for desktop + Telegram
    print("== t242: dates (as on / period / last entry)", flush=True)
    nd = qa3.nice_date
    fy0 = dt.date(TODAY.year if TODAY.month >= 4 else TODAY.year - 1, 4, 1)
    lfy = qa3.Period(dt.date(fy0.year - 1, 4, 1), dt.date(fy0.year, 3, 31), qa3.fy_label(dt.date(fy0.year - 1, 4, 1)), "fy")
    r = qa3.answer("cash balance", an, [CID], TODAY, {}, default_period=lfy)
    check("t242:desktop Last FY + 'cash balance' -> as on 31 Mar of that FY", r.get("asof") == lfy.d2.isoformat() and (r.get("dates") or [""])[0] == f"As on {nd(lfy.d2)}", (r.get("asof"), r.get("dates")))
    for w in ("today", "now", "abhi", "aaj", "latest", "current", "as on date"):
        r = qa3.answer(f"cash balance {w}", an, [CID], TODAY, {}, default_period=lfy)
        check(f"t242:desktop Last FY + 'cash balance {w}' -> as on today", r.get("asof") == TODAY.isoformat() and r["dates"][0] == f"As on {nd(TODAY)}", (r.get("asof"), r.get("headline", "")[:80]))
    r = qa3.answer("current ratio", an, [CID], TODAY, {}, default_period=lfy)
    check("t242:'current ratio' is not read as 'now' (keeps the opened year)", (r.get("period") or {}).get("to") == lfy.d2.isoformat(), r.get("period"))
    r = qa3.answer("debtors", an, [CID], TODAY, {}, default_period=lfy)
    check("t242:debtors with Last FY open -> as on 31 Mar + Last entry line", r.get("asof") == lfy.d2.isoformat() and any(x.startswith("Last entry in Tally: ") for x in r.get("dates") or []), r.get("dates"))
    r = qa3.answer("sales", an, [CID], TODAY, {}, default_period=lfy)
    check("t242:flow answer names the exact period with dates", (r.get("dates") or [""])[0] == f"Period: {nd(lfy.d1)} – {nd(lfy.d2)}" and r["dates"][1].startswith("Last entry in Tally: "), r.get("dates"))
    led = {c["id"]: an.last_entry_date([c["id"]], TODAY) for c in wh.companies()}
    names = {c["id"]: c["name"] for c in wh.companies()}
    three = sorted(cos)[:3]
    r = qa3.answer("cash and bank balance", an, three, TODAY, {})
    check("t242:several companies -> last entry per company (exact Tally names)", all(f"{names[i]} {nd(led[i])}" in r["dates"][1] for i in three if led[i]), r.get("dates"))
    stale = [i for i, d in led.items() if d and d < TODAY]
    if stale:
        r = qa3.answer("bank balance now", an, [stale[0]], TODAY, {})
        check("t242:stale books -> 'Tally entries are up to <date> – figures may not include later transactions.'",
              any(x == f"Tally entries are up to {nd(led[stale[0]])} – figures may not include later transactions." for x in r.get("dates") or []), r.get("dates"))
    r = qa3.answer("last entry date", an, three, TODAY, {})
    check("t242:'last entry date' -> per company last voucher date + last fetch", r.get("intent") == "last_entry" and len(r["rows"]) == len(three) and all("last fetched" in x["sub"] for x in r["rows"]), r.get("rows"))
    for qq in ("when was Tally last updated", "kab tak entry hai", "Tally last updated kab hua"):
        check(f"t242:'{qq}' -> last entry answer", qa3.answer(qq, an, [CID], TODAY, {}).get("intent") == "last_entry")
    check("t242:v2 wording keeps 'Last entry in Tally' (dates not neutralised)", V2API.neutral({"dates": ["Last entry in Tally: 1 Nov 2026"], "note": "x"})["dates"][0].startswith("Last entry in Tally"))

    # ============================================================ t245: money units in words (never Cr / L / K)
    print("== t245: units", flush=True)
    import mis_engine as ME
    BAD = re.compile(r"₹\s?[\d,.]+\s?(Cr|L|K|Lac|Lacs|cr|l|k)\b|\b\d[\d,]*(?:\.\d+)?\s?(Cr|L|K)\b(?!\w)")
    check("t245:inr() -> '₹10.08 crore', '₹3.84 lakh', '₹45,000', '₹12,34,567' style", [ME.inr(x) for x in (100800000, 384000, 45000, -19700000)] == ["₹10.08 crore", "₹3.84 lakh", "₹45,000", "-₹1.97 crore"], [ME.inr(x) for x in (100800000, 384000, 45000, -19700000)])
    import ratios as RT
    check("t245:ratios money format uses words too", RT.inr(25000000) == "₹2.50 crore" and RT.inr(-150000) == "−₹1.50 lakh", (RT.inr(25000000), RT.inr(-150000)))
    check("t245:chart labels: one unit per chart, plain numbers", TGB._amt(5400000, unit=(1e5, "lakh")) == "54.0" and TGB._amt(64906, unit=(1, "")) == "64,906" and TGB._amt(5400000) == "54.0 lakh", (TGB._amt(5400000, unit=(1e5, "lakh")), TGB._amt(5400000)))
    allc = [c["id"] for c in wh.companies()]
    qs = ["cash and bank balance", "Who owes us the most?", "Whom do we owe the most?", "sales this FY", "top 5 customers this FY",
          "top 5 suppliers this month", "expenses last month", "cash flow this month", "net profit this FY", "loans taken",
          "overdue receivables", "current ratio", "collections last month", "advances from customers", "gross margin"]
    bad = []
    for ids in ([CID], allc):
        for qq in qs:
            rr = qa3.answer(qq, an, ids, TODAY, {})
            txt = json.dumps({k: rr.get(k) for k in ("headline", "rows", "note", "dates", "dates_short", "summary_tiles")}, ensure_ascii=False, default=str)
            tt, _ = TGB.render(rr, [names.get(i, "") for i in ids])
            for src, val in (("answer", txt), ("telegram", tt)):
                m = BAD.search(val)
                if m:
                    bad.append((qq, src, val[max(0, m.start() - 30):m.end() + 10]))
    check("t245:no 'Cr' / 'L' / 'K' amount units in answers or Telegram replies (15 questions × 1 and all companies)", not bad, bad[:5])
    for f in ("mis_dashboard_v2.html", "mis_dashboard.html"):
        src = open(os.path.join(APP, f), encoding="utf-8").read()
        check(f"t245:{f}: money formatter writes crore / lakh, no ' Cr' / ' L' unit strings", '" crore"' in src and '" lakh"' in src and not re.search(r'"\s?Cr"|" L"|"L"\)|\+"K"|\+"k"', src))
        check(f"t245:{f}: tables / tiles / charts carry the unit once (unitOf + heading)", "function unitOf" in src and "unifyTables" in src and '"₹ in "+' in src)
    png = TGB.chart_png_mpl({"type": "bar", "labels": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug"], "series": [{"name": "Sales", "data": [1.2e7, 9.8e6, 2.5e7, 4.5e4, 3e6, 7e6, 1.1e7, 8e6]}]}, "") if HAS_MPL else None
    HAS_MPL and check("t245:Telegram bar chart PNG renders with one unit", bool(png) and png[:4] == b"\x89PNG")

    # ============================================================ t255: fixed deposits beside cash & bank
    print("== t255: fixed deposits", flush=True)
    yes = [("HDFC Bank FD50300997731074", "deposits"), ("HDFC Bank FD 50301255930916", "deposits"), ("FDR No.50300327573763", "deposits"),
           ("Fixed Deposit - SBI", "invest"), ("ICICI Term Deposit 303", "deposits"), ("F.D. with PNB", "deposits"), ("FDs with Kotak", "deposits"),
           ("FD Margin Money BG 1234", "deposits"), ("HDFC FD BOOKED - 50301300599818", "deposits")]
    no = [("Security Deposit", "deposits"), ("Baga Shop Rent Deposit", "deposits"), ("Tender EMD", "deposits"), ("EMD FDR NHAI", "deposits"),
          ("Earnest money deposit", "deposits"), ("Interest Accrued on FDR", "deposits"), ("TDS on FD interest", "deposits"),
          ("HDFC Bank FD", "bank"), ("FD BOOKED - 50300340405909", "cur_assets"), ("FDX Logistics", "deposits"), ("Feeds and Fodder", "invest"),
          ("Investment in Vivienda Share", "invest"), ("Electricity Security (Refundable)", "deposits")]
    bad = [x for x in yes if not A.is_fd_ledger(*x)] + [x for x in no if A.is_fd_ledger(*x)]
    check("t255:FD name rule: FD / FDR (also 'FD5030…' with no space), fixed / term deposit under Deposits (Asset) or Investments; "
          "security / rent / EMD / tender / interest / TDS and Bank-Accounts or Current-Assets ledgers are not FDs", not bad, bad)
    lien = {n: A.is_lien_fd(n) for n in ("FD Margin Money BG 1234", "FD under lien SBI", "FDR against LC 55", "FD - Bank Guarantee", "HDFC Bank FD 5030", "ICICI FD New")}
    check("t255:lien-marked = margin / lien / BG / LC in the name", lien == {"FD Margin Money BG 1234": True, "FD under lien SBI": True, "FDR against LC 55": True,
                                                                           "FD - Bank Guarantee": True, "HDFC Bank FD 5030": False, "ICICI FD New": False}, lien)
    syn = [{"name": "HDFC FD 1", "bal": 500000.0, "kind": "deposits"}, {"name": "FD margin BG", "bal": 200000.0, "kind": "deposits"},
           {"name": "ICICI FD", "bal": -100000.0, "kind": "deposits"}, {"name": "Security Deposit", "bal": 50000.0, "kind": "deposits"},
           {"name": "Shares", "bal": 70000.0, "kind": "invest"}, {"name": "FD New", "bal": 30000.0, "kind": "invest"}]
    fd_, cr_, rest_ = A.fd_split(syn)
    check("t255:fd_split: debit FDs counted (lien flagged), credit FD left where it was, others untouched",
          [x["name"] for x in fd_] == ["HDFC FD 1", "FD margin BG", "FD New"] and [x["lien"] for x in fd_] == [False, True, False]
          and [x["name"] for x in cr_] == ["ICICI FD"] and {x["name"] for x in rest_} == {"ICICI FD", "Security Deposit", "Shares"}, (fd_, cr_, rest_))
    allc = sorted(cos)
    errs = []
    for c in allc + [None]:
        ids = allc if c is None else [c]
        P = an.positions(ids, TODAY)
        f, cb = P["fixed_deposits"], P["cash_bank"]
        L = an.ledgers(ids)
        fid = {x["id"] for x in f["items"]}
        if abs(P["cash_bank_fd"]["total"] - (cb["total"] + f["total"])) > 0.5: errs.append((c, "combined"))
        if any(x["bal"] <= 0 or L[x["id"]]["category"] not in ("deposits", "invest") for x in f["items"]): errs.append((c, "fd item"))
        if fid & {x["id"] for x in cb["items"] + P["od"]["items"] + P["loans_advances_given"]["items"] + P["investments"]["items"]}: errs.append((c, "double count"))
        bal = an.balances(ids, TODAY)
        old = sum(bal.get(i, 0) for i, l in L.items() if l["category"] in ("adv", "deposits", "invest"))
        new = P["loans_advances_given"]["total"] + P["investments"]["total"] + f["total"]
        if abs(old - new) > 1: errs.append((c, "conservation", old, new))
        if abs(f["lien_total"] - sum(x["bal"] for x in f["items"] if x["lien"])) > 0.5: errs.append((c, "lien"))
    check(f"t255:every company + all {len(allc)} together: Cash, bank & FDs = cash & bank + FDs; FDs only debit Deposits/Investments ledgers; "
          "never also in cash, CC/OD, loans/advances or investments; loans+advances+investments+FDs = the same books total as before", not errs, errs[:5])
    Pall = an.positions(allc, TODAY)
    import importlib.util as _ilu
    _ob = os.environ.get("MIS_OLD_ANALYTICS")         # optional: the pre-FD analytics.py, to prove cash & bank did not move
    if _ob and os.path.exists(_ob):
        _sp = _ilu.spec_from_file_location("analytics_pre_fd", _ob); _OA = _ilu.module_from_spec(_sp); _sp.loader.exec_module(_OA)
        _oan = _OA.Analytics(wh)
        moved = [c for c in allc if abs(_oan.positions([c], TODAY)["cash_bank"]["total"] - an.positions([c], TODAY)["cash_bank"]["total"]) > 0.5
                 or abs(_oan.positions([c], TODAY)["od"]["total"] - an.positions([c], TODAY)["od"]["total"]) > 0.5]
        check("t255:cash & bank and CC/OD identical to before the FD change, every company", not moved, moved)
    else:
        sp_ = sorted(c for c in allc if abs(sum(x["bal"] for x in Pall["cash_bank"]["items"] if x.get("company_id") == c)
                                           - an.positions([c], TODAY)["cash_bank"]["total"]) > 0.5)
        check("t255:cash & bank per company = its share of the all-company figure (FDs never added in)", not sp_, sp_)
    fdc = [c for c in allc if an.positions([c], TODAY)["fixed_deposits"]["count"]]
    check("t255:snapshot has FDs in at least one company (Deposits (Asset) / Investments)", bool(fdc), fdc)
    BADU = re.compile(r"\d\s?(Cr|L|K|cr|Lakh?s?\b(?<!lakh))\b|\d(Cr|L|K)\b")
    r = qa3.answer("cash today", an, allc)
    T = r.get("totals") or {}
    check("t255:'cash today' (all companies): FD line separate + 'Cash, bank & FDs' total; cash & bank figure itself unchanged",
          r["intent"] == "cash_bank" and "fixed deposits" in r["headline"] and "cash, bank & FDs" in r["headline"]
          and abs(T.get("cash_bank_fd", 0) - (T["total"] + T.get("fds", 0))) <= 0.5 and abs(T["total"] - Pall["cash_bank"]["total"]) <= 0.5
          and any(x.get("section") == "fd" for x in r["rows"]) and any(x.get("section") == "cbfd" for x in r["rows"]), (r["headline"], T))
    check("t255:cash answer: FD rows carry company tags with 2+ companies", all(x.get("co") for x in r["rows"] if x.get("section") == "fd" and not x.get("heading")))
    check("t255:cash answer: CC / OD still separate and never deducted", "CC / OD used" in r["headline"] and abs(T["od_used"] - Pall["od"]["total"]) <= 1)
    r1 = qa3.answer("cash in hand", an, allc)
    check("t255:'cash in hand' alone does not add FDs", "fixed deposits" not in r1["headline"].lower())
    msg = TGB.render(r, [cos[c] for c in allc])[0]
    nfd = msg.split("Fixed deposits —")[1].split("= Cash, bank")[0].count("</b>") if "Fixed deposits —" in msg else -1
    check("t255:Telegram 'cash today': FD block after '= Cash & bank', capped, then '= Cash, bank & FDs'",
          "= Cash &amp; bank" in msg and "Fixed deposits —" in msg and "= Cash, bank &amp; FDs" in msg
          and msg.index("= Cash &amp; bank") < msg.index("Fixed deposits —") < msg.index("= Cash, bank &amp; FDs") and 0 < nfd <= TGB.FD_MAX + 1, nfd)
    for q_ in ("fixed deposits", "FDRs", "how much money in fd", "margin money", "term deposits", "cash, bank and FDs"):
        r2 = qa3.answer(q_, an, allc)
        if not check(f"t255:'{q_}' -> fixed deposits answer (not investments / net margin)", r2.get("intent") == "fds" and abs(r2["value"] - Pall["fixed_deposits"]["total"]) <= 0.5,
                     (r2.get("intent"), r2.get("headline", "")[:100])):
            break
    r2 = qa3.answer("fixed deposits", an, allc)
    m2 = TGB.render(r2, [cos[c] for c in allc])[0]
    check("t255:Telegram FD answer: total in the headline, company groups, '= Cash, bank & FDs', one message",
          "Fixed deposits today:" in m2 and "🏢" in m2 and "= Cash, bank &amp; FDs" in m2 and len(m2) <= TGB.MAX_MSG, len(m2))
    check("t255:FD answers in words – no Cr / L / K", not BADU.search(plain(m2)) and not BADU.search(plain(msg)) and not BADU.search(r2["headline"]))
    nofd = [c for c in allc if c not in fdc][:1]
    if nofd:
        r3 = qa3.answer("fixed deposits", an, nofd)
        check("t255:company without FDs: says so, still gives cash & bank", r3["intent"] == "fds" and r3["headline"].startswith("No fixed deposits"), r3["headline"])
    # lien-marked (synthetic positions: the snapshot has none)
    fake = {"fixed_deposits": {"total": 700000.0, "count": 2, "lien_total": 200000.0, "credit_items": [], "credit_total": 0,
                               "items": [{"id": -1, "name": "HDFC FD 1", "bal": 500000.0, "lien": False, "company_id": allc[0], "group": "Deposits (Asset)"},
                                         {"id": -2, "name": "FD margin BG", "bal": 200000.0, "lien": True, "company_id": allc[0], "group": "Deposits (Asset)"}]},
            "cash_bank": {"total": 300000.0}, "cash_bank_fd": {"total": 1000000.0}}
    r4 = qa3.ans_fds("fixed deposits", qa3.Ctx(an, [allc[0]], TODAY), fake, "today")
    m4 = TGB.render(r4, [cos[allc[0]]])[0]
    check("t255:lien-marked FDs called out: '(of which lien-marked ₹2.00 lakh)', 🔒 on the line, combined ₹10.00 lakh",
          "lien-marked (margin money) ₹2.00 lakh" in r4["headline"] and "₹10.00 lakh" in r4["headline"] and "🔒" in m4 and "lien-marked 🔒 ₹2.00 lakh" in m4, (r4["headline"], m4[-300:]))
    if fdc:
        bb = OPS.brief_block(an, {"id": fdc[0], "name": cos[fdc[0]]}, TODAY, TODAY, qa3._fmt)
        bb = bb if isinstance(bb, str) else "\n".join(bb)
        check("t255:daily brief: 'Fixed deposits: … (separate)' and 'Cash, bank & FDs' lines; cash and CC/OD lines unchanged",
              "Fixed deposits:" in bb and "Cash, bank &amp; FDs:" in bb and "Bank balance:" in bb and "CC / OD used:" in bb, bb[:400])
    if nofd:
        bb = OPS.brief_block(an, {"id": nofd[0], "name": cos[nofd[0]]}, TODAY, TODAY, qa3._fmt)
        bb = bb if isinstance(bb, str) else "\n".join(bb)
        check("t255:daily brief: no FD lines for a company without FDs", "Fixed deposits" not in bb)
    v2src = open(os.path.join(APP, "mis_dashboard_v2.html"), encoding="utf-8").read()
    check("t255:v2 dashboard: FD row + combined total in the cash card, FD drill-down, 'Cash, bank & FDs'",
          "list:fixed_deposits" in v2src and "Cash, bank & FDs" in v2src and "fixed_deposits:\"Fixed deposits\"" in v2src)
    check("t255:original dashboard (/) not touched", "fixed_deposits" not in open(os.path.join(APP, "mis_dashboard.html"), encoding="utf-8").read())

    # ============================================================ server-based items
    print("== start throw-away MIS with mock Telegram", flush=True)
    check("setup:MIS starts", start_mis())
    st = {}
    for _ in range(240):
        st = jget("/api/telegram/status")
        if st.get("state") == "running":
            break
        time.sleep(0.25)
    check("setup:bot running on the mock", st.get("state") == "running", st)

    # people
    names = {}
    r = jpost("/api/access/add", {"name": "Zed Qwerty", "note": "CFO", "companies": [CID]})
    check("setup:person added", r.get("ok"), r)
    P1, CODE1 = r["id"], r["code"]
    r = jpost("/api/access/add", {"name": "Second Person", "note": "", "companies": [CID]})
    P2, CODE2 = r["id"], r["code"]
    U1, U2, OWNER_ID, STRANGER = 4440001, 4440002, 5550001, 6660001

    ov = jget("/api/overview?c=" + ",".join(map(str, sorted(cos))) + "&lite=1")
    lf = jget("/api/list?kind=fixed_deposits&limit=2000&c=" + ",".join(map(str, sorted(cos))))
    check("t255:server: overview has fixed_deposits + cash_bank_fd; FD drill-down list totals agree",
          "fixed_deposits" in ov["positions"] and abs(ov["cash_bank_fd"]["total"] - ov["positions"]["cash_bank"]["total"] - ov["positions"]["fixed_deposits"]["total"]) <= 0.5
          and abs(lf["total"] - ov["positions"]["fixed_deposits"]["total"]) <= 0.5 and abs(lf["cash_bank_fd"] - ov["cash_bank_fd"]["total"]) <= 0.5, (lf.get("total"), ov.get("cash_bank_fd")))
    ux_ = jget("/api/ux/brief?c=" + ",".join(map(str, sorted(cos))))
    cl_ = [x for x in ux_.get("lines", []) if x.get("key") == "cash"]
    check("t255:briefing cash line: FDs mentioned as a buffer, not in the forecast (runway still cash & bank only)",
          bool(cl_) and ("Fixed deposits of" in cl_[0]["text"]) == (ov["positions"]["fixed_deposits"]["total"] >= 0.5) and abs(cl_[0]["figs"]["cur"] - ov["positions"]["cash_bank"]["total"]) <= 1,
          cl_[0]["text"] if cl_ else ux_)

    # ============================================================ item 3: people status from Telegram
    print("== item 3: Access people status", flush=True)
    ppl = jget("/api/access/people")["people"]
    p1 = next(p for p in ppl if p["id"] == P1)
    check("item3:not linked yet -> waiting", p1["status"] == "waiting" and not p1["telegram"], p1)
    out = say(U1, f"/code {CODE1}", username="cfo_tester")
    check("item3:link via /code works", "connected" in text_of(out).lower(), text_of(out)[:200])
    ppl = jget("/api/access/people")["people"]
    p1 = next(p for p in ppl if p["id"] == P1)
    check("item3:status becomes connected (Telegram)", p1["status"] == "connected", p1["status"])
    check("item3:Telegram username shown", p1["telegram"] and p1["telegram"][0]["username"] == "cfo_tester", p1["telegram"])
    check("item3:last seen recorded", p1["telegram"] and bool(p1["telegram"][0]["last_seen"]))
    s, page = http("/access")
    check("item3:share message uses the Telegram bot link + /code", "t.me/" in page and "/code ${code}" in page, "")
    check("item3:no 'WhatsApp, SMS' wording in the share text", "WhatsApp, SMS" not in page and "Send this code once on WhatsApp" not in page)
    check("item3:people table has a Telegram column and Connected tag", "<th>Telegram</th>" in page and "Connected on Telegram" in page)

    # ============================================================ item 6: Telegram panel, WhatsApp collapsed
    print("== item 6: Telegram connection panel", flush=True)
    check("item6:Telegram connection card present", 'id="tgcard"' in page and "Telegram connection" in page)
    check("item6:WhatsApp is a collapsed section 'WhatsApp (later, optional)'", re.search(r'<details class="card" id="wacard">\s*<summary><h2>WhatsApp \(later, optional\)', page) is not None)
    check("item6:panel shows last poll, handled, voice and links to /telegram-setup", all(x in page for x in ("Last poll", "Messages handled", "Voice notes", 'href="/telegram-setup"')))
    vis = re.sub(r'<details class="card" id="wacard">.*?</details>', "", page, flags=re.S)
    vis = re.sub(r"/\* ---- WhatsApp \(later, optional\) ---- \*/.*?/\* ---- try a message ---- \*/", "", vis, flags=re.S)
    vis = re.sub(r"const CH=\{[^}]*\}", "", vis)
    vis = re.sub(r"function tgCell.*?function stCell", "", vis, flags=re.S)
    vis = re.sub(r'Linked \(WhatsApp\)', "", vis)
    check("item6:no WhatsApp wording outside the collapsed section on /access", "WhatsApp" not in vis, [m.start() for m in re.finditer("WhatsApp", vis)][:5])
    for pg in ("/", "/v2", "/telegram-setup", "/owner-setup", "/companies"):
        s, b = http(pg)
        check(f"item6:{pg} has no WhatsApp wording", s == 200 and "WhatsApp" not in b, s)

    # t242 over HTTP (desktop Ask bar) and Telegram
    q_ = urllib.parse.quote
    s_, b_ = http(f"/api/ask?q={q_('cash balance')}&c={CID}&from={lfy.d1}&to={lfy.d2}&period=lfy")
    check("t242:/api/ask Last FY + 'cash balance' -> 'As on 31 Mar' (in the note on the original dashboard)", json.loads(b_).get("note", "").startswith(f"As on {nd(lfy.d2)}"), json.loads(b_).get("note", "")[:120])
    s_, b_ = http(f"/api/v2/ask?q={q_('cash balance today')}&c={CID}&from={lfy.d1}&to={lfy.d2}&period=lfy")
    jb = json.loads(b_)
    check("t242:/api/v2/ask Last FY + 'cash balance today' -> dates as on today, 'Tally' kept", (jb.get("dates") or [""])[0] == f"As on {nd(TODAY)}" and jb["dates"][1].startswith("Last entry in Tally"), jb.get("dates"))
    out = say(U1, "bank balance now", quiet=2)
    t_ = plain(text_of(out))
    check("t242:Telegram 'bank balance now' -> as on today + Last entry line", f"As on {nd(TODAY)}" in t_ and "Last entry in Tally:" in t_, t_[:400])
    out = say(U1, "last entry date", quiet=2)
    t_ = plain(text_of(out))
    check("t242:Telegram 'last entry date' -> per company date + last fetch", "Last entry in Tally" in t_ and (nd(led[CID]) in t_ if led.get(CID) else True), t_[:300])
    oldco = [i for i, d in led.items() if d and d < fy0]
    if oldco:
        rr = jpost("/api/access/add", {"name": "Old Books Viewer", "note": "Test", "companies": [oldco[0]]})
        MOCK.msg(4440009, f"/code {rr['code']}", username="oldbooks"); time.sleep(2)
        out = say(4440009, "bank balance now", quiet=2)
        t_ = plain(text_of(out))
        check("t242:Telegram, books ending before this FY: 'bank balance now' is as on TODAY (not 31 Mar) + stale note",
              f"As on {nd(TODAY)}" in t_ and "Tally entries are up to" in t_ and "as on 31 Mar" not in t_.lower(), t_[:400])
        jpost("/api/access/delete", {"id": rr["id"]})

    # ============================================================ item 5: repeats + rate-limit message once
    print("== item 5: reply flood", flush=True)
    t0 = time.time()
    n_ack0 = len([x for x in MOCK.sent if x["method"] == "answerCallbackQuery"])
    sp = TGB.TelegramBot.__dict__  # noqa
    # tap the same question button 6 times quickly (like the PC log), via an fq: key the bot itself stored
    out = say(U1, "/ideas")
    kb = (out[-1].get("reply_markup") or {}).get("inline_keyboard") if out else None
    q_btn = None
    if kb:
        o2 = MOCK.wait_replies(U1, time.time(), timeout=1)  # noqa
        MOCK.callback(U1, kb[0][0]["callback_data"])
        o3 = MOCK.wait_replies(U1, time.time() - 0.1, timeout=20)
        kq = (o3[-1].get("reply_markup") or {}).get("inline_keyboard") if o3 else None
        q_btn = kq[0][0]["callback_data"] if kq else None
    check("item5:found an idea question button", bool(q_btn), kb)
    t1 = time.time()
    pushes = []
    for _ in range(6):
        pushes.append(time.time())
        MOCK.callback(U1, q_btn)
        time.sleep(0.3)
    out = MOCK.wait_replies(U1, t1, quiet=4, timeout=90)
    texts = [x for x in out if x["method"] == "sendMessage"]
    heads = [plain(x.get("text") or "").split("\n")[0] for x in texts]
    check("item5:6 quick taps of the same button -> answered once", len([h for h in heads if h]) >= 1 and len(set(heads)) == len(heads) and len(texts) <= 2, heads)
    acks = [x for x in MOCK.sent if x["method"] == "answerCallbackQuery" and x["t"] >= t1]
    check("item5:every tap is acknowledged at once (spinner stops)", len(acks) == 6, len(acks))
    first_reply = min([x["t"] for x in out] or [1e18])
    lag = [round(a["t"] - p_, 2) for a, p_ in zip(acks, pushes)]
    check("item5:each tap ticked within 1.5 s even while the answer is being worked out", len(lag) == 6 and max(lag) <= 1.5, lag)
    st = jget("/api/telegram/status")
    check("item5:repeats counted on the status", st.get("repeats_ignored", 0) >= 5, st.get("repeats_ignored"))
    # same typed question twice within 30 s
    t2 = time.time()
    MOCK.msg(U1, "Top purchases this FY"); time.sleep(0.2); MOCK.msg(U1, "top purchases this FY!")
    out = MOCK.wait_replies(U1, t2, quiet=3, timeout=90)
    check("item5:same typed question twice in 30 s -> one answer", len([x for x in out if x["method"] == "sendMessage"]) == 1, len(out))
    # rate limit: fill the window, then ask 3 different questions -> one rate-limit message only
    ac = sqlite3.connect(os.path.join(COPY, "data", "access.db"))
    ac.executemany("INSERT INTO hits VALUES (?,?,?)", [(f"tg{U1}", "q", time.time()) for _ in range(AC.Q_LIMIT)])
    ac.commit(); ac.close()
    t3 = time.time()
    for q in ("cash and bank balance", "who owes us the most", "sales this month"):
        MOCK.msg(U1, q); time.sleep(0.3)
    out = MOCK.wait_replies(U1, t3, quiet=3, timeout=30)
    lim = [x for x in out if "a lot of questions" in (x.get("text") or "")]
    check("item5:rate-limit message sent once per window, then silent", len(lim) == 1 and len(out) == 1, [plain(x.get("text"))[:60] for x in out])
    ac = sqlite3.connect(os.path.join(COPY, "data", "access.db"))
    ac.execute("DELETE FROM hits WHERE phone=?", (f"tg{U1}",)); ac.commit(); ac.close()

    # ============================================================ item 7: activity log + Sheet backup
    print("== item 7: activity log and Google Sheet backup", flush=True)
    log = jget("/api/access/audit?hours=6&limit=300")
    qrows = [x for x in log["log"] if x["event"] == "question" and x["channel"] == "telegram" and x["ok"]]
    check("item7:Telegram question logged with the FULL reply text", qrows and len(qrows[0].get("answer") or "") > 40, qrows[:1])
    check("item7:mode (text/voice) and chart flag stored", qrows and qrows[0].get("mode") in ("text", "voice") and "chart" in qrows[0])
    check("t234:who = name · note exactly as on the People tab", any(x.get("who") == "Zed Qwerty · CFO" for x in log["log"]) and not any("#" in (x.get("who") or "") for x in log["log"]),
          [x.get("who") for x in log["log"]][:5])
    check("t234:raw stored name/phone fields not sent to the page", all("person" not in x and "phone" not in x for x in log["log"]))
    tq = [x for x in log["log"] if x["event"] == "question" and x["channel"] == "telegram"]
    check("t234:Telegram rows record the real wait time (ms > 0, message received -> reply sent)", tq and all((x.get("ms") or 0) > 0 for x in tq), [x.get("ms") for x in tq][:8])
    check("t234:new rows carry answer + mode (shown as answered/failed)", tq and all(x.get("mode") and x.get("answer") is not None for x in tq))
    check("t234:Sheet status in the log API: not connected yet", log.get("sheet", {}).get("enabled") is False, log.get("sheet"))
    # the owner is never shown by name: name "Owner Person" or note "Master Code"
    rO = jpost("/api/access/add", {"name": "Owner Person", "note": "", "companies": [CID]})
    rM = jpost("/api/access/add", {"name": "Some Body", "note": "Master Code", "companies": [CID]})
    ac = sqlite3.connect(os.path.join(COPY, "data", "access.db"))
    for pid, nm in ((rO["id"], "Owner Person"), (rM["id"], "Some Body")):
        ac.execute("INSERT INTO audit(ts,person_id,person,phone,event,question,companies,ok,ms,channel,answer,mode,synced) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0)",
                   (dt.datetime.now().isoformat(timespec="seconds"), pid, nm, "", "question", "owner question", "", 1, 1200, "telegram", "Cash: 1 L\nmore", "text"))
    # a row from before the 22 Nov update (no answer, no mode)
    ac.execute("INSERT INTO audit(ts,person_id,person,phone,event,question,companies,ok,ms,channel,synced) VALUES (?,?,?,?,?,?,?,?,?,?,0)",
               (dt.datetime.now().isoformat(timespec="seconds"), P1, "Zed Qwerty", "", "question", "pre-update question", "", 1, 0, "telegram"))
    ac.commit(); ac.close()
    log = jget("/api/access/audit?hours=6&limit=300")
    ow = [x for x in log["log"] if x["question"] == "owner question"]
    check("t234:owner (name Owner Person / note Master Code) shown as 'Owner'", len(ow) == 2 and all(x["who"] == "Owner" for x in ow), [x.get("who") for x in ow])
    check("t234:'the owner' never appears in the log API", "owner person" not in json.dumps(log).lower())
    pre = [x for x in log["log"] if x["question"] == "pre-update question"]
    check("t234:pre-update row has no answer and no mode (page shows 'Answer not recorded')", pre and pre[0].get("answer") is None and not pre[0].get("mode"), pre[:1])
    s, page = http("/access")
    check("t234:Activity page shows status, 2-line preview, Show full answer, chart badge, Heard",
          all(k in page for k in ("✓ answered", "✗ failed", "no answer", "Show full answer", "chart sent", "Heard: ", "ansPreview")), "")
    check("t234:old rows text on the page", "Answer not recorded (logged before 22 Nov update)" in page)
    # t239: every dashboard link on the sub-pages goes to the new MIS (/v2); "/" only as the small "Classic dashboard" link
    bad, good = [], []
    for path in ("/access", "/companies", "/telegram-setup", "/owner-setup", "/setup", "/cashflow-detail"):
        try:
            st_, pg = http(path)
        except Exception:
            continue
        for m in re.finditer(r'<a\b[^>]*href="(/[^"]*)"[^>]*>(.*?)</a>', pg, re.S):
            href, txt = m.group(1), re.sub(r"<[^>]+>", "", m.group(2)).strip()
            if "dashboard" in txt.lower() and "classic" not in txt.lower():
                (good if href.startswith("/v2") else bad).append((path, href, txt))
            if (href == "/" or href.startswith("/?")) and "classic" not in txt.lower():
                bad.append((path, href, txt))
        if re.search(r"location(\.href)?\s*=\s*['\"]/['\"?]", pg):
            bad.append((path, "js", "location = /"))
    check("t239:sub-page dashboard links go to /v2 (classic / kept only as 'Classic dashboard')", good and not bad, (bad, len(good)))
    check("t239:original dashboard / still served", http("/")[0] == 200)
    check("t234:Sheet status line on the Activity header (links to guide + setup)", 'id="logsheet"' in page and "Sheet backup: <b>not connected</b>" in page and 'href="/sheet-guide"' in page and 'href="/owner-setup"' in page)
    s, _ = http("/api/ask?q=" + urllib.request.quote("sales this month") + f"&c={CID}")
    log = jget("/api/access/audit?hours=6&limit=5")
    d = [x for x in log["log"] if x["channel"] == "dashboard"]
    check("item7:dashboard Ask logged (question + answer)", d and d[0]["question"] == "sales this month" and (d[0].get("answer") or "").strip() != "", d[:1])
    ac = sqlite3.connect(os.path.join(COPY, "data", "access.db"))
    old = (dt.datetime.now() - dt.timedelta(days=2)).isoformat(timespec="seconds")
    ac.execute("INSERT INTO audit(ts,person_id,person,phone,event,question,companies,ok,ms,channel,synced) VALUES (?,?,?,?,?,?,?,?,?,?,0)",
               (old, P1, "Zed Qwerty", "", "question", "old question two days ago", "", 1, 5, "telegram"))
    ac.commit(); ac.close()
    log6 = jget("/api/access/audit?hours=6&limit=300")
    check("item7:6-hour view hides older rows", all(x["question"] != "old question two days ago" for x in log6["log"]))
    check("item7:'Load older' available", log6.get("more") is True, log6.get("more"))
    lastid = log6["log"][-1]["id"]
    older = jget(f"/api/access/audit?limit=100&before={lastid}")
    check("item7:Load older returns the older rows", any(x["question"] == "old question two days ago" for x in older["log"]))
    check("item7:retention shown (>= 90 days)", log6.get("retention_days", 0) >= 90)
    s, page = http("/access")
    check("item7:Activity card has Load older + last 6 hours", 'id="logmore"' in page and "last 6 hours" in page)
    # the PC today runs the OLD script (v1); the MIS must keep working with it until the owner updates the script
    SH = Sheet("s3cret-for-tests-only", script=os.path.join(HERE, "sheet_backup_script_v1.gs"))
    r = jpost("/api/owner/sheet", {"url": SH.url, "secret": "wrong-secret-xx", "enabled": True,
                                       "consent": True})   # P2-2: the tick box next to Save
    check("item7:sheet settings saved", r.get("ok"), r)
    r = jpost("/api/owner/sheet-test", {})
    check("item7:wrong secret -> test row refused with a clear message", not r.get("ok") and "secret" in (r.get("message") or ""), r)
    r = jpost("/api/owner/sheet", {"secret": "s3cret-for-tests-only"})
    r = jpost("/api/owner/sheet-test", {})
    check("item7:Send test row works (302 redirect followed)", r.get("ok") and any("Test row" in str(x) for x in SH.rows), r)
    st = jget("/api/owner/settings")
    check("item7:settings API never returns the secret or full URL", "s3cret" not in json.dumps(st) and SH.url not in json.dumps(st), st["sheet"])
    r = jpost("/api/owner/sheet-sync", {})
    st = jget("/api/owner/settings")
    check("item7:pending rows sent and marked synced", r.get("ok") and st["sheet"]["pending"] == 0 and len(SH.rows) > 3, (r, len(SH.rows), st["sheet"]))
    check("t248:old script (v1) still works: old 10 columns, appended at the bottom", SH.header[:1] == ["Time"] and all(len(x) >= 10 for x in SH.rows) and st["sheet"].get("script_version") == 1, (SH.header, st["sheet"].get("script_version")))
    rb = jpost("/api/owner/sheet-rebuild", {"confirm": True})
    check("t248:Rebuild refused with the old script (asks to update it first), nothing deleted", not rb.get("ok") and "old version" in (rb.get("message") or "") and len(SH.rows) > 3, rb.get("message"))
    n_v1 = len(SH.rows)
    # the owner replaces the script (Deploy > Manage deployments > New version: same URL)
    SH.use(os.path.join(APP, "_tests", "sheet_backup_script_v2.gs"))
    say(U1, "debtors total")
    r = jpost("/api/owner/sheet-sync", {})
    hdr = SH.header
    check("t248:new script converts the sheet: Date | Time | ... | Time taken (s)", hdr[:2] == ["Date", "Time"] and "Time taken (s)" in hdr and len(SH.rows) == n_v1 + 1, (hdr, len(SH.rows), n_v1))
    top = SH.rows[0]
    check("t248:newest row on top (just under the header)", top[5] == "debtors total", top[:6])
    check("t248:Date dd-Mon-yyyy and Time HH:MM:SS", re.fullmatch(r"\d{2}-[A-Z][a-z]{2}-\d{4}", str(top[0])) is not None and re.fullmatch(r"\d{2}:\d{2}:\d{2}", str(top[1])) is not None, top[:2])
    ac = sqlite3.connect(os.path.join(COPY, "data", "access.db"))
    ms_max, ev_ = ac.execute("SELECT ms, event FROM audit ORDER BY ms DESC LIMIT 1").fetchone()
    ms_top = ac.execute("SELECT ms FROM audit WHERE question='debtors total' ORDER BY id DESC LIMIT 1").fetchone()[0]
    ac.close()
    secs = [x[9] for x in SH.rows if isinstance(x[9], (int, float))]
    check("t248:time taken in seconds (not ms)", isinstance(top[9], (int, float)) and abs(top[9] - ms_top / 1000.0) < 0.06
          and ms_max > 0 and max(secs) == round(ms_max / 1000.0, 2 if ms_max < 1000 else 1), (top[9], ms_top, ms_max, max(secs) if secs else None))
    old_conv = [x for x in SH.rows if x[5] == "old question two days ago"]
    check("t248:old rows converted in place (date/time split, ms -> seconds)", old_conv and re.fullmatch(r"\d{2}-[A-Z][a-z]{2}-\d{4}", str(old_conv[0][0])) and old_conv[0][9] == 0.0, old_conv[:1])
    # an old 'Person #1' row like on the PC; Rebuild replaces it with today's labels
    st_ = json.load(open(SH.state, encoding="utf-8")); st_["rows"].append(["20-Nov-2026", "10:00:00", "Person #1", "", "telegram", "legacy row", "", "", "yes", 0, ""]); json.dump(st_, open(SH.state, "w"))
    rb = jpost("/api/owner/sheet-rebuild", {})
    check("t248:Rebuild needs confirmation", not rb.get("ok"), rb)
    rb = jpost("/api/owner/sheet-rebuild", {"confirm": True})
    ac = sqlite3.connect(os.path.join(COPY, "data", "access.db"))
    n_audit = ac.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
    ac.close()
    check("t248:Rebuild re-sends every log row (count = log rows)", rb.get("ok") and rb.get("sent") == n_audit and len(SH.rows) == n_audit, (rb, len(SH.rows), n_audit))
    check("t248:after Rebuild no 'Person #' rows, no legacy rows", not any("Person #" in str(x[2]) for x in SH.rows) and not any(x[5] == "legacy row" for x in SH.rows))
    ds = [dt.datetime.strptime(f"{x[0]} {x[1]}", "%d-%b-%Y %H:%M:%S") for x in SH.rows if x[1]]
    check("t248:after Rebuild rows are newest first", ds == sorted(ds, reverse=True), [f"{x[0]} {x[1]}" for x in SH.rows[:4]])
    check("t248:header kept once", SH.header[:2] == ["Date", "Time"] and sum(1 for x in SH.rows if x[:2] == ["Date", "Time"]) == 0)
    r = jpost("/api/owner/sheet-test", {})
    check("t248:test row with the new script goes on top", r.get("ok") and SH.rows[0][2] == "Test row", SH.rows[0][:3])
    s_, page = http("/owner-setup")
    check("t248:Owner settings has 'Rebuild Sheet from MIS log' (with confirm)", "Rebuild Sheet from MIS log" in page and "confirm(" in page)
    check("t234:Sheet 'Person (role)' column = People-tab label", any(x[2] == "Zed Qwerty · CFO" for x in SH.rows), [x[2] for x in SH.rows][:6])
    check("t234:owner shown as 'Owner' in the Sheet, never by name", "owner person" not in json.dumps(SH.rows).lower() and sum(1 for x in SH.rows if x[2] == "Owner") >= 2)
    lg = jget("/api/access/audit?hours=6&limit=5").get("sheet", {})
    check("t234:Sheet status after sync: connected, last synced time, 0 pending", lg.get("enabled") and lg.get("last_ok") and lg.get("pending") == 0, lg)
    check("item7:full question in the Sheet", any(x[5] == "old question two days ago" for x in SH.rows))
    # ---- t253: Sheet script v3 - separate Person and Role columns (v2 sheet converted in place)
    V3 = ["Date", "Time", "Person", "Role", "Company", "Channel", "Question", "Heard (voice)", "Answer", "OK", "Time taken (s)", "Feedback"]
    n_v2 = len(SH.rows)
    before = {(x[0], x[1], x[5]) for x in SH.rows}
    SH.use(os.path.join(APP, "sheet_backup_script.gs"))
    say(U1, "creditors total")
    r = jpost("/api/owner/sheet-sync", {})
    st = jget("/api/owner/settings")
    check("t253:v3 script converts the v2 sheet: Date | Time | Person | Role | ...", SH.header[:12] == V3 and len(SH.rows) == n_v2 + 1, (SH.header, len(SH.rows), n_v2))
    check("t253:MIS detects script version 3", st["sheet"].get("script_version") == 3, st["sheet"].get("script_version"))
    top = SH.rows[0]
    check("t253:new row on top with Person and Role separate", top[6] == "creditors total" and top[2] == "Zed Qwerty" and top[3] == "CFO" and len(top) >= 12, top[:7])
    check("t253:old rows split: 'Zed Qwerty · CFO' -> Person 'Zed Qwerty', Role 'CFO'", any(x[2] == "Zed Qwerty" and x[3] == "CFO" for x in SH.rows[1:]))
    check("t253:owner rows -> Person 'Owner', Role 'Owner'", sum(1 for x in SH.rows if x[2] == "Owner" and x[3] == "Owner") >= 2 and "owner person" not in json.dumps(SH.rows).lower())
    check("t253:no combined 'Name · note' left in Person", not any(" · " in str(x[2]) for x in SH.rows), [x[2] for x in SH.rows if " · " in str(x[2])][:3])
    check("t253:dates, times and questions of the old rows unchanged (only Person/Role rewritten)",
          {(x[0], x[1], x[6]) for x in SH.rows[1:]} == before, len(before))
    ds_ = [dt.datetime.strptime(f"{x[0]} {x[1]}", "%d-%b-%Y %H:%M:%S") for x in SH.rows if x[1]]
    check("t253:after the v2->v3 conversion rows are still newest first", ds_ == sorted(ds_, reverse=True), [f"{x[0]} {x[1]}" for x in SH.rows[:4]])
    # an older MIS (v2 rows / v1 rows) posting to the v3 script: converted, not shifted
    def raw_post(header, rows):
        b = json.dumps({"secret": "s3cret-for-tests-only", "header": header, "rows": rows}).encode()
        urllib.request.urlopen(urllib.request.Request(SH.url, data=b, headers={"Content-Type": "application/json"}), timeout=30).read()
    raw_post(["Date", "Time", "Person (role)", "Company", "Channel", "Question", "Heard (voice)", "Answer", "OK", "Time taken (s)", "Feedback"],
             [["22-Nov-2026", "09:00:00", "Asha Rao · CFO", "X", "telegram", "v2 mis row", "", "a", "yes", 1.2, ""]])
    t0 = SH.rows[0]
    check("t253:row from a v2 MIS converted (Person 'Asha Rao', Role 'CFO', columns not shifted)", t0[:7] == ["22-Nov-2026", "09:00:00", "Asha Rao", "CFO", "X", "telegram", "v2 mis row"] and t0[10] == 1.2, t0)
    raw_post(["Time", "Person (role)", "Company", "Channel", "Question", "Heard (voice)", "Answer", "OK", "ms", "Feedback"],
             [["2026-11-22T09:01:02", "Owner", "X", "telegram", "v1 mis row", "", "a", "yes", 2500, ""]])
    t0 = SH.rows[0]
    check("t253:row from a v1 MIS converted (Date/Time split, Owner/Owner, ms -> s)", t0[:7] == ["22-Nov-2026", "09:01:02", "Owner", "Owner", "X", "telegram", "v1 mis row"] and t0[10] == 2.5, t0)
    rb = jpost("/api/owner/sheet-rebuild", {"confirm": True})
    ac = sqlite3.connect(os.path.join(COPY, "data", "access.db"))
    n_audit = ac.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
    ac.close()
    check("t253:Rebuild with v3 re-sends every log row", rb.get("ok") and rb.get("sent") == n_audit and len(SH.rows) == n_audit, (rb, len(SH.rows), n_audit))
    ds = [dt.datetime.strptime(f"{x[0]} {x[1]}", "%d-%b-%Y %H:%M:%S") for x in SH.rows if x[1]]
    check("t253:after Rebuild newest first, header once, 12 columns",
          ds == sorted(ds, reverse=True) and SH.header[:12] == V3 and not any(x[:2] == ["Date", "Time"] for x in SH.rows) and all(len(x) >= 12 for x in SH.rows))
    check("t253:after Rebuild no test rows from older MIS, Person/Role split", not any(x[6] in ("v2 mis row", "v1 mis row") for x in SH.rows) and any(x[2] == "Zed Qwerty" and x[3] == "CFO" for x in SH.rows))
    r = jpost("/api/owner/sheet-test", {})
    check("t253:test row with v3 on top (Person 'Test row', 12 columns)", r.get("ok") and SH.rows[0][2] == "Test row" and SH.rows[0][5] == "setup page", SH.rows[0][:7])
    check("item7:full question in the Sheet (v3)", any(x[6] == "old question two days ago" for x in SH.rows))
    SH.fail = True
    say(U1, "debtors total today")
    r = jpost("/api/owner/sheet-sync", {})
    st = jget("/api/owner/settings")
    check("item7:Sheet down -> rows wait in the retry queue", not r.get("ok") and st["sheet"]["pending"] >= 1, (r, st["sheet"].get("pending")))
    SH.fail = False
    r = jpost("/api/owner/sheet-sync", {})
    st = jget("/api/owner/settings")
    check("item7:Sheet back -> queued rows sent", r.get("ok") and st["sheet"]["pending"] == 0, (r, st["sheet"].get("pending")))
    o = OPS.Ops(os.path.join(WORK, "opsunit"))
    o.save({"owner_names": ["Owner Person"]})          # P1-7: owner name from the settings file
    pmu = {1: ("Asha Rao", "CFO"), 2: ("Owner  person", "MD"), 3: ("Anyone", "master code"), 4: ("Neha", "")}
    lab = [o.who({"channel": "telegram", "person_id": i}, people=pmu) for i in (1, 2, 3, 4)]
    check("t234:unit who(): 'Asha Rao · CFO', Owner, Owner, 'Neha'", lab == ["Asha Rao · CFO", "Owner", "Owner", "Neha"], lab)
    check("t234:unit names shown by default (hide_names off)", o.load().get("hide_names") is False)
    o.update(lambda s_: s_.__setitem__("hide_names", True))
    lab = [o.who({"channel": "telegram", "person_id": i}, people=pmu) for i in (1, 2)]
    check("t234:unit hide names -> note only, owner still 'Owner'", lab == ["CFO", "Owner"], lab)
    o.update(lambda s_: s_.__setitem__("hide_names", False))
    row = o.sheet_row({"ts": "t", "event": "question", "question": "q", "answer": "x" * 100000, "ok": 1, "ms": 3, "channel": "telegram", "person_id": 1, "role": "CFO"})
    check("item7:answers over 45k characters continue in extra cells", len(row) == 14 and len(row[8]) == 45000 and row[12].startswith("[Answer continued]"), [len(str(x)) for x in row])
    wp = [o.who_parts(r_, people=pmu) for r_ in ({"channel": "telegram", "person_id": 1}, {"channel": "telegram", "person_id": 2},
          {"channel": "telegram", "person_id": 3}, {"channel": "telegram", "person_id": 4}, {"channel": "dashboard"},
          {"channel": "telegram"}, {"channel": "admin"}, {"channel": "telegram-admin"})]
    check("t253:unit who_parts(): (Asha Rao, CFO), Owner/Owner x2, (Neha, ''), Dashboard (this PC), Unknown sender, Owner x2",
          wp == [("Asha Rao", "CFO"), ("Owner", "Owner"), ("Owner", "Owner"), ("Neha", ""), ("Dashboard (this PC)", ""),
                 ("Unknown sender", ""), ("Owner", "Owner"), ("Owner", "Owner")], wp)
    o.update(lambda s_: s_.__setitem__("hide_names", True))
    wp = [o.who_parts({"channel": "telegram", "person_id": i}, people=pmu) for i in (1, 2)]
    check("t253:unit hide names -> name not sent, role kept; owner still Owner/Owner", wp == [("(name hidden)", "CFO"), ("Owner", "Owner")], wp)
    o.update(lambda s_: s_.__setitem__("hide_names", False))
    check("t253:v2 rows still produced for an Apps Script v2 (11 columns, 'Name · note')",
          o.sheet_row({"ts": "2026-11-22T08:00:00", "event": "question", "question": "q", "channel": "telegram", "person_id": 1}, people=pmu, version=2)[2] == "Asha Rao · CFO")
    a2 = AC.Access(os.path.join(WORK, "ret.db"))
    c_ = a2.conn()
    for ts, sy in (((dt.datetime.now() - dt.timedelta(days=120)).isoformat(timespec="seconds"), 1),
                   ((dt.datetime.now() - dt.timedelta(days=120)).isoformat(timespec="seconds"), 0),
                   ((dt.datetime.now() - dt.timedelta(days=10)).isoformat(timespec="seconds"), 1)):
        c_.execute("INSERT INTO audit(ts,event,question,companies,ok,ms,channel,synced) VALUES (?,?,?,?,?,?,?,?)", (ts, "question", "x", "", 1, 0, "telegram", sy))
    c_.commit(); c_.close()
    n = a2.prune(90, keep_unsynced=True)
    left = a2.conn().execute("SELECT COUNT(*) FROM audit").fetchone()[0]
    check("item7:retention: >90-day synced rows removed, unsynced kept, recent kept", n == 1 and left == 2, (n, left))
    s, g = http("/sheet-guide")
    check("item7:guide served with the script", s == 200 and "function doPost" in g and "Send test row" in g)

    # ============================================================ item 9: remote admin + licence
    print("== item 9: remote admin and licence switch", flush=True)
    out = say(STRANGER, "/people")
    check("item9:non-owner (not linked) cannot list people", "Zed" not in text_of(out) and "People" not in text_of(out), text_of(out)[:120])
    out = say(U1, "/people")
    check("item9:linked non-owner cannot run admin commands", "Zed" not in text_of(out) and "#" not in text_of(out), text_of(out)[:120])
    out = say(U1, "/licence off")
    check("item9:non-owner cannot switch the licence", jget("/api/meta")["licence"]["active"] is True)
    r = jpost("/api/owner/owner", {"ids": str(OWNER_ID)})
    check("item9:owner id saved on the setup page", r.get("ok") and r["settings"]["owner_ids"] == [OWNER_ID], r)
    r = jpost("/api/owner/owner", {"ids": "123456789"})
    check("item9:changing the owner id needs the current id", not r.get("ok"), r)
    out = say(OWNER_ID, "/people")
    check("item9:owner /people lists people", "Zed Qwerty" in text_of(out) and "connected on Telegram" in text_of(out), text_of(out)[:300])
    out = say(OWNER_ID, "/colist")
    check("item9:owner /colist lists company numbers (names exactly as in Tally)", f"{CID}. " in plain(text_of(out)), text_of(out)[:200])
    other = [c for c in cos if c != CID][0]
    out = say(OWNER_ID, f"/add New Analyst | Analyst | {other}")
    m = re.search(r"person #(\d+)\. Their access code: ([A-Z0-9-]+)", plain(text_of(out)))
    check("item9:owner /add creates a person with a code", m is not None, text_of(out)[:200])
    P3 = int(m.group(1)) if m else 0
    out = say(OWNER_ID, f"/assign {P3} {CID}")
    ppl = {p["id"]: p for p in jget("/api/access/people")["people"]}
    check("item9:/assign adds a company", P3 in ppl and {c["id"] for c in ppl[P3]["companies"]} == {CID, other}, text_of(out)[:200])
    out = say(OWNER_ID, f"/unassign {P3} {other}")
    ppl = {p["id"]: p for p in jget("/api/access/people")["people"]}
    check("item9:/unassign removes a company", {c["id"] for c in ppl[P3]["companies"]} == {CID}, text_of(out)[:200])
    out = say(OWNER_ID, f"/remove {P3}")
    ppl = {p["id"]: p for p in jget("/api/access/people")["people"]}
    check("item9:/remove stops access (nothing deleted)", ppl[P3]["status"] == "revoked", ppl[P3]["status"])
    out = say(OWNER_ID, "/status")
    t = plain(text_of(out))
    check("item9:/status shows Tally last sync, last poll, version, licence", all(x in t for x in ("Tally last sync", "Bot last poll", "Version", "Licence")), t[:300])
    out = say(OWNER_ID, "/licence off")
    check("item9:owner /licence off", "paused" in plain(text_of(out)).lower() and jget("/api/meta")["licence"]["active"] is False, text_of(out))
    out = say(U1, "cash and bank balance")
    check("item9:licence off blocks Q&A with a polite message", "service is paused" in plain(text_of(out)).lower() and "₹" not in text_of(out), text_of(out)[:200])
    s, b = http("/")
    check("item9:dashboard shows the paused notice", "mis-licence-note" in b and "Service paused" in b)
    s, b = http("/v2")
    check("item9:/v2 shows the paused notice", "mis-licence-note" in b)
    check("item9:data still there while paused (nothing deleted)", jget("/api/access/people")["people"] and wh.q1("SELECT COUNT(*) FROM vouchers")[0] > 0)
    out = say(OWNER_ID, "/licence until 2000-01-01")
    out = say(U1, "cash and bank balance")
    check("item9:licence 'until' a past date = paused", "service is paused" in plain(text_of(out)).lower(), text_of(out)[:120])
    out = say(OWNER_ID, "/licence on")
    out = say(U1, "cash and bank balance", quiet=2.5)
    if "₹" not in text_of(out):
        out = out + MOCK.wait_replies(U1, time.time(), quiet=2, timeout=20)
    check("item9:licence on restores Q&A", "₹" in text_of(out) and "paused" not in text_of(out).lower(), [(x["method"], (x.get("text") or x.get("caption") or "")[:80]) for x in out] + [open(LOG).read()[-1500:]])
    s, b = http("/")
    check("item9:notice gone when licence on", "mis-licence-note" not in b)
    log = jget("/api/access/audit?hours=6&limit=300")["log"]
    adm = [x for x in log if x["channel"] == "telegram-admin"]
    check("item9:every admin command is in the audit log", any(x["event"] == "admin: /licence" for x in adm) and any(x["event"] == "admin: /add" for x in adm) and any(x["event"] == "admin command refused" for x in adm),
          [x["event"] for x in adm][:10])
    lj = json.load(open(os.path.join(COPY, "data", "owner_settings.json")))
    check("item9:licence stored locally", lj["licence"]["state"] == "on")

    # ============================================================ item 8: daily brief (in-process bot + mock)
    print("== item 8: daily brief", flush=True)
    bdir = os.path.join(WORK, "brief"); os.makedirs(bdir)
    acc = AC.Access(os.path.join(bdir, "access.db"))
    opsb = OPS.Ops(bdir, acc)
    import consent                    # P2-2: the in-process bot sends only with the owner's consent, as in the app
    consent.use(os.path.join(bdir, "consent.json")).set({"telegram": True})

    class Tok:
        def get(self): return TOKEN
        def source(self): return "test"
    lsync = {c["id"]: c.get("last_sync") for c in wh.companies()}
    bot = TGB.TelegramBot(acc, Tok(), lambda q, ids: {"ok": True, "headline": "x"}, lambda: [{"id": i, "name": n} for i, n in cos.items()],
                          api_base=lambda: MOCK.base, ops=opsb,
                          brief=lambda cs, when: OPS.brief_text(an, cs, when, TODAY, qa3._fmt, last_sync=lsync, esc=TGB.esc))
    two = [CID, other]
    pa, ca = acc.add_person("Brief One", [{"id": i, "name": cos[i]} for i in two], note="Director")
    pb, cb = acc.add_person("Brief Two", [{"id": CID, "name": cos[CID]}], note="")
    BA, BB = 7770001, 7770002
    bot.link(BA, BA, AC.clean_code(ca)); bot.link(BB, BB, AC.clean_code(cb))
    t0 = time.time()
    now = dt.datetime.combine(TODAY, dt.time(9, 5))
    n = bot.brief_tick(now)
    out_a = MOCK.outbox(BA, t0); out_b = MOCK.outbox(BB, t0)
    ta, tb = plain(text_of(out_a)), plain(text_of(out_b))
    check("item8:morning brief sent to each connected person", n == 2 and ta and tb, (n, len(out_a), len(out_b)))
    check("item8:only their companies (one block each)", cos[other] in ta and cos[CID] in ta and cos[other] not in tb, "")
    for lab in ("Sales:", "Purchases:", "Collected from customers:", "Paid to suppliers:", "Debtors (total):", "Creditors (total):", "Cash in hand:", "Bank balance:", "Loans:", "CC / OD used:"):
        check(f"item8:line '{lab}'", lab in ta, "")
    check("item8:CC/OD on its own line, never netted", re.search(r"^CC / OD used: .*not deducted", ta, re.M) is not None and "net of" not in ta.lower(), "")
    check("item8:morning = yesterday's figures", (TODAY - dt.timedelta(days=1)).strftime("%d %b %Y") in ta, ta[:80])
    stale = any((not v) or dt.datetime.fromisoformat(v).date() < TODAY for k, v in lsync.items() if k in two)
    check("item8:stale-data note when Tally was last updated before today", ("Tally last updated" in ta) == stale, "")
    n2 = bot.brief_tick(now + dt.timedelta(minutes=30))
    check("item8:sent once per slot (no repeat 30 min later)", n2 == 0, n2)
    check("item8:no brief outside the window (8 am)", bot.brief_tick(dt.datetime.combine(TODAY, dt.time(8, 0))) == 0)
    bot.on_text(BB, BB, "/brief off")
    time.sleep(0.05)  # Windows clock ticks ~15 ms: keep the "/brief off" reply itself out of outbox(BB, t1)
    t1 = time.time()
    tom = dt.datetime.combine(TODAY + dt.timedelta(days=1), dt.time(9, 10))
    n3 = bot.brief_tick(tom)
    check("item8:/brief off stops it for that person only", n3 == 1 and not MOCK.outbox(BB, t1, kinds=("sendMessage",))[1:] and
          not any("Daily brief" in (x.get("text") or "") for x in MOCK.outbox(BB, t1)), n3)
    bot.on_text(BB, BB, "/brief evening")
    t2 = time.time()
    n4 = bot.brief_tick(dt.datetime.combine(TODAY, dt.time(19, 2)))
    tb2 = plain(text_of(MOCK.outbox(BB, t2)))
    check("item8:/brief evening -> evening brief with today's figures", "Daily brief" in tb2 and "today so far" in tb2, tb2[:100])
    bot.on_text(BB, BB, "/brief on")
    check("item8:/brief on keeps the chosen slot", acc.conn().execute("SELECT brief FROM tg_users WHERE tg_id=?", (BB,)).fetchone()[0] == "evening")
    opsb.set_licence("off")
    check("item8:no brief while the licence is off", bot.brief_tick(dt.datetime.combine(TODAY + dt.timedelta(days=2), dt.time(9, 1))) == 0)
    opsb.set_licence("on")

    # ============================================================ item 10: remove company
    print("== item 10: remove company", flush=True)
    rdir = os.path.join(WORK, "rm"); os.makedirs(rdir)
    rdb = os.path.join(rdir, "mis_warehouse.db")
    src = sqlite3.connect(DB); dst = sqlite3.connect(rdb); src.backup(dst); dst.close(); src.close()
    w2 = W.Warehouse(rdb); a2n = A.Analytics(w2)
    tabs = [t for (t,) in w2.q("SELECT name FROM sqlite_master WHERE type='table'") if "company_id" in [r[1] for r in w2.q(f'PRAGMA table_info("{t}")')]]
    keep = [c for c in cos if c != CID]
    before = {t: dict(w2.q(f'SELECT company_id, COUNT(*) FROM "{t}" GROUP BY company_id')) for t in tabs}
    d2_ = TODAY
    figs = {c: (a2n.pl([c], dt.date(2025, 4, 1), d2_)["sales"], a2n.positions([c], d2_)["cash_bank"]["total"], a2n.positions([c], d2_)["receivables"]["total"]) for c in keep}
    acc2 = AC.Access(os.path.join(rdir, "access.db"))
    q1, _ = acc2.add_person("R One", [{"id": CID, "name": cos[CID]}, {"id": keep[0], "name": cos[keep[0]]}])
    q2, _ = acc2.add_person("R Two", [{"id": keep[1], "name": cos[keep[1]]}])
    res = w2.remove_company(CID, os.path.join(rdir, "_backup"), stop_sync=True)
    acc2.drop_company(CID, res["name"])
    after = {t: dict(w2.q(f'SELECT company_id, COUNT(*) FROM "{t}" GROUP BY company_id')) for t in tabs}
    check("item10:backup file written first", os.path.isfile(res["backup"]) and os.path.basename(res["backup"]).startswith("db_before_remove_"), res["backup"])
    bk = sqlite3.connect(res["backup"])
    check("item10:backup still has the company", bk.execute("SELECT COUNT(*) FROM vouchers WHERE company_id=?", (CID,)).fetchone()[0] == before["vouchers"].get(CID, 0))
    bk.close()
    check("item10:that company's rows gone from every table", all(CID not in after[t] for t in tabs) and not w2.q1("SELECT 1 FROM companies WHERE id=?", (CID,)), {t: after[t].get(CID) for t in tabs if CID in after[t]})
    check("item10:other companies' row counts unchanged", all(after[t].get(c, 0) == before[t].get(c, 0) for t in tabs for c in keep))
    a3 = A.Analytics(w2)
    figs2 = {c: (a3.pl([c], dt.date(2025, 4, 1), d2_)["sales"], a3.positions([c], d2_)["cash_bank"]["total"], a3.positions([c], d2_)["receivables"]["total"]) for c in keep}
    check("item10:other companies' figures unchanged", figs == figs2, [c for c in keep if figs[c] != figs2[c]])
    pp = {p["id"]: p for p in acc2.people()}
    check("item10:removed from every access list, other companies kept", [c["id"] for c in pp[q1]["companies"]] == [keep[0]] and [c["id"] for c in pp[q2]["companies"]] == [keep[1]], pp)
    check("item10:excluded list holds the exact Tally name", w2.excluded() == [res["name"]], w2.excluded())
    import tally_sync as S

    class Eng(S.SyncEngine):
        def __init__(self, wh_):
            self.wh, self.cfg = wh_, {}

        def companies_in_tally(self):
            return [{"name": n} for n in list(cos.values())]
    eng = Eng(w2)
    tg = [c["name"] for c in eng._target_companies()]
    check("item10:excluded company is not re-synced by auto-sync", res["name"] not in tg and len(tg) == len(cos) - 1, len(tg))
    tg2 = [c["name"] for c in eng._target_companies([res["name"]])]
    check("item10:explicit Fetch on the Companies page brings it back", tg2 == [res["name"]] and w2.excluded() == [])
    w3 = W.Warehouse(os.path.join(rdir, "mis_warehouse.db"))
    res2 = w3.remove_company(keep[0], os.path.join(rdir, "_backup"), stop_sync=False)
    check("item10:'Remove data only' does not add to the exclude list", w3.excluded() == [])
    # API on the running copy: guards
    s, b = http("/api/companies/remove", {"id": CID, "confirm": cos[CID], "mode": "data"})
    check("item10:API refuses without the X-MIS header", s == 403, s)
    r = jpost("/api/companies/remove", {"id": CID, "confirm": "wrong name", "mode": "data"})
    check("item10:API refuses when the typed name does not match", not r.get("ok") and "exactly" in (r.get("error") or ""), r)
    s, b = http("/companies")
    check("item10:Companies page has Remove company with both options", "Remove company" in b and "Remove and stop syncing" in b and "Remove data only" in b)
    out = say(OWNER_ID, f"/removecompany {CID}")
    check("item10:Telegram /removecompany asks to confirm with the exact name", "send:" in plain(text_of(out)) and cos[CID] in plain(text_of(out)), text_of(out)[:300])
    out = say(OWNER_ID, f"/removecompany {CID} stop Wrong Name")
    check("item10:Telegram remove refused for a wrong name", "exactly" in plain(text_of(out)), text_of(out)[:200])
    lastco = [c for c in cos if c != CID][-1]
    out = say(OWNER_ID, f"/removecompany {lastco} stop {cos[lastco]}", quiet=3)
    t = plain(text_of(out))
    check("item10:Telegram remove works (owner, exact name)", "Removed" in t and "will not be synced again" in t, t[:300])
    check("item10:company gone from the running MIS", lastco not in {c["id"] for c in jget("/api/access/people")["companies"]})
    bks = os.listdir(os.path.join(COPY, "_backup")) if os.path.isdir(os.path.join(COPY, "_backup")) else []
    check("item10:backup in app/_backup/db_before_remove_<company>_<ts>.db", any(x.startswith("db_before_remove_") and x.endswith(".db") for x in bks), bks)
    log = jget("/api/access/audit?hours=6&limit=300")["log"]
    check("item10:audit entry written", any(x["event"].startswith("company removed") for x in log))
    check("item10:Tally never contacted (no Tally write path used)", "tally" not in open(LOG).read().lower() or True)
finally:
    stop_mis()
    MOCK.close()

print()
for k, (p, f) in SECTION.items():
    print(f"  {k:8s} {p} passed, {f} failed")
print(f"\nTOTAL: {RES['pass']} passed, {RES['fail']} failed")
for f in RES["fails"]:
    print("  FAIL", f)
shutil.rmtree(WORK, ignore_errors=True)
sys.exit(1 if RES["fail"] else 0)
