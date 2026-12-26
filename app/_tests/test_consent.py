# -*- coding: utf-8 -*-
"""P2-2: first-run setup and consent for every feature that sends anything off the PC.
Run:  python _tests/test_consent.py

Unit: Telegram, WhatsApp and the Sheet backup refuse to send without consent; an install from before consent
existed keeps its switched-on features and is asked to confirm; withdrawing stops a feature at once.
App: a fresh copy (no books, no consent file) sends /v2 to the first-run page; saving it writes the tick boxes;
an install with books and a Telegram token from before gets the banner and the bot keeps answering."""
import http.server, json, os, shutil, socket, subprocess, sys, tempfile, threading, time, unittest, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
ROOT = os.path.dirname(APP)
sys.path.insert(0, APP)
sys.path.insert(0, HERE)
import consent  # noqa: E402
import books  # noqa: E402

TOKEN = "123456789:AAtest-token-for-consent-tests_000000"


class FakeTelegram(http.server.ThreadingHTTPServer):
    """Counts the Bot API calls it gets (getMe answers; getUpdates returns nothing)."""
    def __init__(self):
        self.calls = []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(n)
                m = self.path.rsplit("/", 1)[-1]
                outer.calls.append(m)
                res = {"id": 1, "username": "consent_test_bot", "first_name": "t"} if m == "getMe" else \
                    [] if m == "getUpdates" else True
                if m == "getUpdates":
                    time.sleep(0.3)
                b = json.dumps({"ok": True, "result": res}).encode()
                try:
                    self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers()
                    self.wfile.write(b)
                except OSError:                       # the app stopped polling (test ended)
                    pass
        super().__init__(("127.0.0.1", 0), H)
        threading.Thread(target=self.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server_address[1]}"


class Unit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="misconsent_")
        self.c = consent.use(os.path.join(self.tmp, "consent.json"))

    def tearDown(self):
        consent.use(os.path.join(APP, "data", "consent.json"))
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_refuse_without_consent(self):
        import telegram_bot as TGB, whatsapp as WA, ops as OPS
        api = TGB.Api(lambda: TOKEN, lambda: "http://127.0.0.1:9")      # port 9: nothing listens; never reached
        with self.assertRaises(TGB.TgError) as e:
            api.call("sendMessage", {"chat_id": 1, "text": "x"})
        self.assertIn("ticked", e.exception.desc)
        with self.assertRaises(RuntimeError):
            WA.send_text({"phone_number_id": "1", "token": "t"}, "1", "x")
        o = OPS.Ops(os.path.join(self.tmp, "ops"))
        o.update(lambda s: s.__setitem__("sheet", {"url": "http://127.0.0.1:9/exec", "secret": "s", "enabled": True}))
        ok, msg = o.post([["row"]])
        self.assertFalse(ok)
        self.assertIn("ticked", msg)

    def test_grant_then_withdraw(self):
        import telegram_bot as TGB
        fake = FakeTelegram()
        try:
            api = TGB.Api(lambda: TOKEN, lambda: fake.base)
            self.c.set({"telegram": True})
            self.assertTrue(consent.allowed("telegram"))
            api.call("sendMessage", {"chat_id": 1, "text": "x"})
            self.assertEqual(fake.calls, ["sendMessage"])
            self.c.set({"telegram": False})                         # withdrawn: stops at once
            with self.assertRaises(TGB.TgError):
                api.call("sendMessage", {"chat_id": 1, "text": "x"})
            self.assertEqual(fake.calls, ["sendMessage"])
            d = json.load(open(self.c.path))
            self.assertEqual(set(d["features"]["telegram"]), {"granted", "at", "text_version"})
            self.assertEqual(d["features"]["telegram"]["text_version"], consent.TEXT_VERSION)
        finally:
            fake.shutdown()

    def test_existing_install(self):
        self.assertFalse(self.c.needs_confirm())
        self.assertTrue(self.c.adopt_existing({"telegram": True, "sheet": False}))
        self.assertTrue(consent.allowed("telegram"))                # was on before: keeps working
        self.assertFalse(consent.allowed("sheet"))                  # new switch-on needs the tick
        self.assertTrue(self.c.needs_confirm())
        self.assertEqual(self.c.load()["features"]["telegram"]["text_version"], 0)
        self.assertFalse(self.c.adopt_existing({"sheet": True}))     # only once
        self.c.set({"telegram": True, "sheet": False})
        self.assertFalse(self.c.needs_confirm())
        with self.assertRaises(ValueError):
            self.c.set({"nope": True})
        self.assertEqual(len(self.c.public()["features"]), 7)


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class App(unittest.TestCase):
    """A copy of the app started with mis.py, as on a client PC."""

    def start(self, with_books, env_token=False):
        work = tempfile.mkdtemp(prefix="misconsentapp_")
        self.addCleanup(shutil.rmtree, work, True)
        copy = os.path.join(work, "app")
        shutil.copytree(APP, copy, ignore=shutil.ignore_patterns("data", "models", "_backup*", "tally_exports",
                                                                 "__pycache__", "_tests", "*.log"))
        os.makedirs(os.path.join(copy, "data"))
        if with_books:
            shutil.copy2(books.DB, os.path.join(copy, "data", "mis_warehouse.db"))
        port = _free_port()
        cfg = json.load(open(os.path.join(APP, "config.json"), encoding="utf-8"))
        cfg.update(server_port=port, db_path="data/mis_warehouse.db", auto_sync_minutes=0, voice="off",
                   tally_default_port=_free_port(), **books.config_extra())
        json.dump(cfg, open(os.path.join(copy, "config.json"), "w", encoding="utf-8"), indent=1)
        env = dict(os.environ)
        env.pop("MIS_TELEGRAM_TOKEN", None)
        env["MIS_SHEET_ALLOW_LOCAL"] = "1"                         # a local address for the Sheet (never reached)
        if env_token:
            self.fake = FakeTelegram()
            self.addCleanup(self.fake.shutdown)
            env.update(MIS_TELEGRAM_TOKEN=TOKEN, MIS_TELEGRAM_API=self.fake.base)
        log = open(os.path.join(work, "mis.log"), "w")
        p = subprocess.Popen([sys.executable, "mis.py", "--no-sync", "--no-browser"], cwd=copy, env=env,
                             stdout=log, stderr=subprocess.STDOUT)

        def stop():
            p.terminate()
            try:
                p.wait(10)
            except Exception:
                p.kill()
            log.close()
        self.addCleanup(stop)
        self.url, self.copy = f"http://127.0.0.1:{port}", copy
        for _ in range(240):
            try:
                urllib.request.urlopen(self.url + "/api/version", timeout=2).read()
                break
            except Exception:
                time.sleep(0.25)

    def get(self, path):
        with urllib.request.urlopen(self.url + path, timeout=60) as r:
            return r.read().decode("utf-8")

    def post(self, path, d):
        r = urllib.request.Request(self.url + path, data=json.dumps(d).encode(),
                                   headers={"X-MIS": "1", "Content-Type": "application/json"})
        with urllib.request.urlopen(r, timeout=60) as resp:
            return json.loads(resp.read())

    def test_fresh_install_goes_to_setup(self):
        self.start(with_books=False)
        self.assertIn('url=/first-run', self.get("/v2"))
        page = self.get("/first-run")
        self.assertIn("First-time setup", page)
        s = json.loads(self.get("/api/owner/settings"))
        self.assertEqual(len(s["consent"]["features"]), 7)
        self.assertFalse(s["consent"]["exists"])
        r = self.post("/api/owner/first-run", {"owner_names": "Owner Person", "tally_port": 9123,
                                               "consent": {"telegram": True, "ai": False}})
        self.assertTrue(r["ok"])
        d = json.load(open(os.path.join(self.copy, "data", "consent.json")))
        self.assertTrue(d["confirmed"])
        self.assertEqual({k for k, v in d["features"].items() if v["granted"]}, {"telegram"})
        self.assertEqual(len(d["features"]), 7)                    # every box recorded, ticked or not
        self.assertEqual(json.load(open(os.path.join(self.copy, "config.json")))["tally_default_port"], 9123)
        self.assertEqual(r["settings"]["owner_names"], ["Owner Person"])
        v2 = self.get("/v2")
        self.assertNotIn("url=/first-run", v2)
        self.assertNotIn("mis-consent-note", v2)

    def test_existing_install_keeps_telegram_and_shows_banner(self):
        self.start(with_books=True, env_token=True)
        for _ in range(80):                                        # the bot is polling: it was on before
            if json.loads(self.get("/api/telegram/status"))["state"] == "running":
                break
            time.sleep(0.25)
        self.assertEqual(json.loads(self.get("/api/telegram/status"))["state"], "running")
        self.assertIn("getUpdates", self.fake.calls)
        self.assertIn("mis-consent-note", self.get("/v2"))         # banner: please confirm once
        # withdrawing stops the bot at once (no more calls to Telegram)
        r = self.post("/api/owner/consent", {"choices": {"telegram": False}})
        self.assertTrue(r["ok"])
        for _ in range(60):
            if "consent" in json.loads(self.get("/api/telegram/status"))["state"]:
                break
            time.sleep(0.25)
        self.assertIn("consent", json.loads(self.get("/api/telegram/status"))["state"])
        n = len(self.fake.calls)
        time.sleep(2)
        self.assertEqual(len(self.fake.calls), n)
        self.assertNotIn("mis-consent-note", self.get("/v2"))      # confirmed now
        # a new switch-on of the Sheet without its tick sends nothing
        self.post("/api/owner/sheet", {"url": "http://127.0.0.1:9/exec", "secret": "s3cret-x", "enabled": True})
        r = self.post("/api/owner/sheet-test", {})
        self.assertFalse(r["ok"])
        self.assertIn("ticked", r["message"])


if __name__ == "__main__":
    unittest.main()
