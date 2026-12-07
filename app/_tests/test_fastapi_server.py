# -*- coding: utf-8 -*-
"""P2-9 (a): the FastAPI server on its own – every status, header, guard and size limit that only
test_server_parity.py checked so far (by comparing with the old standard-library server), written down as fixed
expectations so the parity test (and the old server) can be retired once the installer bundles FastAPI.
The expected values are what both servers answered on 7 Dec 2026. JSON bodies of the read endpoints are covered
by the snapshot tests; this file covers pages, error replies, headers, the localhost guard, admin POSTs, body
limits and methods.
Run:  python _tests/test_fastapi_server.py      (skips if FastAPI / uvicorn are missing)"""
import contextlib, http.client, io, json, os, shutil, socket, subprocess, sys, tempfile, threading, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
ROOT = os.path.dirname(APP)
HTML, TEXT, JSON = "text/html; charset=utf-8", "text/plain; charset=utf-8", "application/json; charset=utf-8"

PAGES = {"/": HTML, "/index.html": HTML, "/v2": HTML, "/v2/": HTML, "/new": HTML, "/companies": HTML,
         "/access": HTML, "/owner-setup": HTML, "/setup": HTML, "/telegram-setup": HTML, "/sheet-guide": TEXT,
         "/sheet-guide/script": TEXT, "/old": HTML, "/classic": HTML}
SAME_PAGE = [("/", "/index.html"), ("/v2", "/v2/"), ("/v2", "/new"), ("/owner-setup", "/setup"), ("/old", "/classic")]
API_200 = ["/api/version", "/api/meta", "/api/v2/meta", "/api/overview?c=all&from=2026-11-01&to=2026-11-20",
           "/api/v2/overview?c=1&from=2026-04-01&to=2026-11-20", "/api/aging?c=all", "/api/mgmt?c=1,2&mode=ytd",
           "/api/v2/mgmt/ratios?c=all&mode=ttm&cmp=ly", "/api/ux/parties?c=all&side=rec",
           "/api/ask?c=all&q=sales%20this%20month", "/api/ask?c=all&q=kitna%20cash%20hai",
           "/api/v2/ask?c=1&q=Top+customers", "/api/list?c=all&kind=receivables&asof=2026-11-20",
           "/api/telegram/status", "/api/owner/settings", "/api/access/people", "/api/access/state",
           "/api/access/audit?limit=5", "/api/mgmt/stock?c=1"]
API_ERRORS = {"/api/ux/parties?c=all&side=bad": {"error": "side must be rec or pay"},
              "/api/ux/party?c=1&side=rec": {"error": "side and id needed"}}
NOT_FOUND = ["/api/nope", "/nope", "/api/v2/nope", "/v2/../companies"]
# (path, headers, body) -> (status, exact body)
POSTS = [("/api/sync/stop", {}, b"", 200, b'{"stopping": true}'),
         ("/api/nope", {}, b"", 404, b"not found"),
         ("/api/voice", {}, b"", 200, b'{"ok": false, "error": "no audio"}'),
         ("/api/access/add", {}, b'{"name": "x"}', 403, b"forbidden"),          # admin POST without X-MIS
         ("/api/owner/settings", {}, b"{}", 403, b"forbidden"),
         ("/api/companies/remove", {}, b"{}", 403, b"forbidden"),
         ("/api/telegram/token", {}, b"{}", 403, b"forbidden"),
         ("/api/mgmt/stock", {}, b"{}", 403, b"forbidden"),
         ("/api/telegram/unknown", {"X-MIS": "1"}, b"{}", 200, b'{"ok": false, "error": "unknown action"}'),
         ("/api/access/unknown", {"X-MIS": "1"}, b'{"id": 0}', 200, b'{"ok": false, "error": "unknown action"}'),
         ("/api/owner/unknown", {"X-MIS": "1"}, b"not json", 200,
          b'{"ok": false, "error": "Expecting value: line 1 column 1 (char 0)", '
          b'"message": "Expecting value: line 1 column 1 (char 0)"}'),
         ("/api/mgmt/stock/fetch/stop", {"X-MIS": "1"}, b"{}", 200, b'{"ok": true}')]


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class TestFastApiServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import fastapi, uvicorn  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("FastAPI / uvicorn not installed")
        cls.work = tempfile.mkdtemp(prefix="misfastapi_")
        copy = os.path.join(cls.work, "app")
        shutil.copytree(APP, copy, ignore=shutil.ignore_patterns("data", "models", "_backup*", "tally_exports",
                                                                 "__pycache__", "_tests", "*.log"))
        os.makedirs(os.path.join(copy, "data"))
        subprocess.run([sys.executable, os.path.join(ROOT, "tools", "make_fixture_db.py"),
                        os.path.join(copy, "data", "mis_warehouse.db")], check=True, stdout=subprocess.DEVNULL)
        cfg = json.load(open(os.path.join(APP, "config.json"), encoding="utf-8"))
        cfg.update(db_path="data/mis_warehouse.db", auto_sync_minutes=0, today_override="2026-11-20", ollama="off",
                   tally_default_port=_free_port(), voice="off", server_port=_free_port())
        json.dump(cfg, open(os.path.join(copy, "config.json"), "w", encoding="utf-8"), indent=1)
        os.environ.pop("MIS_TELEGRAM_TOKEN", None)
        sys.path.insert(0, copy)
        import web_app
        assert os.path.dirname(os.path.abspath(web_app.__file__)) == copy
        cls.srv = web_app.FastServer(0)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()
        shutil.rmtree(cls.work, ignore_errors=True)

    def call(self, method, path, headers=None, body=None, host=None):
        port = self.srv.server_address[1]
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=300)
        h = {"Host": host or f"127.0.0.1:{port}"}
        h.update(headers or {})
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        out = (r.status, {k.lower(): v for k, v in r.getheaders()}, r.read())
        c.close()
        return out

    def check_headers(self, h, body, ctype):
        self.assertEqual(h.get("content-type"), ctype)
        self.assertEqual(h.get("content-length"), str(len(body)))
        self.assertEqual(h.get("cache-control"), "no-store")
        self.assertEqual(h.get("x-content-type-options"), "nosniff")
        self.assertNotIn("server", h)                          # uvicorn's Server header is off

    def test_pages(self):
        bodies = {}
        for p, ctype in PAGES.items():
            with self.subTest(p=p):
                code, h, body = self.call("GET", p)
                self.assertEqual(code, 200)
                self.check_headers(h, body, ctype)
                self.assertGreater(len(body), 1000)
                if ctype == HTML:
                    self.assertIn(b"<html", body[:2000].lower())
                bodies[p] = body
        for a, b in SAME_PAGE:
            self.assertEqual(bodies[a], bodies[b], (a, b))

    def test_api_reads(self):
        for p in API_200:
            with self.subTest(p=p):
                code, h, body = self.call("GET", p)
                self.assertEqual(code, 200)
                self.check_headers(h, body, JSON)
                self.assertIsInstance(json.loads(body), dict)
        for p, want in API_ERRORS.items():
            with self.subTest(p=p):
                code, h, body = self.call("GET", p)
                self.assertEqual((code, json.loads(body)), (200, want))
        # a route that raises inside answers 200 with an error JSON (as before), never 500
        with contextlib.redirect_stderr(io.StringIO()):
            code, h, body = self.call("GET", "/api/ledger?id=x")
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(body)["error"].startswith("ValueError"))

    def test_not_found(self):
        for p in NOT_FOUND:
            with self.subTest(p=p):
                code, h, body = self.call("GET", p)
                self.assertEqual((code, body), (404, b"not found"))
                self.check_headers(h, body, "text/plain")

    def test_no_framework_routes(self):
        for p in ("/docs", "/redoc", "/openapi.json"):
            with self.subTest(p=p):
                self.assertEqual(self.call("GET", p)[0], 404)

    def test_localhost_guard(self):
        for host, want in (("evil.example", 403), ("192.168.1.5:8766", 403), ("localhost:1", 200),
                           ("localhost", 200)):
            with self.subTest(host=host):
                code, h, body = self.call("GET", "/api/meta", host=host)
                self.assertEqual(code, want)
                if want == 403:
                    self.assertEqual(body, b"forbidden")
                    self.check_headers(h, body, "text/plain")
        self.assertEqual(self.call("POST", "/api/sync/stop", host="evil.example",
                                   headers={"Content-Length": "0"}, body=b"")[:3:2], (403, b"forbidden"))

    def test_posts(self):
        for path, h, body, code, want in POSTS:
            with self.subTest(path=path):
                r = self.call("POST", path, headers=dict(h, **{"Content-Length": str(len(body))}), body=body)
                self.assertEqual((r[0], r[2]), (code, want))
                self.check_headers(r[1], r[2], "text/plain" if code != 200 else JSON)
        self.assertEqual(self.call("POST", "/api/access/add", body=b"{}", headers={"Content-Length": "2"})[0], 403)

    def raw(self, head, body=b"", wait=10):
        """Sends a hand-written request and returns the reply's first line. The body may be shorter than
        Content-Length: a server that tried to read the whole body would hang, and the timeout fails the test."""
        port = self.srv.server_address[1]
        s = socket.create_connection(("127.0.0.1", port), timeout=wait)
        try:
            s.sendall(head.replace("{port}", str(port)).encode("latin-1") + body)
            data = b""
            while b"\r\n" not in data:
                part = s.recv(4096)
                if not part:
                    break
                data += part
            return data.split(b"\r\n")[0].decode("latin-1")
        finally:
            s.close()

    def test_body_limits(self):
        import web_handler
        self.assertEqual(web_handler.body_limit("/api/voice"), 15 * 1024 * 1024)
        self.assertEqual(web_handler.body_limit("/api/access/add"), 1024 * 1024 - 1)
        self.assertEqual(web_handler.body_limit("/api/lan/login"), 4095)
        for p in ("/api/telegram/token", "/api/owner/settings", "/api/companies/remove", "/api/mgmt/stock",
                  "/api/mgmt/stock/fetch", "/api/mgmt/stock/fetch/stop"):
            self.assertEqual(web_handler.body_limit(p), 64 * 1024 - 1, p)
        self.assertEqual(web_handler.body_limit("/api/sync/stop"), 0)

    def test_oversized_body_not_read(self):
        # P2-0 (b): Content-Length over the route's limit -> answered at once, the body is never waited for
        for path, size, want in (("/api/owner/settings", 10 * 1024 * 1024, "200 OK"),
                                 ("/api/access/add", 2 * 1024 * 1024, "200 OK"),
                                 ("/api/telegram/token", 64 * 1024, "200 OK"),
                                 ("/api/voice", 16 * 1024 * 1024, "200 OK"),
                                 ("/api/sync/stop", 5 * 1024 * 1024, "200 OK")):
            head = (f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1:{{port}}\r\nX-MIS: 1\r\n"
                    f"Content-Length: {size}\r\nConnection: close\r\n\r\n")
            with self.subTest(path=path):
                self.assertEqual(self.raw(head, b"{}").split(" ", 1)[1], want)
        # an over-limit body: the route sees no body at all
        r = self.call("POST", "/api/owner/settings", headers={"X-MIS": "1", "Content-Length": str(64 * 1024)},
                      body=b"x" * (64 * 1024))
        self.assertEqual(r[0], 200)
        self.check_headers(r[1], r[2], JSON)

    def test_chunked_body_not_read(self):
        # P2-0 (b): no Content-Length (chunked, never finished) -> the route gets no body and answers at once
        head = ("POST /api/owner/unknown HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-MIS: 1\r\n"
                "Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n")
        self.assertEqual(self.raw(head, b"4\r\n{}{}\r\n").split(" ", 1)[1], "200 OK")

    def test_bad_content_length(self):
        # uvicorn answers 400 to a non-numeric Content-Length before any route runs (never 500)
        head = ("POST /api/owner/settings HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-MIS: 1\r\n"
                "Content-Length: abc\r\nConnection: close\r\n\r\n")
        line = self.raw(head)
        self.assertTrue(line.startswith("HTTP/1.1 4"), line)

    def test_no_reply_is_not_500(self):
        # P2-0 (c): a route that raises or sends nothing answers 204 No Content (never 500)
        import web_handler

        def boom(self):
            raise RuntimeError("route failed")
        orig = web_handler.Routes.do_GET, web_handler.Routes.do_POST
        web_handler.Routes.do_POST = boom
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                r = self.call("POST", "/api/owner/settings", headers={"X-MIS": "1", "Content-Length": "2"}, body=b"{}")
        finally:
            web_handler.Routes.do_POST = orig[1]
        self.assertEqual(r[0], 204)
        web_handler.Routes.do_GET = lambda self: None
        try:
            r = self.call("GET", "/api/meta")
        finally:
            web_handler.Routes.do_GET = orig[0]
        self.assertEqual((r[0], r[2], r[1].get("cache-control")), (204, b"", "no-store"))

    def test_other_methods_refused(self):
        # 501 to every other method, so no CORS pre-flight ever succeeds
        for m in ("PUT", "DELETE", "OPTIONS", "PATCH"):
            with self.subTest(m=m):
                code, h, body = self.call(m, "/api/meta")
                self.assertEqual((code, body), (501, b"unsupported method"))
                self.assertNotIn("access-control-allow-origin", h)


if __name__ == "__main__":
    unittest.main()
