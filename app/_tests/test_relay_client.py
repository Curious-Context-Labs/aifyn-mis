# -*- coding: utf-8 -*-
"""P3-2 / P3-3: the PC talks to people through the AiFyn bot relay.
Run:  python _tests/test_relay_client.py

End to end, in this process: the cloud app (uvicorn on 127.0.0.1, in-memory store, a fake Telegram API) and the
PC's TelegramBot with RelayApi on the synthetic books. A person's link is made on the PC, the chat opens it, asks
a question and gets the same text the own-bot mode gives for the same question; a voice note arrives with its bytes
and is transcribed on the PC (stubbed transcriber); nothing moves without the "AiFyn bot" tick."""
import base64, datetime as dt, json, os, shutil, socket, sys, tempfile, threading, time, unittest, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
ROOT = os.path.dirname(APP)
sys.path.insert(0, APP)
sys.path.insert(0, HERE)
import books  # noqa: E402
import access as AC, analytics as A, consent, licence as LIC, qa3, relay_client as RC, telegram_bot as TGB, warehouse as W  # noqa: E402

FP = "d" * 64
CHAT = 424242


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class Recorder:
    """Stands in for telegram_bot.Api in own-bot mode: records what the bot sends."""
    def __init__(self):
        self.sent = []

    def call(self, method, params=None, files=None, timeout=30, token=None):
        self.sent.append((method, dict(params or {})))
        return {"message_id": len(self.sent)}

    def download(self, *a, **k):
        raise TGB.TgError(400, "no files")


def texts(sent, chat):
    return [p.get("text") for m, p in sent if m == "sendMessage" and str(p.get("chat_id")) == str(chat)]


class Relay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not books.IS_FIXTURE:
            raise unittest.SkipTest("needs the synthetic books")
        try:
            import httpx, uvicorn
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            sys.path.insert(0, os.path.join(ROOT, "cloud"))
            from aifyn_cloud.main import create_app
            from aifyn_cloud.relay import TelegramSender
            from aifyn_cloud.store import MemoryStore
        except ImportError as ex:
            raise unittest.SkipTest(f"cloud packages missing: {ex}")
        k = Ed25519PrivateKey.generate()
        os.environ["AIFYN_LICENCE_SIGNING_KEY"] = base64.b64encode(k.private_bytes(
            serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())).decode()
        cls.pub = base64.b64encode(k.public_key().public_bytes(serialization.Encoding.Raw,
                                                               serialization.PublicFormat.Raw)).decode()
        os.environ.update(AIFYN_ADMIN_TOKEN="admin-token-for-tests", TELEGRAM_WEBHOOK_SECRET="hook-secret",
                          TELEGRAM_BOT_USERNAME="aifyn_mis_bot")
        cls.tg_sent = []
        voice = {"voice-1.ogg": b"OggS-fake-voice-bytes"}

        def fake_tg(req):                                  # the fake Telegram the cloud talks to
            if "/file/bot" in req.url.path:
                return httpx.Response(200, content=voice.get(req.url.path.rsplit("/", 1)[-1], b""))
            m = req.url.path.rsplit("/", 1)[-1]
            p = json.loads(req.content or b"{}") if req.headers.get("content-type", "").startswith("application/json") \
                else {"_multipart": True}
            if m == "getFile":
                return httpx.Response(200, json={"ok": True, "result": {"file_path": f"voice/{p['file_id']}.ogg",
                                                                       "file_size": 21}})
            cls.tg_sent.append((m, p))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(cls.tg_sent)}})
        sender = TelegramSender(httpx.Client(transport=httpx.MockTransport(fake_tg)), token="1:fake")
        cls.port = _free_port()
        cls.srv = uvicorn.Server(uvicorn.Config(create_app(MemoryStore(), telegram=sender, relay_wait=2),
                                                host="127.0.0.1", port=cls.port, log_level="warning", lifespan="off"))
        threading.Thread(target=cls.srv.run, daemon=True).start()
        for _ in range(100):
            if cls.srv.started:
                break
            time.sleep(0.05)
        cls.url = f"http://127.0.0.1:{cls.port}"
        cls.wh = W.Warehouse(books.DB)
        cls.an = A.Analytics(cls.wh)
        cls.cid = books.cid("main")
        cls.today = dt.date.fromisoformat(books.FIXTURE_TODAY)

    @classmethod
    def tearDownClass(cls):
        cls.srv.should_exit = True
        for k in ("AIFYN_LICENCE_SIGNING_KEY", "AIFYN_ADMIN_TOKEN", "TELEGRAM_WEBHOOK_SECRET", "TELEGRAM_BOT_USERNAME"):
            os.environ.pop(k, None)

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="misrelay_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.c = consent.use(os.path.join(self.tmp, "consent.json"))
        self.addCleanup(consent.use, os.path.join(APP, "data", "consent.json"))

    def post(self, path, body, headers):
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode(),
                                     headers=dict(headers, **{"Content-Type": "application/json"}))
        return json.loads(urllib.request.urlopen(req, timeout=10).read())

    def bot(self, name, api):
        acc = AC.Access(os.path.join(self.tmp, name + ".db"))
        pid, code = acc.add_person("Owner Person", [{"id": self.cid, "name": "Acme"}], note="")

        class Tok:
            def get(self): return "relay"
            def source(self): return "test"
        b = TGB.TelegramBot(acc, Tok(), lambda q, ids: qa3.answer(q, self.an, ids, self.today, {}),
                            lambda: [{"id": self.cid, "name": "Acme"}], chart=lambda *a: None,
                            voice=lambda audio, prompt: {"ok": True, "text": "sales this month"} if audio.startswith(b"OggS") else {"ok": False},
                            voice_ready=lambda: True)
        b.api = api
        return b, acc, pid, code

    def update(self, uid, **m):
        msg = {"message_id": uid, "chat": {"id": CHAT, "type": "private"}, "from": {"id": CHAT, "first_name": "Owner"}}
        msg.update(m)
        return {"update_id": uid, "message": msg}

    def test_checks_at_the_pace_the_cloud_sets(self):
        clock, slept, asked, replies = [1000.0], [], [], []

        class Clock:
            monotonic = staticmethod(lambda: clock[0])

            @staticmethod
            def sleep(s):
                slept.append(round(s, 2)); clock[0] += s
        real, RC.time = RC.time, Clock
        self.addCleanup(setattr, RC, "time", real)
        api = RC.RelayApi(None, lambda: "")
        api._http = lambda path, body=None, timeout=0: asked.append(path) or (replies.pop(0) if "pull" in path else {})
        msg = {"items": [{"id": "a", "event": {"type": "other"}}], "poll_after": 10}

        def pull(r):
            replies.append(r)
            slept.clear()
            api.call("getUpdates", {"timeout": 25})
            return slept[0]
        self.assertEqual(pull({"items": [], "poll_after": 10}), 0)
        self.assertEqual(pull(msg), 10)                         # idle: every 10 s
        self.assertEqual(pull({"items": [], "poll_after": 10}), 2)      # a chat is going on: every 2 s
        clock[0] += 200
        self.assertEqual(pull({"items": [], "poll_after": 10}), 0)
        self.assertEqual(pull({"items": [], "poll_after": 0}), 10)      # quiet for 3 minutes: 10 s again
        self.assertEqual(pull({"items": []}), 0)                # an always-on cloud holds the request itself: no pause
        self.assertEqual(asked.count("/api/relay/ack"), 1)

    def test_question_through_relay_matches_own_bot(self):
        # own-bot mode: what the bot sends for the question
        rec = Recorder()
        own, _, _, code = self.bot("own", rec)
        own.link(CHAT, CHAT, AC.clean_code(code))
        own.handle_update(self.update(1, text="Sales this month"))
        want = texts(rec.sent, CHAT)
        self.assertTrue(want and any("Sales" in (t or "") or "sales" in (t or "") for t in want), want)

        # relay mode: activated licence, ticked box, link made on the PC and opened in the chat
        lic = LIC.IssuedLicence(os.path.join(self.tmp, "licence.json"), cloud_url=lambda: self.url,
                                public_key=self.pub, fp=lambda: FP)
        key = self.post("/api/admin/licences", {"client_label": "Acme Trading", "expires": "2099-01-01"},
                        {"Authorization": "Bearer admin-token-for-tests"})["licence_key"]
        lic.activate(key)
        api = RC.RelayApi(lic, lambda: self.url)
        rb, acc, pid, _ = self.bot("relay", api)
        api.on_link = lambda ev: RC.bind_link(rb, acc, ev)
        with self.assertRaises(TGB.TgError):                    # not ticked yet: nothing moves
            api.link_code(pid)
        self.c.set({"relay": True})
        link = api.link_code(pid)
        self.assertTrue(link["link"].startswith("https://t.me/aifyn_mis_bot?start="))
        hook = {"X-Telegram-Bot-Api-Secret-Token": "hook-secret"}
        self.post("/api/telegram/webhook", self.update(10, text=f"/start {link['code']}"), hook)
        self.post("/api/telegram/webhook", self.update(11, text="Sales this month"), hook)
        ups = api.call("getUpdates", {"timeout": 2})            # the link event is bound here, the question returned
        self.assertEqual(rb.person(CHAT)["id"], pid)
        n0 = len(self.tg_sent)
        for u in ups:
            rb.handle_update(u)
        got = texts(self.tg_sent[n0:], CHAT)
        self.assertEqual(got, want)                             # same text as the own-bot mode
        self.assertEqual(api.call("getUpdates", {"timeout": 0}), [])   # acked: not delivered twice

        # P3-3: a voice note comes with its bytes and is transcribed on the PC
        self.post("/api/telegram/webhook", self.update(12, voice={"file_id": "voice-1", "duration": 2}), hook)
        ups = api.call("getUpdates", {"timeout": 2})
        n1 = len(self.tg_sent)
        for u in ups:
            rb.handle_update(u)
        vt = texts(self.tg_sent[n1:], CHAT)
        self.assertTrue(any(t and ("sales this month" in t.lower() or "Sales" in t) for t in vt), vt)

        # withdrawing the tick stops it at once
        self.c.set({"relay": False})
        with self.assertRaises(TGB.TgError):
            api.call("sendMessage", {"chat_id": CHAT, "text": "x"})


if __name__ == "__main__":
    unittest.main()
