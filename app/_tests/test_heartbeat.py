# -*- coding: utf-8 -*-
"""P2-6: health check-in.
Run:  python _tests/test_heartbeat.py

The payload built from the synthetic books holds only allow-listed keys and no names, amounts or phone numbers;
nothing is sent without the owner's tick or without an activated licence; with both it reaches the cloud app
(run in this process) and shows in the admin list."""
import base64, json, os, re, shutil, socket, sys, tempfile, threading, time, unittest, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
ROOT = os.path.dirname(APP)
sys.path.insert(0, APP)
sys.path.insert(0, HERE)
import books  # noqa: E402
import consent, heartbeat as HB, licence as LIC, outbound, warehouse as W  # noqa: E402

FP = "c" * 64


class Payload(unittest.TestCase):
    def test_allow_list_and_no_business_data(self):
        wh = W.Warehouse(books.DB) if books.IS_FIXTURE else None
        if wh is None:
            self.skipTest("needs the synthetic books")
        cos = wh.companies()
        outbound._record("telegram", 10, 0, False, "URLError")
        b = HB.build("in_0123456789abcdef", "3-1122-night", cos, {"phase": "error", "error": "Acme failed"})
        self.assertEqual(set(b), set(HB.ALLOWED))
        for bk in b["books"]:
            self.assertEqual(set(bk), set(HB.BOOK_ALLOWED))
        self.assertEqual(b["books_count"], len(cos))
        self.assertEqual(b["errors"].get("sync"), 1)
        self.assertGreaterEqual(b["errors"].get("outbound_telegram", 0), 1)
        dump = json.dumps(b)
        for c in cos:                                              # no company / book names, no ids from the books
            for word in re.findall(r"[A-Za-z]{4,}", c["name"]):
                if word.lower() not in ("tally",):
                    self.assertNotIn(word, dump)
        self.assertNotIn("Acme", dump)
        # only small numbers (counts, positions, uptime) and timestamps: no amounts or phone numbers
        no_times = re.sub(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d", "", json.dumps(dict(b, install_id="")))
        nums = [int(x) for x in re.findall(r"\d+", no_times)]
        self.assertTrue(all(n < 10 ** 7 for n in nums), nums)
        self.assertTrue(all(bk["state"] in ("ok", "stale", "never", "disabled") for bk in b["books"]))

    def test_strange_source_and_time_are_dropped(self):
        b = HB.build("in_1", "v", [{"name": "Zeta", "source": "x y", "last_sync": "Zeta 9876543210", "enabled": 1}])
        self.assertEqual((b["books"][0]["source"], b["books"][0]["last_sync"], b["books"][0]["state"]),
                         ("other", None, "never"))


def keypair():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    k = Ed25519PrivateKey.generate()
    priv = base64.b64encode(k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                            serialization.NoEncryption())).decode()
    pub = base64.b64encode(k.public_key().public_bytes(serialization.Encoding.Raw,
                                                       serialization.PublicFormat.Raw)).decode()
    return priv, pub


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class Send(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import uvicorn
            sys.path.insert(0, os.path.join(ROOT, "cloud"))
            from aifyn_cloud.main import create_app
            from aifyn_cloud.store import MemoryStore
            priv, cls.pub = keypair()
        except ImportError as ex:
            raise unittest.SkipTest(f"cloud packages missing: {ex}")
        os.environ["AIFYN_LICENCE_SIGNING_KEY"] = priv
        os.environ["AIFYN_ADMIN_TOKEN"] = "admin-token-for-tests"
        cls.port = _free_port()
        cls.srv = uvicorn.Server(uvicorn.Config(create_app(MemoryStore()), host="127.0.0.1", port=cls.port,
                                                log_level="warning", lifespan="off"))
        threading.Thread(target=cls.srv.run, daemon=True).start()
        for _ in range(100):
            if cls.srv.started:
                break
            time.sleep(0.05)
        cls.url = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.should_exit = True
        for k in ("AIFYN_LICENCE_SIGNING_KEY", "AIFYN_ADMIN_TOKEN"):
            os.environ.pop(k, None)

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mishb_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.c = consent.use(os.path.join(self.tmp, "consent.json"))
        self.addCleanup(consent.use, os.path.join(APP, "data", "consent.json"))

    def admin(self, method, path, body=None):
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode() if body is not None else None,
                                     method=method, headers={"Authorization": "Bearer admin-token-for-tests",
                                                             "Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(req, timeout=10).read())

    def test_needs_consent_and_licence_then_arrives(self):
        lic = LIC.IssuedLicence(os.path.join(self.tmp, "licence.json"), cloud_url=lambda: self.url,
                                public_key=self.pub, fp=lambda: FP)
        hb = HB.Heartbeat(lic, lambda: self.url,
                          lambda iid: HB.build(iid, "3-1122-night", [{"name": "Acme Trading", "last_sync": None}]))
        self.assertFalse(hb.send_once())
        self.assertEqual(hb.last["why"], "not ticked")
        self.c.set({"heartbeat": True})
        self.assertFalse(hb.send_once())
        self.assertEqual(hb.last["why"], "licence not activated")
        key = self.admin("POST", "/api/admin/licences", {"client_label": "Acme Trading", "expires": "2099-01-01"})["licence_key"]
        lic.activate(key)
        self.assertTrue(hb.send_once(), hb.last)
        iid = lic.credentials()[0]
        row = [i for i in self.admin("GET", "/api/admin/installs")["installs"] if i["install_id"] == iid][0]
        self.assertEqual((row["version"], row["books"], row["sync_health"]), ("3-1122-night", 1, "attention"))
        self.assertEqual(outbound.recent()[0]["dest"], "aifyn_heartbeat")
        self.c.set({"heartbeat": False})                          # withdrawn: stops at once
        self.assertFalse(hb.send_once())


if __name__ == "__main__":
    unittest.main()
