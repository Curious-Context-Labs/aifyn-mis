"""P2-5 cloud side: admin creates a licence; a PC activates it and gets an install id, secret and a signed file."""
import base64
import datetime as dt
import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from aifyn_cloud.main import create_app
from aifyn_cloud.signing import b64d
from aifyn_cloud.store import MemoryStore

ADMIN = {"Authorization": "Bearer admin-token-for-tests"}
FP1, FP2 = "a" * 64, "b" * 64


class Today:
    d = dt.date(2026, 12, 7)

    def __call__(self):
        return self.d


@pytest.fixture
def env(monkeypatch):
    k = Ed25519PrivateKey.generate()
    priv = base64.b64encode(k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                            serialization.NoEncryption())).decode()
    monkeypatch.setenv("AIFYN_LICENCE_SIGNING_KEY", priv)
    monkeypatch.setenv("AIFYN_ADMIN_TOKEN", "admin-token-for-tests")
    today = Today()
    store = MemoryStore()
    c = TestClient(create_app(store, today=today))
    c.store, c.pub, c.today = store, k.public_key(), today
    return c


def new_licence(c, seats=1, expires="2027-03-31"):
    r = c.post("/api/admin/licences", json={"client_label": "Acme Trading", "seats": seats, "companies": 3,
                                            "expires": expires}, headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()["licence_key"]


def test_create_requires_admin(env):
    assert env.post("/api/admin/licences", json={"client_label": "x", "expires": "2027-01-01"}).status_code == 401
    key = new_licence(env)
    assert key.startswith("AIFYN-") and key not in json.dumps(env.store._d, default=str)   # only the hash is kept
    lst = env.get("/api/admin/licences", headers=ADMIN).json()["licences"]
    assert lst[0]["client_label"] == "Acme Trading" and lst[0]["activations"] == 0


def test_activate_and_verify(env):
    key = new_licence(env)
    r = env.post("/api/licence/activate", json={"key": key.lower(), "fingerprint": FP1})
    assert r.status_code == 200, r.text
    d = r.json()
    doc = d["licence"]
    raw = b64d(doc["payload"])
    env.pub.verify(b64d(doc["sig"]), raw)                       # raises if the signature is bad
    p = json.loads(raw)
    assert p["kind"] == "aifyn-licence" and p["fingerprint"] == FP1 and p["expires"] == "2027-03-31"
    assert p["install_id"] == d["install_id"] and p["issued_at"] == "2026-12-07"
    # the install secret works for refresh; a later day gives a fresh issued_at
    env.today.d = dt.date(2027, 1, 20)
    auth = {"Authorization": f"Bearer {d['install_id']}.{d['install_secret']}"}
    r2 = env.post("/api/licence/refresh", headers=auth)
    assert r2.status_code == 200
    assert json.loads(b64d(r2.json()["licence"]["payload"]))["issued_at"] == "2027-01-20"
    assert env.post("/api/licence/refresh", headers={"Authorization": "Bearer in_x.y"}).status_code == 401


def test_seats_expiry_revoke_and_bad_keys(env):
    key = new_licence(env, seats=1)
    assert env.post("/api/licence/activate", json={"key": key, "fingerprint": FP1}).status_code == 200
    assert env.post("/api/licence/activate", json={"key": key, "fingerprint": FP1}).status_code == 200   # same PC again
    assert env.post("/api/licence/activate", json={"key": key, "fingerprint": FP2}).status_code == 403   # seat used
    assert env.post("/api/licence/activate", json={"key": "AIFYN-AAAA-BBBB-CCCC-DDDD", "fingerprint": FP1}).status_code == 404
    assert env.post("/api/licence/activate", json={"key": "hello", "fingerprint": FP1}).status_code == 400
    assert env.post("/api/licence/activate", json={"key": key, "fingerprint": "Acme"}).status_code == 422
    old = new_licence(env, expires="2026-12-01")
    r = env.post("/api/licence/activate", json={"key": old, "fingerprint": FP1})
    assert r.status_code == 403 and "ended" in r.json()["detail"]
    lid = env.get("/api/admin/licences", headers=ADMIN).json()["licences"]
    target = [x for x in lid if x["activations"] == 1][0]["licence_id"]
    assert env.post(f"/api/admin/licences/{target}/revoke", headers=ADMIN).json()["ok"]
    assert env.post("/api/licence/activate", json={"key": key, "fingerprint": FP1}).status_code == 403


def test_no_signing_key(env, monkeypatch):
    key = new_licence(env)
    monkeypatch.delenv("AIFYN_LICENCE_SIGNING_KEY")
    assert env.post("/api/licence/activate", json={"key": key, "fingerprint": FP1}).status_code == 503
    assert env.store.smembers("installs") == set()            # nothing created
