# -*- coding: utf-8 -*-
"""Turns the most-asked AI questions into a checklist of new rules for qa3 (WORKPLAN P4-6).

    python tools/promote_questions.py --top 10 --url https://<cloud address>     (env AIFYN_ADMIN_TOKEN)
    python tools/promote_questions.py --top 10 --json questions.json             (a saved /api/admin/ai/questions)

Prints Markdown: for each question its count, the masked text, the cached SQL and the AI's explanation (what the
new rule should work out), and a sample-question test stub to paste into app/_tests/ once the rule exists. The
questions are masked (PARTY_1, AMOUNT_1 ...); the stub fills them with placeholder names from the synthetic books.
Run it on the owner's machine, never on a client PC."""
import argparse
import json
import os
import re
import sys
import urllib.request

SAMPLE = {"PARTY": "Delta Traders", "LEDGER": "Rent", "ITEM": "Plywood 18mm", "COMPANY": "Acme Trading",
          "PERSON": "Owner Person", "AMOUNT": "1 lakh", "DATE": "Oct 2026"}


def sample_question(masked):
    return re.sub(r"\b(COMPANY|PARTY|LEDGER|ITEM|PERSON|AMOUNT|DATE)_\d+\b", lambda m: SAMPLE[m.group(1)], masked)


def rank(rows, n):
    """Most asked first; ties by most recent, then text. Questions the AI could not answer are kept (rules wanted)."""
    rows = sorted(rows, key=lambda x: (-int(x.get("count") or 0), -int(x.get("last") or 0), x.get("masked", "")))
    return rows[:n]


def slug(text, i):
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:50]
    return f"q{i:02d}_{s or 'question'}"


def checklist(rows, n=10):
    out = [f"# New qa3 rules to write ({min(n, len(rows))} most-asked AI questions)", ""]
    for i, q in enumerate(rank(rows, n), 1):
        sq = sample_question(q.get("masked", ""))
        out += [f"## {i}. \"{q.get('masked', '')}\" (asked {q.get('count', 0)} times)", "",
                f"- [ ] Rule in `app/qa3.py` that answers: {q.get('explanation') or '(the AI could not answer this)'}",
                f"- [ ] Sample question added to the tests: `{sq}`", "",
                "Cached SQL (what the AI worked out):", "", "```sql", q.get("sql") or "-- none", "```", "",
                "Test stub:", "", "```python",
                f"    def test_{slug(q.get('masked', ''), i)}(self):",
                f"        r = qa3.answer({sq!r}, self.an, [self.main], self.today, {{}})",
                "        self.assertTrue(r.get(\"ok\"), r)",
                "        self.assertNotEqual(r.get(\"intent\"), \"ai\")     # answered by the rules, not the AI",
                "        # TODO: check the figure against the engine", "```", ""]
    return "\n".join(out)


def rows_from_store(store, n=500):
    """Rows straight from a cloud store (tests use the in-memory one)."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cloud"))
    from aifyn_cloud.ai import top
    return top(store, n)


def rows_from_url(base, token):
    req = urllib.request.Request(base.rstrip("/") + "/api/admin/ai/questions?n=500",
                                 headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))["questions"]


def main(argv=None, store=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--url", help="AiFyn cloud address (admin token in env AIFYN_ADMIN_TOKEN)")
    ap.add_argument("--json", help="a saved /api/admin/ai/questions response")
    a = ap.parse_args(argv)
    if store is not None:
        rows = rows_from_store(store)
    elif a.json:
        with open(a.json, encoding="utf-8") as f:
            d = json.load(f)
        rows = d["questions"] if isinstance(d, dict) else d
    elif a.url:
        tok = os.environ.get("AIFYN_ADMIN_TOKEN")
        if not tok:
            ap.error("set env AIFYN_ADMIN_TOKEN")
        rows = rows_from_url(a.url, tok)
    else:
        ap.error("give --url or --json")
    text = checklist(rows, a.top)
    print(text)
    return text


if __name__ == "__main__":
    main()
