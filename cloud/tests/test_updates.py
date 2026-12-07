"""P2-7 cloud side: the admin publishes a signed manifest per channel; PCs get it only when it is newer."""
import base64
import json

import pytest
from fastapi.testclient import TestClient

from aifyn_cloud.main import create_app
from aifyn_cloud.store import MemoryStore

ADMIN = {"Authorization": "Bearer admin-token-for-tests"}


def manifest(version, channel="stable", kind="aifyn-update"):
    raw = json.dumps({"kind": kind, "version": version, "sha256": "0" * 64, "channel": channel}).encode()
    return {"v": 1, "payload": base64.urlsafe_b64encode(raw).decode().rstrip("="), "sig": "x"}


@pytest.fixture
def c(monkeypatch):
    monkeypatch.setenv("AIFYN_ADMIN_TOKEN", "admin-token-for-tests")
    return TestClient(create_app(MemoryStore()))


def test_publish_and_check(c):
    assert c.get("/api/update/check?version=0.1.0&channel=stable").json()["manifest"] is None
    body = {"manifest": manifest("0.2.0"), "url": "https://blob.example/aifyn-mis-0.2.0.zip"}
    assert c.post("/api/admin/update/publish", json=body).status_code == 401
    assert c.post("/api/admin/update/publish", json=body, headers=ADMIN).json()["version"] == "0.2.0"
    r = c.get("/api/update/check?version=0.1.0&channel=stable").json()
    assert r["version"] == "0.2.0" and r["url"].endswith(".zip") and r["manifest"] == body["manifest"]
    assert c.get("/api/update/check?version=0.2.0&channel=stable").json()["manifest"] is None
    assert c.get("/api/update/check?version=0.1.0&channel=pilot").json()["manifest"] is None


def test_refuses_bad_input(c):
    for m, url in ((manifest("0.2.0", kind="aifyn-licence"), "https://x/y.zip"), (manifest("0.2.0", "beta"), "https://x/y.zip"),
                   ({"payload": "!!"}, "https://x/y.zip"), (manifest("0.2.0"), "http://x/y.zip")):
        assert c.post("/api/admin/update/publish", json={"manifest": m, "url": url}, headers=ADMIN).status_code == 422
    assert c.get("/api/update/check?version=abc&channel=stable").status_code == 422
    assert c.get("/api/update/check?version=0.1&channel=nightly").status_code == 422
