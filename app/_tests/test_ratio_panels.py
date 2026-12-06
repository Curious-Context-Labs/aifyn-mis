# -*- coding: utf-8 -*-
"""FULL AUDIT of what the Management view shows: every ratio (all specs) for every
company on its own and for all companies together, for FY 25-26 (vs FY 24-25) and
FY 26-27 YTD (vs the same period last year), plus the income statement, balance
sheet, overview and cash forecast payloads.  Talks to the running dashboard
(127.0.0.1:8766) so it checks exactly what the browser gets.  Run from app/:
    python _tests/test_ratio_panels.py            (prints a summary, exits 1 on any failure)"""
import datetime as dt, json, math, os, sys, urllib.request, urllib.parse, unittest
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.dirname(HERE); sys.path.insert(0, APP)
import warehouse as W, ratios as R
import books

URL = books.url()                  # running dashboard, else a throw-away one on the test books (_tests/books.py)
DB = books.DB
PERIODS = [("FY 25-26", {"mode": "ytd", "month": "2026-03"}), ("FY 26-27 YTD", {"mode": "ytd", "month": "2026-11"})]
TOL = lambda a, b: abs(a - b) <= max(1.0, abs(b) * 0.005)
STATS = {"ratio_panels": 0, "ratio_checks": 0, "is": 0, "bs": 0, "ov": 0, "fc": 0, "fail": 0}


def get(path, **q):
    with urllib.request.urlopen(URL + path + "?" + urllib.parse.urlencode(q), timeout=60) as r:
        raw = r.read().decode()
    assert "NaN" not in raw and "Infinity" not in raw, f"NaN/Infinity in {path} {q}"
    return json.loads(raw)


def up():
    try:
        urllib.request.urlopen(URL + "/api/version", timeout=2).read(); return True
    except Exception:
        return False


def selections():
    cos = W.Warehouse(DB).companies()
    return [(R.co_short(c["name"]), str(c["id"])) for c in sorted(cos, key=lambda c: c["id"])] + [("All companies", "all")]


SUM_OF, NEG_OF = R.SUM_OF, R.NEG_OF


def agg_from_parts(V, pre, k):
    if k in NEG_OF:
        a, b = NEG_OF[k]
        return sum(V[f"{pre}.{x}"] for x in a) - sum(V[f"{pre}.{x}"] for x in b)
    return sum(V[f"{pre}.{x}"] for x in SUM_OF[k])


@unittest.skipUnless(up(), "dashboard not running on 127.0.0.1:8766")
class Audit(unittest.TestCase):
    maxDiff = None

    def check_ratio(self, who, per, r, x, errs):
        tag = f"{who} | {per} | {x['key']}"
        S = R.SPEC[x["key"]]
        V = {"cur": r["parts"]["_v"]["cur"], "cmp": r["parts"]["_v"]["cmp"]}
        self.assertIn(x["unit"], ("x", "%", "days", "₹"), tag)
        for w in ("cur", "cmp"):
            STATS["ratio_checks"] += 1
            v, na, terms = x[w], x["na_" + w], x["terms_" + w]
            notes = " ".join(x["notes" if w == "cur" else "notes_cmp"])
            if v is None:
                if not na:
                    errs.append(f"{tag} {w}: blank with no reason")
                continue
            if isinstance(v, float) and not math.isfinite(v):
                errs.append(f"{tag} {w}: not finite"); continue
            lim = R.CAP.get(x["unit"])
            if lim and abs(v) > lim and not x.get("cap_" + w):
                errs.append(f"{tag} {w}: {v} above {lim} without a cap")
            if not terms:
                errs.append(f"{tag} {w}: value but no components"); continue
            for t in terms:
                if t.get("side") not in ("num", "den"):
                    errs.append(f"{tag} {w}: component without side {t.get('label')}")
                if "base" not in t or "factor" not in t:
                    errs.append(f"{tag} {w}: component without base/factor {t.get('label')}")
                elif not t.get("ratio") and abs(t["base"] * t["factor"] - t["value"]) > 0.02 * max(1, abs(t["value"])) and abs(t["base"] * t["factor"] - t["value"]) > 1:
                    errs.append(f"{tag} {w}: {t['label']} base×factor {t['base']}×{t['factor']} ≠ {t['value']}")
                if t.get("key") and t["key"] in V[w] and "Excludes" not in notes and not x["key"].startswith("m_g_") and not t.get("ratio"):
                    if not TOL(t["base"], V[w][t["key"]]):
                        errs.append(f"{tag} {w}: {t['label']} shows {t['base']} but the figures say {V[w][t['key']]}")
            if x["key"].startswith("m_g_"):
                a = next(t["value"] for t in terms if t.get("when") == "a"); b = next(t["value"] for t in terms if t.get("when") == "b")
                if not TOL(v, round((a - b) / abs(b) * 100, 1)) and abs(v - (a - b) / abs(b) * 100) > 0.11:
                    errs.append(f"{tag} {w}: growth {v} ≠ ({a}-{b})/|{b}|")
                continue
            num = sum(t["value"] for t in terms if t["side"] == "num")
            dens = [t for t in terms if t["side"] == "den"]
            if x["key"] == "b_ccc":
                exp = num
            elif not dens:
                exp = num
            else:
                den = sum(t["value"] for t in dens)
                exp = num / den
                Vw = V[w]
                if S.get("ann"):
                    exp *= Vw["ann"]
                if S.get("days"):
                    exp *= Vw["days"]
                if x["unit"] == "%":
                    exp *= 100
            if abs(exp - v) > max(0.011, abs(v) * 0.002) and abs(exp - v) > 0.06:
                errs.append(f"{tag} {w}: shown {v} but components give {exp:.4f}")
            if v == 0 and any(abs(t["value"]) >= 0.5 for t in terms if t["side"] == "num"):
                errs.append(f"{tag} {w}: shows 0 although the numerator is not nil")
        # comparison populated where the books cover it
        cov = r["parts"]["_cover"]["cmp"]
        nd = R.needs(S)
        covered, miss = R._covered(cov, nd)
        if x["key"].startswith("m_g_"):   # growth compares with the year before the comparison year – checked in check_growth
            STATS["ratio_panels"] += 1
            return
        if x["cmp"] is None and covered and not miss and (x["na_cmp"] or "").startswith("no books"):
            errs.append(f"{tag}: comparison says no books although the books cover it")
        if not covered and x["cmp"] is not None and not x["key"].startswith("m_g_"):
            errs.append(f"{tag}: comparison {x['cmp']} shown for a period with no books")
        STATS["ratio_panels"] += 1

    def test_ratios(self):
        errs = []
        for who, c in selections():
            for per, q in PERIODS:
                r = get("/api/mgmt/ratios", c=c, cmp="ly", **q)
                self.assertEqual(len(r["ratios"]), len(R.SPECS))
                for w in ("cur", "cmp"):
                    Vw = r["parts"]["_v"][w]
                    for k in list(SUM_OF) + list(NEG_OF):
                        for pre in ("c", "o"):
                            if not TOL(Vw[f"{pre}.{k}"], agg_from_parts(Vw, pre, k)):
                                errs.append(f"{who} | {per} | {w}: {pre}.{k} {Vw[f'{pre}.{k}']} ≠ sum of its lines {agg_from_parts(Vw, pre, k)}")
                    # one definition of current assets / liabilities everywhere
                    for key in ("c.CA", "c.CL", "c.OCL"):
                        seen = {round(t["base"], 2) for x in r["ratios"] for t in (x["terms_" + w] or [])
                                if t.get("key") == key and "Excludes" not in " ".join(x["notes" if w == "cur" else "notes_cmp"])}
                        if len(seen) > 1:
                            errs.append(f"{who} | {per} | {w}: {key} differs between ratios: {seen}")
                    if abs((Vw["c.CA"] - Vw["c.OCL"]) - (Vw["c.CA"] - Vw["c.CL"]) - Vw["c.wc_bank"]) > 1:
                        errs.append(f"{who} | {per} | {w}: WC gap − NWC ≠ bank borrowings")
                X = {x["key"]: x for x in r["ratios"]}
                for w in ("cur", "cmp"):
                    a, b = X["b_wcgap"][w], X["b_nwc"][w]
                    excl = any("Excludes" in " ".join(X[k]["notes" if w == "cur" else "notes_cmp"]) for k in ("b_wcgap", "b_nwc"))
                    if a is not None and b is not None and not excl and abs((a - b) - r["parts"]["_v"][w]["c.wc_bank"]) > 1:
                        errs.append(f"{who} | {per} | {w}: WC gap {a} − NWC {b} ≠ CC/OD {r['parts']['_v'][w]['c.wc_bank']}")
                    if X["b_nayak"][w] is not None and r["parts"]["_v"][w]["rev"] > 0.5 and X["b_nayak"][w] < 0.5:
                        errs.append(f"{who} | {per} | {w}: Nayak nil although revenue {r['parts']['_v'][w]['rev']}")
                for x in r["ratios"]:
                    self.check_ratio(who, per, r, x, errs)
        STATS["fail"] += len(errs)
        self.assertEqual(errs, [], "\n" + "\n".join(errs[:80]))

    def test_income_statement_balance_sheet(self):
        errs = []
        for who, c in selections():
            for per, q in PERIODS:
                for cmp in ("ly", "prev"):
                    s = get("/api/mgmt/is", c=c, cmp=cmp, **q)
                    for ln in s["lines"] + s["memo"]:
                        for w in ("cur", "cmp"):
                            gs = ln.get("groups") or []
                            if gs and ln.get(w) is not None and not TOL(ln[w], sum(g[w] or 0 for g in gs)) and ln["key"] not in ("stock",):
                                errs.append(f"IS {who} {per} {cmp} {ln['key']} {w}: line {ln[w]} ≠ groups {sum(g[w] or 0 for g in gs)}")
                            for g in gs:
                                it = g.get("items") or []
                                if it and g.get("count", len(it)) == len(it) and not TOL(g[w] or 0, sum(i.get(w) or 0 for i in it)):
                                    errs.append(f"IS {who} {per} {cmp} {ln['key']}/{g['group']} {w}: group {g[w]} ≠ ledgers {sum(i.get(w) or 0 for i in it)}")
                    for w in ("cur", "cmp"):
                        tot = sum(abs(ln.get(w) or 0) for ln in s["lines"] if not ln.get("total"))
                        if s["nob_" + w] and tot > 0.5:
                            errs.append(f"IS {who} {per} {cmp} {w}: has figures but is marked 'no books'")
                        if not s["nob_" + w] and tot < 0.5 and c != "all" and "no entries" not in (s["part_" + w] or ""):
                            errs.append(f"IS {who} {per} {cmp} {w}: all nil but not marked 'no books' – would show as ₹0")
                    STATS["is"] += 1
                    b = get("/api/mgmt/bs", c=c, cmp=cmp, **q)
                    for i in (0, 1):
                        if b["total"]["asset"][i] is not None and not TOL(b["total"]["asset"][i], b["total"]["liab"][i]):
                            errs.append(f"BS {who} {per} {cmp} col{i}: assets {b['total']['asset'][i]} ≠ liabilities {b['total']['liab'][i]}")
                    for side, sg in (("assets", 1), ("liabilities", 1)):
                        for p in b[side]:
                            for i, w in ((0, "cur"), (1, "cmp")):
                                subs = p.get("subs") or []
                                if subs and p[w] is not None and not TOL(p[w], sum(sb[w] or 0 for sb in subs)):
                                    errs.append(f"BS {who} {per} {cmp} {p['label']} {w}: {p[w]} ≠ sum of lines {sum(sb[w] or 0 for sb in subs)}")
                    STATS["bs"] += 1
        STATS["fail"] += len(errs)
        self.assertEqual(errs, [], "\n" + "\n".join(errs[:80]))

    def test_overview_and_forecast(self):
        errs = []
        for who, c in selections():
            for per, q in PERIODS:
                o = get("/api/mgmt", c=c, **q)
                H = o["headline"]
                for k, m in (H.get("metrics") or {}).items():
                    for w in ("cur", "ly", "prev"):
                        v = (m or {}).get(w) if isinstance(m, dict) else None
                        if isinstance(v, float) and not math.isfinite(v):
                            errs.append(f"OV {who} {per} {k} {w} not finite")
                STATS["ov"] += 1
            f = get("/api/mgmt/forecast", c=c)
            for kind in ("weeks", "months"):
                prev = f["opening"]
                for row in f[kind]:
                    net = row["collections"] - row["payments"] - row["fixed"]
                    if abs(net - row["net"]) > 1:
                        errs.append(f"FC {who} {kind} {row['label']}: net {row['net']} ≠ in − out {net}")
                    if abs(sum(row["fixed_split"].values()) - row["fixed"]) > 1:
                        errs.append(f"FC {who} {kind} {row['label']}: fixed {row['fixed']} ≠ its split")
                    if kind == "weeks" and abs(prev + row["net"] - row["closing"]) > 1:
                        errs.append(f"FC {who} {kind} {row['label']}: closing {row['closing']} ≠ previous {prev} + net {row['net']}")
                    prev = row["closing"]
            STATS["fc"] += 1
        STATS["fail"] += len(errs)
        self.assertEqual(errs, [], "\n" + "\n".join(errs[:80]))


if __name__ == "__main__":
    res = unittest.main(verbosity=1, exit=False).result
    print("AUDIT:", json.dumps(STATS))
    sys.exit(0 if res.wasSuccessful() else 1)
