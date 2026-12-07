# -*- coding: utf-8 -*-
"""P2-3: every call to outside the PC goes through outbound.py; /transparency shows them.
Run:  python _tests/test_outbound.py

- Static: no module except outbound.py (and the Tally connector / the app's own localhost checks, listed below
  with the reason) opens a network connection itself.
- outbound refuses unknown destinations and destinations without consent, and logs metadata only (never the URL,
  the token or the body) in a ring buffer of 500.
- /transparency and /api/transparency render on a copy of the app."""
import http.server, json, os, re, shutil, sys, tempfile, threading, unittest, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, HERE)
import consent, outbound  # noqa: E402

# module (relative to app/) -> why it may open a connection itself
ALLOWED = {
    "outbound.py": "the one place for calls to outside the PC",
    "connectors/tally/sync.py": "Tally connector: Tally's XML port on this PC / the office network (read-only)",
    "tally_connector.py": "old Tally connector (same, read-only)",
    "connector_panel.py": "old connector panel: Tally on this PC and the MIS's own port on 127.0.0.1",
    "mis.py": "checks whether the MIS already runs on its own port on 127.0.0.1",
    "web_core.py": "checks whether Tally's port answers (tally_reachable)",
    "web_app.py": "binds the server's listening socket on 127.0.0.1 (nothing outgoing)",
}
NET = re.compile(r"(?<!outbound\.)urlopen\(|create_connection\(|socket\.socket\(|\.connect_ex\(|http\.client|"
                 r"^\s*(import|from)\s+(httpx|requests|urllib3|aiohttp)\b|build_opener\(", re.M)


def app_modules():
    for root, dirs, files in os.walk(APP):
        dirs[:] = [d for d in dirs if d not in ("_tests", "data", "__pycache__", "models")]
        for f in files:
            if f.endswith(".py"):
                p = os.path.join(root, f)
                yield os.path.relpath(p, APP).replace(os.sep, "/"), p


class Static(unittest.TestCase):
    def test_no_other_module_connects_out(self):
        bad = {}
        for rel, p in app_modules():
            if rel in ALLOWED:
                continue
            src = open(p, encoding="utf-8").read()
            hits = sorted({m.group(0).strip() for m in NET.finditer(src)})
            if hits:
                bad[rel] = hits
        self.assertEqual(bad, {}, "network calls outside outbound.py")

    def test_features_use_outbound(self):
        for rel in ("telegram_bot.py", "whatsapp.py", "ops.py", "mis_qa.py"):
            self.assertIn("outbound.urlopen(", open(os.path.join(APP, rel), encoding="utf-8").read(), rel)

    def test_check_catches_a_direct_call(self):
        self.assertTrue(NET.search("    with urllib.request.urlopen(req) as r:"))
        self.assertTrue(NET.search("import httpx\n"))
        self.assertFalse(NET.search("c = sqlite3.connect(path)"))
        self.assertFalse(NET.search("with outbound.urlopen(\"sheet\", req) as r:"))


class Echo(http.server.ThreadingHTTPServer):
    def __init__(self):
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(n)
                b = b'{"ok": true, "result": {"username": "x"}}'
                self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers()
                self.wfile.write(b)
        super().__init__(("127.0.0.1", 0), H)
        threading.Thread(target=self.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server_address[1]}"


class Registry(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="misout_")
        self.c = consent.use(os.path.join(self.tmp, "consent.json"))
        outbound._LOG.clear()

    def tearDown(self):
        consent.use(os.path.join(APP, "data", "consent.json"))
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_refusals(self):
        with self.assertRaises(outbound.NotAllowed):
            outbound.urlopen("example", "http://127.0.0.1:9/")
        with self.assertRaises(outbound.NotAllowed):
            outbound.urlopen("telegram", "http://127.0.0.1:9/")
        self.assertEqual(outbound.recent()[0]["error"], "no consent")

    def test_metadata_only_log(self):
        srv = Echo()
        try:
            self.c.set({"telegram": True})
            secret = "123456789:AAsecret-token-never-logged"
            body = json.dumps({"chat_id": 98765, "text": "Sales ₹12,34,567 for Acme Trading"}).encode()
            req = urllib.request.Request(f"{srv.base}/bot{secret}/sendMessage", data=body)
            with outbound.urlopen("telegram", req, timeout=10) as r:
                got = r.read()
            row = outbound.recent()[0]
            self.assertEqual((row["dest"], row["ok"], row["bytes_out"], row["bytes_in"]),
                             ("telegram", True, len(body), len(got)))
            dump = json.dumps(outbound.public(), ensure_ascii=False)
            for s in (secret, "98765", "12,34,567", "Acme", srv.base, "sendMessage"):
                self.assertNotIn(s, dump)
            self.c.set({"telegram": False})
            with self.assertRaises(outbound.NotAllowed):
                outbound.urlopen("telegram", req, timeout=10)
            # getMe-style call that sends no business data may skip the consent check
            with outbound.urlopen("telegram", urllib.request.Request(f"{srv.base}/bot{secret}/getMe", data=b"{}"),
                                  timeout=10, check_consent=False) as r:
                r.read()
            for i in range(outbound.MAX_LOG + 20):                  # ring buffer keeps the last 500
                outbound._record("sheet", i, 0, True)
            self.assertEqual(len(outbound.recent()), outbound.MAX_LOG)
            self.assertEqual(outbound.recent()[0]["bytes_out"], outbound.MAX_LOG + 19)
        finally:
            srv.shutdown()

    def test_failure_logged(self):
        self.c.set({"sheet": True})
        with self.assertRaises(OSError):
            outbound.urlopen("sheet", "http://127.0.0.1:9/exec", timeout=2)
        row = outbound.recent()[0]
        self.assertFalse(row["ok"])
        self.assertTrue(row["error"])


class Page(unittest.TestCase):
    def test_transparency_renders(self):
        import books
        u = books.url()
        with urllib.request.urlopen(u + "/transparency", timeout=60) as r:
            page = r.read().decode()
        self.assertIn("What leaves this PC", page)
        with urllib.request.urlopen(u + "/api/transparency", timeout=60) as r:
            d = json.loads(r.read())
        self.assertEqual({x["key"] for x in d["destinations"]}, set(outbound.DESTINATIONS))
        self.assertEqual(len(d["consent"]["features"]), len(consent.FEATURES))
        self.assertIsInstance(d["calls"], list)
        with urllib.request.urlopen(u + "/owner-setup", timeout=60) as r:
            self.assertIn('href="/transparency"', r.read().decode())


if __name__ == "__main__":
    unittest.main()
