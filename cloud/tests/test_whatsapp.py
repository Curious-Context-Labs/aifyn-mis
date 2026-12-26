"""P3-4: WhatsApp through the relay with a fake Graph API: verify handshake, signature check, JOIN link, in/out,
template outside the 24-hour window, numbers kept only as hashes."""
import hashlib
import hmac
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from aifyn_cloud.auth import issue_install
from aifyn_cloud.main import create_app
from aifyn_cloud.store import MemoryStore
from aifyn_cloud.whatsapp import LINKED_REPLY, UNLINKED_REPLY, GraphSender

PHONE = "919876543210"


class Clock:
    t = 1_800_000_000.0

    def __call__(self):
        return self.t


class FakeGraph:
    def __init__(self):
        self.sent = []
        self.client = httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, req):
        p = req.url.path
        if p.endswith("/messages"):
            self.sent.append(json.loads(req.content))
            return httpx.Response(200, json={"messages": [{"id": "wamid.x"}]})
        if p.endswith("/media"):
            return httpx.Response(200, json={"id": "media-1"})
        if p.endswith("/aud-1"):
            return httpx.Response(200, json={"url": "https://lookaside.example/aud-1"})
        if "lookaside" in str(req.url):
            return httpx.Response(200, content=b"OggS-voice")
        return httpx.Response(404, json={"error": "nope"})

    def texts(self, to):
        return [m.get("text", {}).get("body") for m in self.sent if m["to"] == to and m["type"] == "text"]


@pytest.fixture
def env(monkeypatch):
    for k, v in {"WHATSAPP_APP_SECRET": "app-secret", "WHATSAPP_VERIFY_TOKEN": "verify-me",
                 "WHATSAPP_BUSINESS_NUMBER": "911234567890"}.items():
        monkeypatch.setenv(k, v)
    clock, g = Clock(), FakeGraph()
    store = MemoryStore(clock=clock)
    c = TestClient(create_app(store, clock=clock, relay_wait=0, sleep=lambda s: None,
                              whatsapp=GraphSender(g.client, token="wa-token", phone_id="123")))
    iid, sec = issue_install(store)
    c.h, c.g, c.clock, c.store = {"Authorization": f"Bearer {iid}.{sec}"}, g, clock, store
    return c


def hook(c, messages, secret="app-secret"):
    raw = json.dumps({"entry": [{"changes": [{"value": {"messages": messages}}]}]}).encode()
    sig = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return c.post("/api/whatsapp/webhook", content=raw, headers={"X-Hub-Signature-256": sig,
                                                                  "Content-Type": "application/json"})


def text(body, mid="m1"):
    return {"from": PHONE, "id": mid, "timestamp": "1800000000", "type": "text", "text": {"body": body}}


def join(c):
    code = c.post("/api/relay/link-code", json={"person_ref": "p3", "channel": "whatsapp"}, headers=c.h).json()
    assert code["text"].startswith("JOIN ") and code["link"].startswith("https://wa.me/911234567890?text=JOIN")
    assert hook(c, [text(code["text"])]).status_code == 200
    return code


def test_verify_handshake(env):
    ok = env.get("/api/whatsapp/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "verify-me",
                                                  "hub.challenge": "12345"})
    assert ok.status_code == 200 and ok.text == "12345"
    assert env.get("/api/whatsapp/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "no",
                                                    "hub.challenge": "1"}).status_code == 403


def test_signature_checked(env):
    assert hook(env, [text("hi")], secret="wrong").status_code == 401
    assert env.post("/api/whatsapp/webhook", json={}).status_code == 401


def test_join_in_out(env):
    join(env)
    assert env.g.texts(PHONE) == [LINKED_REPLY]
    items = env.get("/api/relay/pull", headers=env.h).json()["items"]
    assert items[0]["event"]["type"] == "link" and items[0]["event"]["chat_id"] == PHONE
    assert items[0]["event"]["person_ref"] == "p3"
    env.post("/api/relay/ack", json={"ids": [i["id"] for i in items]}, headers=env.h)
    hook(env, [text("Sales this month", "m2"), {"from": PHONE, "id": "m3", "type": "audio", "audio": {"id": "aud-1"}}])
    items = env.get("/api/relay/pull", headers=env.h).json()["items"]
    assert [i["event"]["text"] for i in items] == ["Sales this month", ""]
    assert items[1]["event"]["voice_b64"]
    r = env.post("/api/relay/send", json={"channel": "whatsapp", "method": "text",
                                         "params": {"to": PHONE, "text": "Sales: 1 lakh"}}, headers=env.h)
    assert r.json()["ok"] and env.g.texts(PHONE)[-1] == "Sales: 1 lakh"
    r = env.post("/api/relay/send", json={"channel": "whatsapp", "method": "text",
                                         "params": {"to": "910000000000", "text": "x"}}, headers=env.h)
    assert r.status_code == 403
    env.post("/api/relay/ack", json={"ids": [i["id"] for i in items]}, headers=env.h)
    assert PHONE not in json.dumps(env.store._d, default=str)                 # after delivery: only hashes kept


def test_unknown_number(env):
    hook(env, [text("hello")])
    assert env.g.texts(PHONE) == [UNLINKED_REPLY]


def test_template_outside_24h(env, monkeypatch):
    join(env)
    brief = {"channel": "whatsapp", "method": "brief", "params": {"to": PHONE, "text": "Daily brief",
                                                                 "template_params": ["Acme", "1 lakh"]}}
    assert env.post("/api/relay/send", json=brief, headers=env.h).json()["ok"]  # inside the window: plain text
    assert env.g.sent[-1]["type"] == "text"
    env.clock.t += 25 * 3600
    r = env.post("/api/relay/send", json=brief, headers=env.h).json()
    assert r == {"ok": False, "result": None, "description": "brief not sent: outside 24 h and no template"} or \
        r["description"] == "brief not sent: outside 24 h and no template"
    monkeypatch.setenv("WHATSAPP_TEMPLATE_DAILY_BRIEF", "daily_brief")
    assert env.post("/api/relay/send", json=brief, headers=env.h).json()["ok"]
    t = env.g.sent[-1]
    assert t["type"] == "template" and t["template"]["name"] == "daily_brief" and t["template"]["language"]["code"] == "en"
