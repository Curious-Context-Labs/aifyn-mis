"""P3-1: Telegram relay with a fake Telegram API: link, message in -> pull -> ack -> reply out, expiry, wrong
secret refused, unknown chat gets the "send your link" reply, replies only to the install's own chats."""
import pytest
from fastapi.testclient import TestClient

from aifyn_cloud import relay
from aifyn_cloud.auth import issue_install
from aifyn_cloud.main import create_app
from aifyn_cloud.relay import LINKED_REPLY, QUEUE_TTL, UNLINKED_REPLY, TelegramSender
from aifyn_cloud.store import MemoryStore
from fakes import FakeTelegram

SECRET = {"X-Telegram-Bot-Api-Secret-Token": "webhook-secret-for-tests"}


class Clock:
    t = 1_800_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "webhook-secret-for-tests")
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "aifyn_mis_bot")
    clock = Clock()
    store = MemoryStore(clock=clock)
    fake = FakeTelegram({"v1.ogg": b"OggS-fake-voice"})
    c = TestClient(create_app(store, clock=clock, telegram=TelegramSender(fake.client, token="1:fake"),
                              relay_wait=0, sleep=lambda s: None))
    a, sa = issue_install(store)
    b, sb = issue_install(store)
    c.fake, c.clock, c.store = fake, clock, store
    c.ha, c.hb = {"Authorization": f"Bearer {a}.{sa}"}, {"Authorization": f"Bearer {b}.{sb}"}
    return c


def msg(chat, text, uid=1, **extra):
    m = {"message_id": uid, "chat": {"id": chat, "type": "private"}, "from": {"id": chat, "first_name": "Owner"},
         "text": text}
    m.update(extra)
    return {"update_id": uid, "message": m}


def linked(env, chat=555):
    code = env.post("/api/relay/link-code", json={"person_ref": "p7"}, headers=env.ha).json()
    assert code["link"] == f"https://t.me/aifyn_mis_bot?start={code['code']}"
    assert env.post("/api/telegram/webhook", json=msg(chat, f"/start {code['code']}"), headers=SECRET).status_code == 200
    return code


def test_server_sets_the_pace(env):
    assert env.get("/api/relay/pull", headers=env.ha).json()["poll_after"] == 10      # answered at once: ask again in 10 s
    assert relay.PULL_WAIT == 0                                                       # the default (Vercel)
    slept = []
    c = TestClient(create_app(env.store, clock=lambda: 1_800_000_000 + len(slept), relay_wait=3, sleep=slept.append))
    r = c.get("/api/relay/pull", headers=env.ha).json()
    assert r["poll_after"] == 0 and len(slept) == 3                                   # always-on: held open, no pause


def test_link_message_pull_ack_reply(env):
    linked(env)
    assert env.fake.texts(555) == [LINKED_REPLY]
    items = env.get("/api/relay/pull", headers=env.ha).json()["items"]
    assert items[0]["event"] == {"type": "link", "channel": "telegram", "chat_id": "555", "person_ref": "p7",
                                 "name": "Owner"}
    env.post("/api/relay/ack", json={"ids": [items[0]["id"]]}, headers=env.ha)
    env.post("/api/telegram/webhook", json=msg(555, "Sales this month", 2), headers=SECRET)
    items = env.get("/api/relay/pull", headers=env.ha).json()["items"]
    assert len(items) == 1 and items[0]["event"]["update"]["message"]["text"] == "Sales this month"
    assert env.get("/api/relay/pull", headers=env.hb).json()["items"] == []          # other install sees nothing
    env.post("/api/relay/ack", json={"ids": [items[0]["id"]]}, headers=env.ha)
    assert env.get("/api/relay/pull", headers=env.ha).json()["items"] == []          # deleted once acked
    r = env.post("/api/relay/send", json={"method": "sendMessage", "params": {"chat_id": 555, "text": "Sales: 1 lakh"}},
                 headers=env.ha)
    assert r.json()["ok"] and env.fake.texts(555)[-1] == "Sales: 1 lakh"


def test_code_is_one_time_and_expires(env):
    code = linked(env)
    env.post("/api/telegram/webhook", json=msg(777, f"/start {code['code']}"), headers=SECRET)
    assert env.fake.texts(777) == [UNLINKED_REPLY]                                   # used already
    c2 = env.post("/api/relay/link-code", json={"person_ref": "p8"}, headers=env.ha).json()["code"]
    env.clock.t += 16 * 60
    env.post("/api/telegram/webhook", json=msg(888, f"/start {c2}"), headers=SECRET)
    assert env.fake.texts(888) == [UNLINKED_REPLY]                                   # expired after 15 minutes


def test_queue_expires_after_24h(env):
    linked(env)
    env.post("/api/telegram/webhook", json=msg(555, "hello", 2), headers=SECRET)
    env.clock.t += QUEUE_TTL + 60
    assert env.get("/api/relay/pull", headers=env.ha).json()["items"] == []


def test_wrong_secret_and_unknown_chat(env, monkeypatch):
    assert env.post("/api/telegram/webhook", json=msg(1, "hi")).status_code == 401
    assert env.post("/api/telegram/webhook", json=msg(1, "hi"), headers={"X-Telegram-Bot-Api-Secret-Token": "no"}).status_code == 401
    env.post("/api/telegram/webhook", json=msg(999, "hi"), headers=SECRET)
    assert env.fake.texts(999) == [UNLINKED_REPLY]
    monkeypatch.delenv("TELEGRAM_WEBHOOK_SECRET")
    assert env.post("/api/telegram/webhook", json=msg(1, "hi"), headers=SECRET).status_code == 503


def test_send_only_to_own_chats_and_allowed_methods(env):
    linked(env)
    r = env.post("/api/relay/send", json={"method": "sendMessage", "params": {"chat_id": 555, "text": "x"}}, headers=env.hb)
    assert r.status_code == 403                                                       # not B's chat
    r = env.post("/api/relay/send", json={"method": "sendMessage", "params": {"chat_id": 4242, "text": "x"}}, headers=env.ha)
    assert r.status_code == 403
    r = env.post("/api/relay/send", json={"method": "setWebhook", "params": {"url": "x"}}, headers=env.ha)
    assert r.status_code == 422
    assert env.post("/api/relay/send", json={"method": "sendMessage", "params": {"chat_id": 555}}).status_code == 401
    import base64
    r = env.post("/api/relay/send", json={"method": "sendPhoto", "params": {"chat_id": 555, "caption": "chart"},
                                         "file_field": "photo", "file_name": "chart.png",
                                         "file_b64": base64.b64encode(b"\x89PNG fake").decode()}, headers=env.ha)
    assert r.json()["ok"] and env.fake.sent[-1][0] == "sendPhoto" and env.fake.sent[-1][1]["_multipart"]


def test_bodies_not_logged(env, caplog):
    import logging
    from aifyn_cloud.logs import get_logger
    log = get_logger("aifyn.cloud")
    log.propagate = True
    try:
        with caplog.at_level(logging.INFO):
            linked(env)
            env.post("/api/telegram/webhook", json=msg(555, "Sales of Acme Trading 1234567", 2), headers=SECRET)
    finally:
        log.propagate = False
    assert "Acme" not in caplog.text and "1234567" not in caplog.text and "555" not in caplog.text
