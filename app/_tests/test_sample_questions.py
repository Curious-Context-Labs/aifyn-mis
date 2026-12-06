# -*- coding: utf-8 -*-
"""Every question in the Ask bar's 'Ideas' catalogue (/api/sample_questions, v2api.SAMPLE_QUESTIONS) must get a
real answer from the Q&A: not empty, no error, not 'could not understand', not the generic help / snapshot
fallback, and with the intent the catalogue says. Asked the way the dashboard asks (with and without the
dashboard period), for Alpha, all companies, a two-company set and company 3 (stale books).
Run from app/ with the dashboard on 127.0.0.1:8766:  python _tests/test_sample_questions.py"""
import json, urllib.request, urllib.parse, unittest, datetime as dt, sys, collections, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import books
URL = books.url()                  # running dashboard, else a throw-away one on the test books (_tests/books.py)
ALPHA = str(books.cid("main", 11))
COS = [ALPHA, "all", f"{ALPHA},{books.cid('new_fy', 9)}", str(books.cid("stale", 3))]
def get(path, **q):
    with urllib.request.urlopen(URL + path + "?" + urllib.parse.urlencode(q), timeout=120) as r:
        return json.loads(r.read().decode())
BAD = ("could not understand", "something went wrong", "error")
def problem(r, intents):
    h = (r.get("headline") or "").strip()
    if r.get("error"): return "error: " + str(r["error"])[:80]
    if r.get("ok") is False: return "not ok: " + h[:80]
    if any(b in h.lower() for b in BAD): return "bad headline: " + h[:80]
    if len(h) < 15: return "empty headline"
    if r.get("intent") in ("help", "summary", None) and r.get("intent") not in intents: return f"generic fallback ({r.get('intent')})"
    if r.get("intent") not in intents: return f"wrong intent {r.get('intent')} (want {intents})"
    if not (r.get("rows") or r.get("value") is not None or r.get("tiles")): return "no figure or rows"
    return None

class SampleQuestions(unittest.TestCase):
    def test_every_catalogue_question_answers(self):
        t = books.today(); fy = dt.date(t.year if t.month >= 4 else t.year - 1, 4, 1)
        periods = [{}, {"from": fy.isoformat(), "to": t.isoformat(), "period": "fy"}, {"from": t.replace(day=1).isoformat(), "to": t.isoformat(), "period": "mtd"}]
        fails, per_cat, n = [], collections.Counter(), 0
        for c in COS:
            cat = get("/api/v2/sample_questions", c=c)   # what the dashboard reads
            self.assertGreaterEqual(cat["count"], 40, f"catalogue too small for {c}")
            for g in cat["groups"]:
                if c == ALPHA: per_cat[g["category"]] = len(g["questions"])
                for x in g["questions"]:
                    self.assertNotIn("{", x["q"], f"unfilled placeholder: {x['q']}")
                    for P in periods:
                        n += 1
                        p = problem(get("/api/ask", q=x["q"], c=c, **P), x["intents"])
                        if p: fails.append(f"c={c} {P.get('period', 'none')} | {g['category']} | {x['q']} -> {p}")
        print(f"\n{n} asks, {n - len(fails)} passed ({100 * (n - len(fails)) / n:.1f}%). Per category (Alpha): {dict(per_cat)}", file=sys.stderr)
        self.assertEqual(fails, [], "\n" + "\n".join(fails))

if __name__ == "__main__":
    unittest.main()
