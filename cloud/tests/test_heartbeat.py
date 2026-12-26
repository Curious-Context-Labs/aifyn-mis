"""P2-6 cloud side: heartbeats are allow-listed, stored (latest + 30 days) and listed for the admin."""
import pytest
from fastapi.testclient import TestClient

from aifyn_cloud.auth import issue_install
from aifyn_cloud.main import create_app
from aifyn_cloud.store import MemoryStore

ADMIN = {"Authorization": "Bearer admin-token-for-tests"}


class Clock:
    t = 1_800_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("AIFYN_ADMIN_TOKEN", "admin-token-for-tests")
    store, clock = MemoryStore(clock=lambda: Clock.t), Clock()
    c = TestClient(create_app(store, clock=clock))
    iid, sec = issue_install(store)
    c.store, c.clock, c.iid, c.hdr = store, clock, iid, {"Authorization": f"Bearer {iid}.{sec}"}
    return c


def body(iid, **over):
    b = {"install_id": iid, "app_version": "3-1122-night", "os": "Windows 11", "uptime_s": 3600, "books_count": 2,
         "books": [{"n": 1, "source": "tally", "last_sync": "2026-12-07T10:00:00", "state": "ok"},
                   {"n": 2, "source": "tally", "last_sync": None, "state": "never"}],
         "errors": {"outbound_telegram": 2}, "update_channel": "stable"}
    b.update(over)
    return b


def test_store_and_list(env):
    assert env.post("/api/heartbeat", json=body(env.iid)).status_code == 401          # install auth needed
    r = env.post("/api/heartbeat", json=body(env.iid), headers=env.hdr)
    assert r.status_code == 200, r.text
    lst = env.get("/api/admin/installs", headers=ADMIN).json()["installs"]
    me = [i for i in lst if i["install_id"] == env.iid][0]
    assert me["version"] == "3-1122-night" and me["books"] == 2 and me["sync_health"] == "attention"
    assert me["errors"] == {"outbound_telegram": 2} and me["hours_since"] == 0
    assert env.get("/api/admin/installs").status_code == 401
    assert "AiFyn installs" in env.get("/admin").text                                   # page holds no data


def test_allow_list_refuses_extra_or_odd_values(env):
    bad = [body(env.iid, company="Acme Trading"),                                        # unknown key
           body(env.iid, books=[{"n": 1, "state": "ok", "name": "Acme Trading"}]),       # unknown book key
           body(env.iid, os="Windows +91 98765 43210 <b>"),                              # odd characters
           body(env.iid, books=[{"n": 1, "state": "ok", "last_sync": "Acme"}]),
           body(env.iid, errors={"Acme Trading Pvt": 1}),
           body(env.iid, update_channel="beta"),
           body("in_0000")]                                                              # another install's id
    for b in bad:
        assert env.post("/api/heartbeat", json=b, headers=env.hdr).status_code in (403, 422), b


def test_history_thirty_days(env):
    for i in range(10):
        env.post("/api/heartbeat", json=body(env.iid, uptime_s=i), headers=env.hdr)
        Clock.t += 6 * 3600
    hist = env.get(f"/api/admin/installs/{env.iid}/history", headers=ADMIN).json()["history"]
    assert [h["uptime_s"] for h in hist] == list(range(10))
    Clock.t += 31 * 86400                                                               # a month later
    env.post("/api/heartbeat", json=body(env.iid, uptime_s=99), headers=env.hdr)
    hist = env.get(f"/api/admin/installs/{env.iid}/history", headers=ADMIN).json()["history"]
    assert [h["uptime_s"] for h in hist] == [99]                                         # older ones dropped
    me = [i for i in env.get("/api/admin/installs", headers=ADMIN).json()["installs"] if i["install_id"] == env.iid][0]
    assert me["last_seen"]
