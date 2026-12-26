"""Health, admin and install auth, scrubbing logger, and the cloud stays separate from the PC app."""
import logging
import os
import re

import pytest
from fastapi.testclient import TestClient

from aifyn_cloud.auth import issue_install
from aifyn_cloud.logs import get_logger, scrub
from aifyn_cloud.main import create_app
from aifyn_cloud.store import MemoryStore

CLOUD = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def client():
    store = MemoryStore()
    c = TestClient(create_app(store))
    c.store = store
    return c


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "service": "aifyn-cloud", "version": "0.1.0", "store": "memory"}
    assert client.get("/docs").status_code == 404 and client.get("/openapi.json").status_code == 404


def test_admin_auth(client, monkeypatch):
    monkeypatch.delenv("AIFYN_ADMIN_TOKEN", raising=False)
    assert client.get("/api/admin/ping").status_code == 503                   # not configured: refused
    monkeypatch.setenv("AIFYN_ADMIN_TOKEN", "admin-secret-for-tests")
    assert client.get("/api/admin/ping").status_code == 401
    assert client.get("/api/admin/ping", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/api/admin/ping", headers={"Authorization": "Bearer admin-secret-for-tests"}).json()["ok"]


def test_install_auth(client):
    iid, secret = issue_install(client.store)
    rec = client.store.hgetall(f"install:{iid}")
    assert secret not in str(rec) and len(rec["secret_hash"]) == 64          # only the hash is kept
    ok = client.get("/api/install/ping", headers={"Authorization": f"Bearer {iid}.{secret}"})
    assert ok.status_code == 200 and ok.json()["install_id"] == iid
    for bad in (f"{iid}.wrong", f"in_nope.{secret}", secret, ""):
        assert client.get("/api/install/ping", headers={"Authorization": f"Bearer {bad}"}).status_code == 401
    client.store.hset(f"install:{iid}", {"disabled": "1"})
    assert client.get("/api/install/ping", headers={"Authorization": f"Bearer {iid}.{secret}"}).status_code == 401


def test_scrub():
    s = scrub("Bearer abc.def token=xyz123 call +91 98765 43210 mail a.b@example.com "
              "https://api.telegram.org/bot123456789:AAbbccddeeffgghhiijjkkllmm/sendMessage")
    for bad in ("abc.def", "xyz123", "98765", "a.b@example.com", "AAbbccdd"):
        assert bad not in s


def test_request_log_has_no_body_or_query(client, caplog):
    log = get_logger("aifyn.cloud")
    log.propagate = True
    try:
        with caplog.at_level(logging.INFO, logger="aifyn.cloud"):
            client.post("/api/health?phone=9876543210&token=sekrit", content=b'{"text": "Sales 1234567 Acme"}')
            client.get("/api/install/ping?chat=9876543210")
    finally:
        log.propagate = False
    text = caplog.text
    assert "/api/install/ping" in text
    for bad in ("9876543210", "sekrit", "Acme", "1234567"):
        assert bad not in text


def test_cloud_does_not_import_the_pc_app():
    rx = re.compile(r"^\s*(from|import)\s+(app|web_\w+|warehouse|analytics|qa3|telegram_bot|ops)\b", re.M)
    for root, dirs, files in os.walk(CLOUD):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".pytest_cache")]
        for f in files:
            if f.endswith(".py"):
                src = open(os.path.join(root, f), encoding="utf-8").read()
                assert not rx.search(src), f
                if f != "test_app.py":                    # no path into the PC app folder either
                    assert not re.search(r"[\"']app[\"']|\.\./app\b", src), f


def test_vercel_config():
    import json
    v = json.load(open(os.path.join(CLOUD, "vercel.json")))
    assert v["regions"] == ["bom1"]
    assert os.path.exists(os.path.join(CLOUD, "api", "index.py"))
