"""P4-6: most-asked ranking (cloud store + admin endpoint/page) and tools/promote_questions.py on a fake store."""
import json
import os
import sys

from fastapi.testclient import TestClient

from aifyn_cloud import ai
from aifyn_cloud.main import create_app
from aifyn_cloud.store import MemoryStore

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tools"))
import promote_questions as PQ  # noqa: E402


def seed(store, masked, count, last, sql="SELECT 1", expl="Works it out."):
    h = masked.replace(" ", "_")
    store.hset(f"ai:q:{h}", {"masked": masked, "views_version": 1, "sql": sql, "params": "[]",
                             "explanation": expl, "count": count, "first": 1, "last": last})
    store.sadd("ai:questions", h)


def fake_store():
    s = MemoryStore()
    seed(s, "who owes us more than AMOUNT_1 for over sixty days", 9, 100)
    seed(s, "kisko paise dene hain", 12, 50, sql="", expl="")
    seed(s, "sales of ITEM_1 to PARTY_1 in DATE_1", 9, 200)
    seed(s, "rare question", 1, 300)
    return s


def test_ranking():
    rows = ai.top(fake_store(), 3)
    assert [r["masked"] for r in rows] == ["kisko paise dene hain", "sales of ITEM_1 to PARTY_1 in DATE_1",
                                           "who owes us more than AMOUNT_1 for over sixty days"]
    assert [r["count"] for r in rows] == [12, 9, 9]
    assert len(ai.top(fake_store(), 50)) == 4


def test_admin_endpoint_and_page(monkeypatch):
    monkeypatch.setenv("AIFYN_ADMIN_TOKEN", "admin-token-for-tests")
    c = TestClient(create_app(fake_store()))
    assert c.get("/api/admin/ai/questions").status_code == 401
    d = c.get("/api/admin/ai/questions?n=2", headers={"Authorization": "Bearer admin-token-for-tests"}).json()
    assert [q["count"] for q in d["questions"]] == [12, 9]
    page = c.get("/admin/ai")
    assert page.status_code == 200 and "Most-asked" in page.text and "kisko" not in page.text   # page holds no data


def test_tool_against_fake_store(capsys, tmp_path):
    text = PQ.main(["--top", "2"], store=fake_store())
    assert "kisko paise dene hain" in text and "(asked 12 times)" in text
    assert "sales of ITEM_1 to PARTY_1 in DATE_1" in text and "rare question" not in text
    assert "'sales of Plywood 18mm to Delta Traders in Oct 2026'" in text      # stub with placeholder names
    assert "def test_q02_sales_of_item_1_to_party_1_in_date_1(self):" in text
    assert "(the AI could not answer this)" in text
    compile("\n".join(l[4:] for l in text.split("```python")[1].split("```")[0].strip("\n").splitlines()), "stub", "exec")
    p = tmp_path / "q.json"
    p.write_text(json.dumps({"ok": True, "questions": ai.top(fake_store(), 50)}))
    assert PQ.main(["--top", "1", "--json", str(p)]).count("## ") == 1
