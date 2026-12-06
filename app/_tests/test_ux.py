# -*- coding: utf-8 -*-
"""Checks the UX-phase payloads against the running dashboard (127.0.0.1:8766):
morning briefing, alerts since last visit, the what-if data in the cash forecast (new design),
the customers / suppliers screens, and that the original forecast endpoint keeps its old shape.  Run from app/:  python _tests/test_ux.py"""
import json, urllib.request, urllib.parse, unittest, re, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import books
URL = books.url()                  # running dashboard, else a throw-away one on the test books (_tests/books.py)
def get(path, **q):
    with urllib.request.urlopen(URL + path + "?" + urllib.parse.urlencode(q), timeout=90) as r:
        raw = r.read().decode()
    assert not re.search(r'[:\[,]\s*-?(NaN|Infinity)\b', raw), f"NaN/Infinity in {path} {q}"   # bare JSON tokens, not party names
    return json.loads(raw)
COS = [str(c["id"]) for c in get("/api/meta")["companies"]] + ["all", "3,2"]
def proof_ok(p):
    if "open" in p: return p["open"].get("type") in ("metric", "list", "ledger")
    return p.get("view") == "mgmt" and p.get("tab") in ("fc", "ratios", "overview", "is", "bs")

class UX(unittest.TestCase):
    def test_v2_periods_end_on_books_date(self):
        for c in ["all", "3"]:
            le = get("/api/v2/mgmt/forecast", c=c)["last_entry"]
            for mode in ("mom", "ytd"):
                P = get("/api/v2/mgmt", c=c, mode=mode)["headline"]["periods"]
                self.assertLessEqual(P["cur"]["to"], le, f"{c} {mode}")

    def test_v2_no_negative_multiples(self):
        for c in COS:
            for mode in ("ytd", "mom"):
                for x in get("/api/v2/mgmt/ratios", c=c, mode=mode, cmp="ly")["ratios"]:
                    for w in ("cur", "cmp"):
                        if x["unit"] == "x" and x.get(w) is not None and x[w] < 0:
                            self.assertTrue(x.get("cap_" + w) and "×" not in x["cap_" + w], f"{c} {mode} {x['key']} {w}")
            for ln in get("/api/ux/brief", c=c)["lines"]:
                self.assertNotRegex(ln["text"], r"[−-]\d+(\.\d+)?×|<[−-]\d+×", c)
    def test_company_names(self):
        """New-design text shows each company by its real name in the books (only a trailing ' - (period)' tail dropped)."""
        import re as _re
        raw = get("/api/meta")["companies"]
        real = {c["id"]: _re.sub(r"(\s*-\s*\([^)]*\))+\s*$", "", c["name"]).strip() for c in raw}
        v2 = get("/api/v2/meta")["companies"]
        for c in v2:
            self.assertEqual(c["name"], real[c["id"]], c)
            if c.get("short"): self.assertEqual(c["short"], real[c["id"]], c)
        ok = set(real.values())
        def tags(o, out):
            if isinstance(o, dict):
                for k, v in o.items():
                    if k in ("co", "company") and isinstance(v, str) and v: out.append(v)
                    tags(v, out)
            elif isinstance(o, list):
                for v in o: tags(v, out)
            return out
        for c in ["all", "3,2"]:
            payloads = {"brief": get("/api/ux/brief", c=c), "alerts": get("/api/ux/alerts", c=c), "movers": get("/api/ux/movers", c=c),
                        "rec": get("/api/ux/parties", c=c, side="rec"), "pay": get("/api/ux/parties", c=c, side="pay"),
                        "ask": get("/api/v2/ask", q="top 5 debtors", c=c)}
            seen = 0
            for k, P in payloads.items():
                for t in tags(P, []):
                    seen += 1
                    for part in t.split(", "): self.assertIn(part, ok, f"{c} {k}: company tag {part!r} is not a real company name")
            self.assertGreater(seen, 0, c)
    def test_briefing(self):
        for c in COS:
            b = get("/api/ux/brief", c=c)
            self.assertTrue(len(b["lines"]) == 5, c)
            keys = [x["key"] for x in b["lines"]]
            for k in ("sales", "overdue", "cash", "expense", "ratios"): self.assertIn(k, keys, c)
            for x in b["lines"]:
                self.assertTrue(x["text"].strip() and x["tone"] in ("good", "bad", "neutral"), (c, x))
                self.assertNotIn("-₹", x["text"]); self.assertNotRegex(x["text"], r"\(20\d\d-\d\d\)|from 1-Apr")
                self.assertTrue(proof_ok(x["proof"]), (c, x["proof"]))
    def test_alerts(self):
        for c in COS:
            for since in ("", "2026-03-01"):
                a = get("/api/ux/alerts", c=c, since=since)
                ids = [x["id"] for x in a["alerts"]]; self.assertEqual(len(ids), len(set(ids)), c)
                for x in a["alerts"]:
                    self.assertIn(x["kind"], ("overdue", "ratio", "entry")); self.assertIn(x["sev"], ("red", "amber", "info"))
                    self.assertTrue(x["title"] and proof_ok(x["proof"]), x)
                for f in a["snapshot"]["neg_weeks"]: self.assertIn(f, a["snapshot"]["neg_detail"])
    def test_whatif_ties(self):
        for c in COS:
            f = get("/api/v2/mgmt/forecast", c=c); X = f["whatif"]
            run = f["opening"]
            for w, wk in enumerate(f["weeks"]):
                a, b = w * 7 + 1, w * 7 + 7
                inn = sum(v for p in X["parties"]["in"] for d, v in p["flow"].items() if a <= int(d) <= b) + sum(v for d, v in X["other"]["in"].items() if a <= int(d) <= b)
                out = sum(v for p in X["parties"]["out"] for d, v in p["flow"].items() if a <= int(d) <= b) + sum(v for d, v in X["other"]["out"].items() if a <= int(d) <= b)
                run += inn - out - X["fixed_daily"] * 7
                self.assertAlmostEqual(run, wk["closing"], delta=1.0, msg=f"{c} W{w+1}")
    def test_old_forecast_plain(self):
        # the original dashboard's endpoint must keep its original shape (no what-if, no company tags)
        for c in COS:
            f = get("/api/mgmt/forecast", c=c)
            self.assertNotIn("whatif", f)
            for k in ("top_customers", "top_suppliers"):
                for r in f.get(k) or []: self.assertNotIn("company_id", r)
            g = get("/api/v2/mgmt/forecast", c=c)
            self.assertEqual([w["closing"] for w in f["weeks"]], [w["closing"] for w in g["weeks"]])
    def test_parties(self):
        BK = ["0-30", "31-60", "61-90", "91-180", "180+"]
        for c in COS:
            fc = get("/api/v2/mgmt/forecast", c=c)
            for side in ("rec", "pay"):
                P = get("/api/ux/parties", c=c, side=side); m = f"{c} {side}"
                self.assertEqual([b["k"] for b in P["buckets"]], BK, m)
                self.assertAlmostEqual(sum(b["amount"] for b in P["buckets"]), P["total"], delta=0.011, msg=m)   # exact (to the paisa)
                self.assertEqual(P["count"], P["rows_total"], m); self.assertLessEqual(len(P["rows"]), 200, m)
                L = get("/api/ux/parties/list", c=c, side=side, limit=1000)
                self.assertEqual(L["matched"], P["count"], m)
                self.assertAlmostEqual(L["sum_bal"], P["total"], delta=2, msg=m)
                if P["count"] <= 1000: self.assertAlmostEqual(sum(r["bal"] for r in L["rows"]), P["total"], delta=2, msg=m)
                for srt in ("name", "bal", "overdue", "oldest_days", "last_cash", "days_to_pay", "trend"):
                    for d in ("1", "-1"):
                        L2 = get("/api/ux/parties/list", c=c, side=side, sort=srt, dir=d, limit=1000)
                        self.assertEqual(L2["matched"], P["count"], f"{m} {srt}")
                        if srt in ("bal", "overdue"):
                            v = [r[srt] for r in L2["rows"]]; self.assertEqual(v, sorted(v, reverse=d == "-1"), f"{m} {srt} {d}")
                if P["rows"]:
                    q = P["rows"][0]["name"][:5]
                    L3 = get("/api/ux/parties/list", c=c, side=side, q=q, limit=1000)
                    self.assertTrue(L3["matched"] >= 1 and all(q.lower() in r["name"].lower() for r in L3["rows"]), f"{m} search {q}")
                A_ = get("/api/ux/parties/list", c=c, side=side, tab="adv", limit=1000)
                self.assertEqual(A_["matched"], P["advances"]["count"], m); self.assertAlmostEqual(A_["sum_bal"], P["advances"]["total"], delta=2, msg=m)
                self.assertAlmostEqual(P["overdue"], P["buckets"][3]["amount"] + P["buckets"][4]["amount"], delta=2, msg=m)
                if P["total"] > 0.5: self.assertAlmostEqual(sum(b["pct"] for b in P["buckets"]), 100, delta=0.3, msg=m)
                col = "collections" if side == "rec" else "payments"
                self.assertAlmostEqual(P["next4"]["total"], sum(w[col] for w in fc["weeks"][:4]), delta=2, msg=m)
                self.assertEqual(len(P["days"]), 6, m)
                self.assertAlmostEqual(P["days"][-1]["balance"], P["total"], delta=max(2, abs(P["total"]) * 1e-6), msg=m)
                self.assertTrue(all(r["bal"] > 0 for r in P["rows"]), m)
                for r in P["rows"]:
                    self.assertAlmostEqual(r["trend"][-1], r["bal"], delta=1, msg=r["name"]); self.assertEqual(len(r["trend"]), 12)
                self.assertTrue(0 <= P["top5"]["share"] <= 100.01, m)
                for r in (P["rows"][:4] + P["rows"][-2:] + P["advances"]["rows"][:2]):
                    d = get("/api/ux/party", c=c, side=side, id=r["id"])
                    self.assertAlmostEqual(abs(d["bal"]), r["bal"], delta=1, msg=r["name"])
                    if not d["advance"]:
                        if not d["bills_more"]: self.assertAlmostEqual(sum(b["open"] for b in d["bills"]), d["bal"], delta=2, msg=r["name"])
                        self.assertAlmostEqual(sum(d["buckets"].values()), d["bal"], delta=2, msg=r["name"])
                    self.assertEqual(len(d["months"]), 12)
if __name__ == "__main__":
    unittest.main(verbosity=1)
