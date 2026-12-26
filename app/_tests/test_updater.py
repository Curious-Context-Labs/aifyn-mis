# -*- coding: utf-8 -*-
"""P2-7: signed updates with rollback.
Run:  python _tests/test_updater.py

With a key pair made in the test and a local HTTP server standing in for the cloud and the package store: a good
update applies; a bad signature, a bad sha256 and a failing self-test all leave or restore the old version; pin and
roll back work; nothing is fetched without the owner's tick; a real release of this app passes its own self-test
from a version folder with the data outside it (AIFYN_DATA_DIR)."""
import base64, http.server, io, json, os, shutil, sys, tempfile, threading, unittest, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
ROOT = os.path.dirname(APP)
sys.path.insert(0, APP)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import consent, launcher, outbound, updater as UP  # noqa: E402

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    import build_release as BR
except ImportError:
    Ed25519PrivateKey = None

GOOD = "import sys\nsys.exit(0)\n"
BAD = "import sys\nsys.exit(1)\n"


def keypair():
    k = Ed25519PrivateKey.generate()
    priv = base64.b64encode(k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                            serialization.NoEncryption())).decode()
    pub = base64.b64encode(k.public_key().public_bytes(serialization.Encoding.Raw,
                                                       serialization.PublicFormat.Raw)).decode()
    return priv, pub


def fake_app(folder, version, mis=GOOD):
    os.makedirs(folder, exist_ok=True)
    open(os.path.join(folder, "mis.py"), "w").write(mis)
    open(os.path.join(folder, "version.py"), "w").write(f'VERSION = "{version}"\n')
    return folder


class Cloud(http.server.ThreadingHTTPServer):
    """GET /api/update/check -> {manifest, url}; GET /pkg.zip -> the package bytes. Counts requests."""
    def __init__(self):
        self.manifest, self.zip, self.hits = None, b"", []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.hits.append(self.path.split("?")[0])
                if self.path.startswith("/api/update/check"):
                    b = json.dumps({"ok": True, "manifest": outer.manifest,
                                    "url": f"{outer.base}/pkg.zip"}).encode()
                elif self.path == "/pkg.zip":
                    b = outer.zip
                else:
                    self.send_response(404); self.end_headers(); return
                self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers()
                self.wfile.write(b)
        super().__init__(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.server_address[1]}"
        threading.Thread(target=self.serve_forever, daemon=True).start()


@unittest.skipIf(Ed25519PrivateKey is None, "cryptography not installed")
class Updates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.priv, cls.pub = keypair()
        cls.cloud = Cloud()

    @classmethod
    def tearDownClass(cls):
        cls.cloud.shutdown()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="misupd_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "root")
        fake_app(os.path.join(self.root, "versions", "0.1.0"), "0.1.0")
        launcher.save_state(self.root, {"current": "0.1.0"})
        self.c = consent.use(os.path.join(self.tmp, "consent.json"))
        self.addCleanup(consent.use, os.path.join(APP, "data", "consent.json"))
        self.c.set({"updates": True})
        self.up = UP.Updater(self.root, cloud_url=lambda: self.cloud.base, public_key=self.pub,
                             current_version="0.1.0")
        self.cloud.hits.clear()

    def publish(self, version, mis=GOOD, key=None, channel="stable", tamper_zip=False):
        src = fake_app(os.path.join(self.tmp, "src-" + version), version, mis)
        zp, mp = BR.build(key or self.priv, channel=channel, app=src, out=os.path.join(self.tmp, "dist"))
        self.cloud.zip = open(zp, "rb").read() + (b"x" if tamper_zip else b"")
        self.cloud.manifest = json.load(open(mp))

    def test_good_update_applies(self):
        self.publish("0.2.0")
        self.assertEqual(self.up.check_and_stage(), "0.2.0")
        self.assertEqual(self.up.state()["pending"], "0.2.0")
        self.assertEqual(launcher.switch_pending(self.root), "switched")      # real self-test of the fake app
        s = launcher.read_state(self.root)
        self.assertEqual((s["current"], s["previous"], s["pending"]), ("0.2.0", "0.1.0", None))
        self.assertEqual(outbound.recent()[0]["dest"], "aifyn_updates")
        # a third version: only one previous version is kept
        self.up.version = "0.2.0"
        self.publish("0.3.0")
        self.assertEqual(self.up.check_and_stage(), "0.3.0")
        self.assertEqual(launcher.switch_pending(self.root), "switched")
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "versions"))), ["0.2.0", "0.3.0"])

    def test_bad_signature_leaves_old(self):
        other, _ = keypair()
        self.publish("0.2.0", key=other)
        with self.assertRaises(UP.UpdateError):
            self.up.check_and_stage()
        self.assertIsNone(self.up.state()["pending"])
        self.assertFalse(os.path.exists(os.path.join(self.root, "versions", "0.2.0")))
        self.assertNotIn("/pkg.zip", self.cloud.hits)                  # nothing downloaded

    def test_bad_sha256_leaves_old(self):
        self.publish("0.2.0", tamper_zip=True)
        with self.assertRaises(UP.UpdateError) as e:
            self.up.check_and_stage()
        self.assertIn("sha256", str(e.exception))
        self.assertIsNone(self.up.state()["pending"])
        self.assertEqual(os.listdir(os.path.join(self.root, "versions")), ["0.1.0"])

    def test_failing_self_test_restores_old(self):
        self.publish("0.2.0", mis=BAD)
        self.assertEqual(self.up.check_and_stage(), "0.2.0")
        self.assertEqual(launcher.switch_pending(self.root), "rolled back")
        s = launcher.read_state(self.root)
        self.assertEqual((s["current"], s["pending"]), ("0.1.0", None))
        self.assertEqual(s["last_failure"]["version"], "0.2.0")

    def test_pin_and_rollback(self):
        self.publish("0.2.0")
        self.up.check_and_stage()
        launcher.switch_pending(self.root)
        self.up.version = "0.2.0"
        self.up.rollback()
        self.assertEqual(launcher.switch_pending(self.root), "switched")
        s = launcher.read_state(self.root)
        self.assertEqual((s["current"], s["pinned"]), ("0.1.0", "0.1.0"))
        self.publish("0.3.0")
        self.assertIsNone(self.up.check())                              # pinned: no update
        with self.assertRaises(ValueError):
            self.up.pin("9.9.9")                                        # not installed
        self.up.pin("0.2.0")                                            # pin forward to an installed version
        self.assertEqual(launcher.switch_pending(self.root), "switched")
        self.assertEqual(launcher.read_state(self.root)["current"], "0.2.0")
        self.up.pin(None)
        self.up.version = "0.2.0"
        self.assertEqual(self.up.check()["version"], "0.3.0")           # follows the channel again

    def test_no_consent_no_network_and_not_installed(self):
        self.c.set({"updates": False})
        self.publish("0.2.0")
        self.assertIsNone(self.up.check())
        self.assertEqual(self.cloud.hits, [])
        p = UP.Updater("", cloud_url=lambda: self.cloud.base).public()
        self.assertFalse(p["enabled"])

    def test_unsafe_package_refused(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("mis.py", GOOD)
            z.writestr("../evil.py", "x")
        b = buf.getvalue()
        import hashlib
        with self.assertRaises(UP.UpdateError):
            self.up.stage({"version": "0.2.0", "sha256": hashlib.sha256(b).hexdigest()}, b)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "root", "evil.py")))

    def test_real_release_self_test(self):
        """This app, packed by tools/build_release.py, staged and self-tested with the data outside the folder."""
        import books
        zp, mp = BR.build(self.priv, app=APP, out=os.path.join(self.tmp, "dist"), version="0.2.0")
        names = zipfile.ZipFile(zp).namelist()
        self.assertIn("mis.py", names)
        self.assertFalse([n for n in names if n.startswith(("data/", "_tests/")) or "__pycache__" in n])
        m = self.up.verify_manifest(json.load(open(mp)))
        self.up.stage(m, open(zp, "rb").read())
        data = os.path.join(self.tmp, "data")
        os.makedirs(data)
        shutil.copy2(books.DB, os.path.join(data, "mis_warehouse.db"))
        env = dict(os.environ, AIFYN_DATA_DIR=data, AIFYN_INSTALL_ROOT=self.root)
        env.pop("MIS_TELEGRAM_TOKEN", None)
        self.assertTrue(launcher.self_test(self.root, "0.2.0", env=env))
        self.assertFalse(os.path.exists(os.path.join(self.root, "versions", "0.2.0", "data", "mis_warehouse.db")))
        self.assertTrue(os.path.exists(os.path.join(data, "mis_warehouse.db")))


if __name__ == "__main__":
    unittest.main()
