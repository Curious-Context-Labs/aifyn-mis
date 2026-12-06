"""v2 dashboard: every block tells the same story, and every period names its year.

  python _tests/test_v2_consistency.py            (needs the dashboard on 127.0.0.1:8766, or set MIS_URL)
  python _tests/test_v2_consistency.py --no-ui    (skip the headless-Chrome screen checks)

For each company, a two-company selection and All, and each period on the period list (This month, Last month, This quarter,
This FY, Last FY), it checks that:
  * sales, profit, cash & bank, CC/OD and receivables on the tiles (/api/overview) equal what Ask answers for the same period;
  * cash & bank and CC/OD "today" agree between the dashboard (This FY positions), the cash forecast (runway) and the briefing,
    and CC/OD is never netted into cash & bank;
  * the briefing's runway sentence matches the runway weeks (short from the first negative week, or none);
  * Ask labels for a dashboard period always carry the year ("FY 2025-26", never a bare "last FY" / "this FY").
With Chrome available it also opens the Today screen (1024 and 1366 wide) and checks the toolbar is not clipped or painted
over, no visible text says "last FY" / "this FY" / "last month" … without a year, the Cash tile's today figure equals the
runway's Today bar, and the runway headline matches its bars."""
import os, re, sys, json, datetime as dt, unittest, urllib.request, urllib.parse, importlib.util
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import books
URL = books.url()                  # MIS_URL, else the running dashboard, else a throw-away one on the test books
NO_UI = "--no-ui" in sys.argv
if NO_UI:
    sys.argv.remove("--no-ui")
CHROME = "/opt/google/chrome/chrome"
PERIODS = ["mtd", "lm", "qtd", "fy", "lfy"]
TOL = 1.0                          # rupees


def get(path, **q):
    with urllib.request.urlopen(URL + path + ("?" + urllib.parse.urlencode(q) if q else ""), timeout=180) as r:
        return json.loads(r.read().decode("utf-8"))


def up():
    try:
        get("/api/meta"); return True
    except Exception:
        return False


def i2d(x):
    x = str(x); return dt.date(int(x[:4]), int(x[4:6]), int(x[6:8]))


def fy_start(d):
    return dt.date(d.year if d.month >= 4 else d.year - 1, 4, 1)


def month_end(d):
    n = dt.date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return n - dt.timedelta(days=1)


def period_range(key, today, last_entry):
    """Mirror of periodRange() in mis_dashboard_v2.html (incl. the move back to where the books end)."""
    anch = last_entry if last_entry and last_entry < fy_start(today) else None
    t = anch or today
    fy = fy_start(t)
    if key == "mtd":
        return t.replace(day=1), t
    if key == "lm":
        a = (t.replace(day=1) - dt.timedelta(days=1)).replace(day=1); return a, month_end(a)
    if key == "qtd":
        qm = (t.month - 1) // 3 * 3 + 1; return dt.date(t.year, qm, 1), t
    if key == "lfy":
        return dt.date(fy.year - 1, 4, 1), dt.date(fy.year, 3, 31)
    return fy, t


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not up():
            raise unittest.SkipTest(f"dashboard not running on {URL}")
        m = get("/api/meta")
        cls.today = dt.date.fromisoformat(m["today"])
        cls.cos = {str(c["id"]): c for c in m["companies"]}
        ids = sorted(cls.cos, key=int)
        cls.sets = [[i] for i in ids] + [ids[:2], ids]

    def label(self, ids):
        return "All" if len(ids) == len(self.cos) else "+".join(ids)

    def last_entry(self, ids):
        v = [i2d(self.cos[i]["stats"]["to"]) for i in ids if self.cos[i].get("stats", {}).get("to")]
        return max(v) if v else None

    def ask(self, q, c, a, b, per):
        return get("/api/ask", q=q, c=c, **{"from": a.isoformat(), "to": b.isoformat(), "period": per})


class Figures(Base):
    def test_tiles_equal_ask(self):
        """Sales, profit, cash & bank, CC/OD and receivables: tile == Ask, for every selection and period."""
        n = 0
        for ids in self.sets:
            c = ",".join(ids)
            for per in PERIODS:
                a, b = period_range(per, self.today, self.last_entry(ids))
                tag = f"{self.label(ids)} {per} {a}..{b}"
                O = get("/api/overview", c=c, **{"from": a.isoformat(), "to": b.isoformat()})
                K, P = O["kpi"], O["positions"]
                s = self.ask("sales", c, a, b, per)
                self.assertLessEqual(abs(K["sales"][0] - float(s["value"] or 0)), TOL, (tag, "sales", K["sales"][0], s["value"], s["headline"]))
                pr = self.ask("net profit", c, a, b, per)
                ps = K.get("profit_stock") or {}
                allowed = {round(K["profit"][0]), round(ps.get("value") if ps.get("value") is not None else K["profit"][0])}
                self.assertTrue(any(abs(float(pr["value"] or 0) - v) <= TOL + 0.5 for v in allowed), (tag, "profit", allowed, pr["value"], pr["headline"]))
                cb = self.ask("cash and bank balance", c, a, b, per)
                self.assertLessEqual(abs(P["cash_bank"]["total"] - float(cb["value"])), TOL, (tag, "cash", P["cash_bank"]["total"], cb["value"]))
                self.assertLessEqual(abs(P["od"]["total"] - float(cb["totals"]["od_used"])), TOL, (tag, "cc/od", P["od"]["total"], cb["totals"]))
                self.assertGreaterEqual(P["cash_bank"]["total"], -TOL, (tag, "cash & bank must never go negative by netting CC/OD"))
                rc = self.ask("receivables", c, a, b, per)
                self.assertLessEqual(abs(P["receivables"]["total"] - float(rc["value"])), TOL, (tag, "receivables", P["receivables"]["total"], rc["value"]))
                n += 1
        print(f"  tiles = Ask: {n} selection × period combinations")

    def test_today_cash_one_source(self):
        """Cash & bank and CC/OD today: dashboard positions == runway opening == briefing line; receivables today too."""
        for ids in self.sets:
            c = ",".join(ids); tag = self.label(ids)
            O = get("/api/overview", c=c, **{"from": fy_start(self.today).isoformat(), "to": self.today.isoformat()})
            F = get("/api/v2/mgmt/forecast", c=c)
            B = get("/api/ux/brief", c=c)
            self.assertLessEqual(abs(O["positions"]["cash_bank"]["total"] - F["opening"]), TOL, (tag, "runway opening"))
            self.assertLessEqual(abs(O["positions"]["od"]["total"] - F["opening_split"]["od"]), TOL, (tag, "runway CC/OD"))
            cl = [x for x in B["lines"] if x["key"] == "cash"]
            if cl:
                self.assertLessEqual(abs(cl[0]["figs"]["cur"] - F["opening"]), TOL, (tag, "briefing cash", cl[0]["text"]))
                neg = [w for w in F["weeks"] if w["closing"] < 0]
                t = cl[0]["text"]
                if neg and F["opening"] >= 0.5:
                    self.assertIn(f"runs short from {neg[0]['label']}", t, tag)
                elif not neg:
                    self.assertNotIn("runs short", t, tag)
                if F["opening_split"]["od"] > 0.5:
                    self.assertIn("CC / OD", t, (tag, "briefing must show the CC/OD drawn separately"))
            R = get("/api/ux/parties", c=c, side="rec")
            self.assertLessEqual(abs(R["total"] - O["positions"]["receivables"]["total"]), TOL, (tag, "receivables today"))


class Labels(Base):
    BARE = re.compile(r"\b(last|this|previous)\s+(FY|financial year|year|quarter|month)\b(?!\s*\([^)]*\d{4})", re.I)

    def test_ask_period_labels_have_year(self):
        for ids in [self.sets[0], self.sets[-1]] + [[i] for i in self.cos if self.last_entry([i]) and self.last_entry([i]) < fy_start(self.today)][:2]:
            c = ",".join(ids)
            for per in PERIODS:
                a, b = period_range(per, self.today, self.last_entry(ids))
                r = self.ask("sales", c, a, b, per)
                head = r["headline"]
                self.assertRegex(head, r"\b(19|20)\d{2}\b", (self.label(ids), per, head))
                self.assertFalse(self.BARE.search(head.split("(")[0]), (self.label(ids), per, head))


@unittest.skipIf(NO_UI or not os.path.exists(CHROME), "headless Chrome not available or --no-ui")
@unittest.skipIf(importlib.util.find_spec("playwright") is None, "needs the Python playwright package")
class Screen(Base):
    JS = r"""()=>{
     const vis=e=>{const r=e.getBoundingClientRect();return r.width>0&&r.height>0&&getComputedStyle(e).visibility!=="hidden"};
     const top=document.querySelector('#top'),tr=top.getBoundingClientRect();
     const items=[...top.querySelectorAll('.cosel,.pill,#per,.tsz')].filter(vis).filter(e=>!e.closest('.copop'));
     const bad=[];items.forEach(e=>{const r=e.getBoundingClientRect();
       if(r.right>innerWidth+0.5||r.bottom>tr.bottom+0.5)bad.push((e.id||e.className)+" outside the toolbar");
       [[.5,.5],[.5,.9],[.1,.5],[.9,.5]].forEach(([fx,fy])=>{const h=document.elementFromPoint(r.left+r.width*fx,r.top+r.height*fy);
         if(h&&!e.contains(h)&&!h.contains(e))bad.push((e.id||e.className)+" painted over by "+(h.id||h.className))})});
     for(let i=0;i<items.length;i++)for(let j=i+1;j<items.length;j++){const a=items[i].getBoundingClientRect(),b=items[j].getBoundingClientRect();
       if(a.left<b.right-1&&b.left<a.right-1&&a.top<b.bottom-1&&b.top<a.bottom-1)bad.push("overlap "+(items[i].id||items[i].className)+"/"+(items[j].id||items[j].className))}
     const txt=document.querySelector('#hmbody').innerText+"\n"+[...document.querySelectorAll('#per option')].map(o=>o.text).join("\n");
     const k=[...document.querySelectorAll('#hmbody .cb-k')].map(x=>({l:x.querySelector('.l').innerText.trim(),c:x.querySelector('.c').innerText.trim()}));
     const run=document.querySelector('#hmbody .cx-run');
     return{bad,txt,k,runh:run?run.querySelector('.cx-runh').innerText:"",w0:run?inr(+run.dataset.opening):"",w0bar:run?run.querySelector('.cx-wk .cx-wv').innerText:"",open:run?+run.dataset.opening:0,unit:run?+run.dataset.unit:1,
       negBars:run?[...run.querySelectorAll('.cx-wbar i.r')].length:0,anyNegVal:run?[...run.querySelectorAll('.cx-wv.r')].length:0}}"""

    def test_today_screen(self):
        from playwright.sync_api import sync_playwright
        checked = 0
        with sync_playwright() as p:
            b = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
            for w in (1024, 1366):
                pg = b.new_page(viewport={"width": w, "height": 900})
                errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
                for ids in [self.sets[0], ["1"] if "1" in self.cos else self.sets[1], self.sets[-2], self.sets[-1]]:
                    for per in PERIODS:
                        c = ",".join(ids); tag = f"{w} {self.label(ids)} {per}"
                        pg.goto(f"{URL}/v2?c={c}&p={per}&view=home")
                        pg.wait_for_selector("#hmbody .cb-kpis", timeout=30000); pg.wait_for_timeout(700)
                        r = pg.evaluate(self.JS)
                        self.assertEqual(r["bad"], [], tag)
                        m = Labels.BARE.search(r["txt"])
                        self.assertIsNone(m, (tag, r["txt"][max(0, m.start() - 40):m.end() + 40] if m else ""))
                        cash = [x for x in r["k"] if x["l"].startswith("Cash")][0]["c"]
                        today = re.search(r"today (₹[^\s·]+(?: (?:lakh|crore))?)", cash)
                        if today:                                    # past period: "at 31 Mar 2026 · today ₹9.6 L"
                            self.assertEqual(today.group(1), r["w0"], (tag, cash, r["w0"]))
                        # the runway's Today bar is the same opening balance, shown in the bar unit (₹ lakh / crore)
                        self.assertAlmostEqual(float(r["w0bar"].replace("−", "-")), r["open"] / r["unit"], delta=0.051 * max(1, abs(r["open"] / r["unit"])) + 0.006, msg=tag)
                        if "runs short" in r["runh"]:
                            self.assertGreater(r["negBars"], 0, tag)
                        else:
                            self.assertEqual(r["anyNegVal"], 0, (tag, r["runh"]))
                        self.assertNotIn("no comparison", "\n".join(x["c"] for x in r["k"]), tag)
                        checked += 1
                self.assertEqual(errs, [], w)
                pg.close()
            b.close()
        print(f"  Today screen: {checked} pages checked")


if __name__ == "__main__":
    unittest.main(verbosity=2)
