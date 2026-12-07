# -*- coding: utf-8 -*-
"""P2-5: AiFyn-issued licence on top of the local switch.
Run:  python _tests/test_licence.py

With a key pair made inside the test: activate (against the cloud app run in this process), verify offline,
tampered file rejected, copied to another PC rejected, expiry, 30-day offline grace, local switch still wins when
stricter, and no licence file = exactly the old local licence."""
import base64, datetime as dt, json, os, shutil, socket, sys, tempfile, threading, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
ROOT = os.path.dirname(APP)
sys.path.insert(0, APP)
import licence as LIC  # noqa: E402
import ops as OPS  # noqa: E402

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:                                   # the app runs without it; these checks need it
    Ed25519PrivateKey = None

FP = "f" * 64
T = dt.date(2026, 12, 7)


def keypair():
    k = Ed25519PrivateKey.generate()
    priv = base64.b64encode(k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                            serialization.NoEncryption())).decode()
    pub = base64.b64encode(k.public_key().public_bytes(serialization.Encoding.Raw,
                                                       serialization.PublicFormat.Raw)).decode()
    return k, priv, pub


def b64e(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def signed(k, **over):
    p = {"kind": "aifyn-licence", "licence_id": "x" * 16, "client": "Acme Trading", "install_id": "in_1",
         "fingerprint": FP, "seats": 1, "companies": 3, "expires": "2027-03-31", "issued_at": T.isoformat()}
    p.update(over)
    raw = json.dumps(p, sort_keys=True, separators=(",", ":")).encode()
    return {"v": 1, "payload": b64e(raw), "sig": b64e(k.sign(raw))}


@unittest.skipIf(Ed25519PrivateKey is None, "cryptography not installed")
class Offline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mislic_")
        self.k, _, self.pub = keypair()
        self.path = os.path.join(self.tmp, "licence.json")
        self.lic = LIC.IssuedLicence(self.path, public_key=self.pub, fp=lambda: FP)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, doc):
        json.dump({"file": doc, "install_id": "in_1", "install_secret": "s"}, open(self.path, "w"))

    def test_none_is_old_behaviour(self):
        o = OPS.Ops(os.path.join(self.tmp, "ops"))
        before = o.licence(T)
        o.issued = self.lic
        self.assertEqual(o.licence(T), before)                   # no file: identical
        self.assertEqual(self.lic.status(T)["state"], "none")

    def test_valid_tampered_other_pc_expired(self):
        self.write(signed(self.k))
        s = self.lic.status(T)
        self.assertEqual((s["state"], s["active"], s["expires"]), ("valid", True, "2027-03-31"))
        self.assertNotIn("warning", s)
        doc = signed(self.k)                                     # tamper: extend the expiry, keep the signature
        p = json.loads(base64.urlsafe_b64decode(doc["payload"] + "=="))
        p["expires"] = "2099-12-31"
        doc["payload"] = b64e(json.dumps(p, sort_keys=True, separators=(",", ":")).encode())
        self.write(doc)
        self.assertEqual(self.lic.status(T)["state"], "invalid")
        self.assertFalse(self.lic.status(T)["active"])
        other_key, _, _ = keypair()                              # signed by someone else
        self.write(signed(other_key))
        self.assertEqual(self.lic.status(T)["state"], "invalid")
        self.write(signed(self.k, fingerprint="0" * 64))          # copied from another PC
        self.assertEqual(self.lic.status(T)["state"], "invalid")
        self.write(signed(self.k, kind="aifyn-update"))           # another kind of signed document
        self.assertEqual(self.lic.status(T)["state"], "invalid")
        self.write(signed(self.k, expires="2026-12-06"))
        s = self.lic.status(T)
        self.assertEqual((s["state"], s["active"]), ("expired", False))
        self.assertIn("2026-12-06", s["text"])

    def test_offline_grace(self):
        self.write(signed(self.k, issued_at=(T - dt.timedelta(days=30)).isoformat()))
        self.assertNotIn("warning", self.lic.status(T))
        self.write(signed(self.k, issued_at=(T - dt.timedelta(days=31)).isoformat()))
        s = self.lic.status(T)
        self.assertTrue(s["active"])                             # still works: a warning only
        self.assertIn("31 days", s["warning"])

    def test_stricter_wins(self):
        o = OPS.Ops(os.path.join(self.tmp, "ops"))
        o.issued = self.lic
        self.write(signed(self.k))
        self.assertTrue(o.licence(T)["active"])
        o.set_licence("off")                                      # local switch off: wins over a valid licence
        self.assertFalse(o.licence(T)["active"])
        o.set_licence("on")
        self.write(signed(self.k, expires="2026-12-01"))          # issued licence expired: wins over local "on"
        L = o.licence(T)
        self.assertFalse(L["active"])
        self.assertIn("ended", L["text"])
        o.set_licence("until 2026-12-31")
        self.write(signed(self.k, issued_at="2026-10-01"))
        L = o.licence(T)
        self.assertTrue(L["active"])
        self.assertEqual(L["text"], "active until 2026-12-31")
        self.assertIn("warning", L)


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


@unittest.skipIf(Ed25519PrivateKey is None, "cryptography not installed")
class Activation(unittest.TestCase):
    """The PC side against the real cloud app (in this process, on 127.0.0.1, in-memory store)."""

    @classmethod
    def setUpClass(cls):
        try:
            import uvicorn
            sys.path.insert(0, os.path.join(ROOT, "cloud"))
            from aifyn_cloud.main import create_app
            from aifyn_cloud.store import MemoryStore
        except ImportError as ex:
            raise unittest.SkipTest(f"cloud packages missing: {ex}")
        cls.k, priv, cls.pub = keypair()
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
        self.tmp = tempfile.mkdtemp(prefix="mislicact_")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def admin_licence(self, **over):
        import urllib.request
        body = dict(client_label="Acme Trading", seats=1, companies=3, expires="2027-03-31", **over)
        req = urllib.request.Request(self.url + "/api/admin/licences", data=json.dumps(body).encode(),
                                     headers={"Authorization": "Bearer admin-token-for-tests",
                                              "Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(req, timeout=10).read())["licence_key"]

    def test_activate_refresh_and_errors(self):
        lic = LIC.IssuedLicence(os.path.join(self.tmp, "licence.json"), cloud_url=lambda: self.url,
                                public_key=self.pub, fp=lambda: FP)
        key = self.admin_licence()
        s = lic.activate(key, "test")
        self.assertEqual((s["state"], s["client"]), ("valid", "Acme Trading"))
        iid, sec = lic.credentials()
        self.assertTrue(iid.startswith("in_") and sec)
        self.assertTrue(lic.refresh())
        other = LIC.IssuedLicence(os.path.join(self.tmp, "other.json"), cloud_url=lambda: self.url,
                                  public_key=self.pub, fp=lambda: "e" * 64)
        with self.assertRaises(ValueError) as e:                  # the one seat is used
            other.activate(key)
        self.assertIn("in use", str(e.exception))
        with self.assertRaises(ValueError):
            other.activate("AIFYN-AAAA-BBBB-CCCC-DDDD")
        nourl = LIC.IssuedLicence(os.path.join(self.tmp, "n.json"), public_key=self.pub, fp=lambda: FP)
        with self.assertRaises(ValueError) as e:                  # no cloud address configured yet
            nourl.activate(key)
        self.assertIn("not set", str(e.exception))
        import outbound
        self.assertEqual(outbound.recent()[0]["dest"], "aifyn_licence")
        self.assertNotIn(key, json.dumps(outbound.public()))


if __name__ == "__main__":
    unittest.main()
