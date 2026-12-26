# -*- coding: utf-8 -*-
"""P5-2: office-network access. Off by default (other computers get 403, this computer works as before). On:
sign-in by access code + office PIN is required, a signed-in person sees only the new dashboard's read-only pages
and only their companies, admin pages and every POST are refused from the network, sign-out / revoke / PIN change
end the session, repeated wrong PINs are slowed down. Runs the FastAPI app in-process on a copy of the test books in
a temporary data folder (AIFYN_DATA_DIR).
Run:  python _tests/test_lan.py"""
import json, os, shutil, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, HERE)
import books  # noqa: E402

TMP = tempfile.mkdtemp(prefix="mislan_")
os.makedirs(os.path.join(TMP, "data"))
shutil.copy2(books.DB, os.path.join(TMP, "data", "mis_warehouse.db"))
os.environ["AIFYN_DATA_DIR"] = os.path.join(TMP, "data")
os.environ.pop("MIS_TELEGRAM_TOKEN", None)
os.environ.pop("MIS_LAN_ACCESS", None)
try:
    from fastapi.testclient import TestClient
    import web_app
    import web_core
    from web_people import ACCESS, LAN
    import lan
except ImportError as ex:                 # FastAPI not installed: office-network access needs it
    TestClient = None
    _why = str(ex)

LOCAL = {"Host": "127.0.0.1:8766"}
ADMIN = dict(LOCAL, **{"X-MIS": "1", "Content-Type": "application/json"})


class Lan(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if TestClient is None:
            raise unittest.SkipTest(f"FastAPI missing: {_why}")
        cls.main = books.cid("main")
        cls.other = next(i for n, i in books.NAMES.items() if i != cls.main)
        cls.local = TestClient(web_app.app, client=("127.0.0.1", 50000))
        cls.pid, cls.code = ACCESS.add_person("Owner Person", [{"id": cls.main, "name": "Acme"}])

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("MIS_LAN_ACCESS", None)
        shutil.rmtree(TMP, ignore_errors=True)

    def setUp(self):
        os.environ.pop("MIS_LAN_ACCESS", None)
        LAN._fails.clear()

    def office(self, ip="192.168.1.20"):
        return TestClient(web_app.app, client=(ip, 50001))

    def on(self):
        os.environ["MIS_LAN_ACCESS"] = "1"
        r = self.local.post("/api/access/lan-pin", headers=ADMIN, content=json.dumps({"id": self.pid, "pin": "4821"}))
        self.assertEqual(r.json(), {"ok": True, "lan_pin": True})

    def login(self, c, code=None, pin="4821"):
        return c.post("/api/lan/login", content=json.dumps({"code": code or self.code, "pin": pin}),
                      headers={"Content-Type": "application/json"})

    def test_off_by_default(self):
        self.assertFalse(lan.enabled(web_core.CFG))
        o = self.office()
        for p in ("/v2", "/login", "/api/meta", "/access"):
            self.assertEqual(o.get(p).status_code, 403, p)
        self.assertEqual(self.login(o).status_code, 403)
        self.assertEqual(o.post("/api/access/add", headers={"X-MIS": "1"}, content="{}").status_code, 403)
        self.assertEqual(self.local.get("/v2", headers=LOCAL).status_code, 200)            # this computer: as before
        self.assertEqual(self.local.get("/api/meta", headers={"Host": "evil.example"}).status_code, 403)

    def test_on_login_required(self):
        self.on()
        o = self.office()
        self.assertEqual(o.get("/api/meta").status_code, 401)
        self.assertIn("/login", o.get("/v2").text)
        self.assertIn("access code", o.get("/login").text)
        self.assertEqual(self.login(o, pin="0000").status_code, 401)
        self.assertEqual(self.login(o, code="ABCDE-FGHJK").status_code, 401)
        r = self.login(o)
        self.assertEqual(r.status_code, 200, r.text)
        ck = r.headers["set-cookie"]
        self.assertIn("HttpOnly", ck)
        self.assertIn("SameSite=Strict", ck)
        self.assertEqual(o.get("/v2").status_code, 200)
        self.assertIn("<html", o.get("/v2").text.lower())
        # only their companies
        m = o.get("/api/meta").json()
        self.assertEqual([c["id"] for c in m["companies"]], [self.main])
        st = o.get("/api/sync/status").json()
        self.assertEqual(st["log"], [])
        self.assertEqual(len(st["companies"]), 1)
        all_meta = self.local.get("/api/meta", headers=LOCAL).json()
        self.assertGreater(len(all_meta["companies"]), 1)                     # this computer still sees all
        lid_other = web_core.WH.q1("SELECT id FROM ledgers WHERE company_id=? LIMIT 1", (self.other,))[0]
        lid_main = web_core.WH.q1("SELECT id FROM ledgers WHERE company_id=? LIMIT 1", (self.main,))[0]
        self.assertEqual(o.get(f"/api/ledger?id={lid_other}").status_code, 403)
        self.assertEqual(o.get(f"/api/ledger?id={lid_main}").status_code, 200)
        r = o.get(f"/api/search?c={self.other}&q=a").json()
        self.assertTrue(all(x.get("company_id") in (None, self.main) for x in r), r[:3])
        a_other = o.get(f"/api/v2/ask?c={self.other}&q=Sales%20this%20month").json()
        a_main = self.local.get(f"/api/v2/ask?c={self.main}&q=Sales%20this%20month", headers=LOCAL).json()
        a_main.pop("ms", None); a_other.pop("ms", None)
        self.assertEqual(a_other, a_main)                                     # asking for another company = their own
        # admin pages and every change: this computer only
        for p in ("/access", "/api/access/people", "/owner-setup", "/api/owner/settings", "/companies",
                  "/telegram-setup", "/transparency", "/api/tally/companies", "/"):
            self.assertEqual(o.get(p).status_code, 403, p)
        for p in ("/api/access/add", "/api/sync/start", "/api/owner/consent", "/api/telegram/token", "/api/voice",
                  "/api/companies/remove", "/api/access/lan-pin"):
            self.assertEqual(o.post(p, headers={"X-MIS": "1", "Content-Type": "application/json"},
                                    content="{}").status_code, 403, p)
        # sign out
        self.assertEqual(o.post("/api/lan/logout").status_code, 200)
        o.cookies.clear()
        self.assertEqual(o.get("/api/meta").status_code, 401)

    def test_session_ends_on_revoke_and_pin_change(self):
        self.on()
        o = self.office("192.168.1.30")
        self.assertEqual(self.login(o).status_code, 200)
        self.assertEqual(o.get("/api/meta").status_code, 200)
        self.local.post("/api/access/lan-pin", headers=ADMIN, content=json.dumps({"id": self.pid, "pin": "7777"}))
        self.assertEqual(o.get("/api/meta").status_code, 401)
        self.assertEqual(self.login(o, pin="7777").status_code, 200)
        pid2, code2 = ACCESS.add_person("Zeta Staff", [{"id": self.main, "name": "Acme"}])
        LAN.set_pin(pid2, "1234")
        o2 = self.office("192.168.1.31")
        self.assertEqual(self.login(o2, code=code2, pin="1234").status_code, 200)
        ACCESS.revoke(pid2)
        self.assertEqual(o2.get("/api/meta").status_code, 401)
        self.assertEqual(self.login(o2, code=code2, pin="1234").status_code, 401)
        self.local.post("/api/access/lan-pin", headers=ADMIN, content=json.dumps({"id": self.pid, "pin": "4821"}))

    def test_too_many_tries(self):
        self.on()
        o = self.office("192.168.1.40")
        codes = [self.login(o, pin="9999").status_code for _ in range(6)]
        self.assertEqual(codes, [401] * 5 + [429])
        self.assertEqual(self.login(o).status_code, 429)                         # even the right PIN, for a while
        self.assertEqual(self.login(self.office("192.168.1.41")).status_code, 200)

    def test_pins_stored_hashed(self):
        self.on()
        with open(os.path.join(TMP, "data", "lan_pins.json")) as f:
            txt = f.read()
        self.assertNotIn("4821", txt)
        with self.assertRaises(ValueError):
            LAN.set_pin(self.pid, "12")


if __name__ == "__main__":
    unittest.main(verbosity=1)
