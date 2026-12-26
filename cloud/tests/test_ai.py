"""P4-4 cloud side: masked question -> SQL. Cache hit avoids the AI call, counts go up, unmasked input is refused,
the daily rate limit holds, nothing but the masked text, count and SQL is kept."""
import json

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from aifyn_cloud import ai
from aifyn_cloud.auth import issue_install
from aifyn_cloud.main import create_app
from aifyn_cloud.store import MemoryStore
from fakes import FakeAnthropic

ADMIN = {"Authorization": "Bearer admin-token-for-tests"}
VIEWS = {"version": 1, "views": [{"name": "v_sales", "description": "Sales per voucher",
                                  "columns": [{"name": "ymd", "description": "date"},
                                              {"name": "amount", "description": "sales value"}]}]}


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("AIFYN_ADMIN_TOKEN", "admin-token-for-tests")
    monkeypatch.delenv("AIFYN_AI_DAILY_LIMIT", raising=False)
    store, fake = MemoryStore(), FakeAnthropic()
    c = TestClient(create_app(store, ai_client=fake))
    iid, sec = issue_install(store)
    c.store, c.fake, c.iid, c.hdr = store, fake, iid, {"Authorization": f"Bearer {iid}.{sec}"}
    return c


def ask(env, q, **kw):
    return env.post("/api/ai/query", json={"question": q, "views": VIEWS}, headers=kw.get("headers", env.hdr))


def test_needs_install_auth(env):
    assert env.post("/api/ai/query", json={"question": "sales in DATE_1", "views": VIEWS}).status_code == 401


def test_cache_hit_avoids_ai_and_counts(env):
    r = ask(env, "Sales in DATE_1?")
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["cached"] is False and j["sql"].startswith("SELECT") and j["params"] == ["DATE_1_FROM", "DATE_1_TO"]
    assert len(env.fake.calls) == 1
    call = env.fake.calls[0]
    assert call["model"] == "claude-sonnet-5-5"
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert "v_sales" in call["system"] and call["messages"] == [{"role": "user", "content": "sales in DATE_1"}]
    for q in ("sales in DATE_1", "  SALES   in DATE_1 ?", "Sales in DATE_1."):
        j2 = ask(env, q).json()
        assert j2["cached"] is True and j2["sql"] == j["sql"]
    assert len(env.fake.calls) == 1
    top = env.get("/api/admin/ai/questions", headers=ADMIN).json()["questions"]
    assert top[0]["masked"] == "sales in DATE_1" and top[0]["count"] == 4
    assert env.get("/api/admin/ai/questions").status_code == 401


def test_views_version_is_part_of_the_key(env):
    ask(env, "sales in DATE_1")
    v2 = dict(VIEWS, version=2)
    r = env.post("/api/ai/query", json={"question": "sales in DATE_1", "views": v2}, headers=env.hdr)
    assert r.json()["cached"] is False and len(env.fake.calls) == 2


def test_unmasked_refused_and_nothing_kept(env):
    for q in ("Sales in Nov 2026", "Who owes more than 100000", "bills of PARTY_1 above 5 lakh", "top 10 customers"):
        assert ask(env, q).status_code == 400, q
    assert env.fake.calls == []
    assert env.store.smembers("ai:questions") == set()
    assert ask(env, "top ten customers by AMOUNT_1 in DATE_12").status_code == 200


def test_stored_record_has_only_masked_text_count_sql(env):
    ask(env, "How much does PARTY_1 owe us?")
    (h,) = env.store.smembers("ai:questions")
    rec = env.store.hgetall(f"ai:q:{h}")
    assert set(rec) == {"masked", "views_version", "sql", "params", "explanation", "count", "first", "last"}
    assert rec["masked"] == "how much does PARTY_1 owe us"


def test_rate_limit(env, monkeypatch):
    monkeypatch.setenv("AIFYN_AI_DAILY_LIMIT", "3")
    codes = [ask(env, f"sales in DATE_{i}").status_code for i in range(1, 6)]
    assert codes == [200, 200, 200, 429, 429]
    iid2, sec2 = issue_install(env.store)
    assert ask(env, "sales in DATE_1", headers={"Authorization": f"Bearer {iid2}.{sec2}"}).status_code == 200


def test_not_configured_and_bad_answers(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    store = MemoryStore()
    c = TestClient(create_app(store))
    iid, sec = issue_install(store)
    hdr = {"Authorization": f"Bearer {iid}.{sec}"}
    assert c.post("/api/ai/query", json={"question": "sales in DATE_1", "views": VIEWS}, headers=hdr).status_code == 503
    assert c.post("/api/ai/query", json={"question": "sales", "views": {}}, headers=hdr).status_code == 400
    fake = FakeAnthropic(answer={"sql": "DELETE FROM entries", "params": [], "explanation": "x"})
    assert ai.ask_ai(fake, "q", VIEWS)["sql"] == ""
    fake = FakeAnthropic(stop_reason="refusal")
    assert ai.ask_ai(fake, "q", VIEWS)["sql"] == ""


def test_openai_compatible_provider(monkeypatch):
    seen = []

    def reply(req):
        seen.append(req)
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(
            {"sql": "SELECT SUM(amount) FROM v_sales", "params": [], "explanation": "Adds up sales."})}}]})
    c = ai.OpenAICompatible("https://api.example.test/v1/", "k", "some-model", transport=httpx.MockTransport(reply))
    assert ai.ask_ai(c, "sales", VIEWS)["sql"] == "SELECT SUM(amount) FROM v_sales"
    body = json.loads(seen[0].content)
    assert str(seen[0].url) == "https://api.example.test/v1/chat/completions" and seen[0].headers["authorization"] == "Bearer k"
    assert body["model"] == "some-model" and "v_sales" in body["messages"][0]["content"]
    assert body["messages"][1] == {"role": "user", "content": "sales"}
    for bad in (httpx.Response(401, json={"error": "no"}), httpx.Response(200, json={}),
                httpx.Response(200, json={"choices": [{"message": {"content": "[1]"}}]})):
        c = ai.OpenAICompatible("https://api.example.test/v1", "k", "m", transport=httpx.MockTransport(lambda r, b=bad: b))
        with pytest.raises(HTTPException) as e:
            ai.ask_ai(c, "sales", VIEWS)
        assert e.value.status_code == 502


def test_provider_choice(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "AIFYN_AI_BASE_URL", "AIFYN_AI_KEY", "AIFYN_AI_MODEL"):
        monkeypatch.delenv(k, raising=False)
    assert ai.ai_client() is None
    monkeypatch.setenv("AIFYN_AI_BASE_URL", "https://api.example.test/v1")
    monkeypatch.setenv("AIFYN_AI_KEY", "k")
    assert ai.ai_client() is None                        # no model named: not configured
    monkeypatch.setenv("AIFYN_AI_MODEL", "m")
    assert isinstance(ai.ai_client(), ai.OpenAICompatible)


def test_normalise():
    assert ai.normalise("  Kitna   PAISA aana hai PARTY_1 se?? ") == "kitna paisa aana hai PARTY_1 se"
