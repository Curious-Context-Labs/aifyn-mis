# -*- coding: utf-8 -*-
"""P1-3: the FastAPI server answers exactly like the old standard-library server.
Run:  python _tests/test_server_parity.py

Starts both servers in this process on a throw-away copy of app/ with the synthetic books, sends the same
requests to both (pages, API reads, unknown paths, a foreign Host header, admin POSTs without the X-MIS header,
POST bodies) and compares status, the MIS's own headers and the body. Skips if FastAPI / uvicorn are missing."""
import http.client, json, os, re, shutil, socket, subprocess, sys, tempfile, threading, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
ROOT = os.path.dirname(APP)
HEADERS = ("Content-Type", "Content-Length", "Cache-Control", "X-Content-Type-Options")
MS = re.compile(rb'"ms": \d+')                    # /api/ask timing: differs from call to call

GETS = ["/", "/index.html", "/v2", "/v2/", "/new", "/companies", "/access", "/owner-setup", "/setup", "/telegram-setup",
        "/sheet-guide", "/sheet-guide/script", "/old", "/classic", "/api/version", "/api/meta", "/api/v2/meta",
        "/api/overview?c=all&from=2026-11-01&to=2026-11-20", "/api/v2/overview?c=1&from=2026-04-01&to=2026-11-20",
        "/api/aging?c=all", "/api/mgmt?c=1,2&mode=ytd", "/api/v2/mgmt/ratios?c=all&mode=ttm&cmp=ly",
        "/api/ux/parties?c=all&side=rec", "/api/ux/parties?c=all&side=bad", "/api/ux/party?c=1&side=rec",
        "/api/ask?c=all&q=sales%20this%20month", "/api/ask?c=all&q=kitna%20cash%20hai", "/api/v2/ask?c=1&q=Top+customers",
        "/api/list?c=all&kind=receivables&asof=2026-11-20", "/api/telegram/status", "/api/owner/settings",
        "/api/access/people", "/api/access/state", "/api/access/audit?limit=5", "/api/ledger?id=x",
        "/api/mgmt/stock?c=1", "/api/nope", "/nope", "/api/v2/nope", "/v2/../companies"]
POSTS = [("/api/sync/stop", {}, b""), ("/api/nope", {}, b""), ("/api/voice", {}, b""),
         ("/api/access/add", {}, b'{"name": "x"}'),                       # no X-MIS: 403
         ("/api/owner/settings", {}, b"{}"), ("/api/companies/remove", {}, b"{}"),
         ("/api/telegram/token", {}, b"{}"), ("/api/mgmt/stock", {}, b"{}"),
         ("/api/telegram/unknown", {"X-MIS": "1"}, b"{}"),                # unknown action: error JSON
         ("/api/access/unknown", {"X-MIS": "1"}, b'{"id": 0}'),
         ("/api/owner/unknown", {"X-MIS": "1"}, b"not json"),
         ("/api/mgmt/stock/fetch/stop", {"X-MIS": "1"}, b"{}")]


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class TestServerParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import fastapi, uvicorn  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("FastAPI / uvicorn not installed")
        cls.work = tempfile.mkdtemp(prefix="misparity_")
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
        import mis, web_app
        assert os.path.dirname(os.path.abspath(mis.__file__)) == copy
        cls.old = mis.MisServer(("127.0.0.1", 0), mis.Handler)
        cls.new = web_app.FastServer(0)
        for s in (cls.old, cls.new):
            threading.Thread(target=s.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        for s in (cls.old, cls.new):
            s.shutdown(); s.server_close()
        shutil.rmtree(cls.work, ignore_errors=True)

    def call(self, server, method, path, headers=None, body=None, host=None):
        port = server.server_address[1]
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=300)
        h = {"Host": host or f"127.0.0.1:{port}"}
        h.update(headers or {})
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        body = r.read()
        hdr = {k: r.getheader(k) for k in HEADERS}
        if MS.search(body):                          # timing removed, so the length is compared without it
            body = MS.sub(b'"ms": 0', body)
            hdr["Content-Length"] = str(len(body)) if hdr["Content-Length"] else None
        out = (r.status, hdr, body)
        c.close()
        return out

    def same(self, method, path, **kw):
        a = self.call(self.old, method, path, **kw)
        b = self.call(self.new, method, path, **kw)
        self.assertEqual(a[0], b[0], f"{method} {path}: status")
        self.assertEqual(a[1], b[1], f"{method} {path}: headers")
        self.assertEqual(a[2], b[2], f"{method} {path}: body")
        return b

    def test_gets(self):
        for p in GETS:
            with self.subTest(p=p):
                self.same("GET", p)
        self.assertEqual(self.same("GET", "/")[0], 200)
        self.assertEqual(self.same("GET", "/nope")[0], 404)

    def test_localhost_guard(self):
        for host in ("evil.example", "192.168.1.5:8766", "localhost:1", "localhost"):
            with self.subTest(host=host):
                r = self.same("GET", "/api/meta", host=host)
                self.assertEqual(r[0], 403 if "evil" in host or "192" in host else 200)
        self.assertEqual(self.same("POST", "/api/sync/stop", host="evil.example")[0], 403)

    def test_posts(self):
        for path, h, body in POSTS:
            with self.subTest(path=path):
                self.same("POST", path, headers=dict(h, **{"Content-Length": str(len(body))}), body=body)
        self.assertEqual(self.same("POST", "/api/access/add", body=b"{}", headers={"Content-Length": "2"})[0], 403)

    def raw(self, server, head, body=b"", wait=10):
        """Sends a hand-written request and returns the reply's first line ("" if the server closed the
        connection without replying). The body may be shorter than Content-Length: a server that tries to read
        the whole body would hang, and the socket timeout makes that a failure."""
        port = server.server_address[1]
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

    def test_oversized_body_not_read(self):
        # P2-0 (b): Content-Length over the route's limit -> answered at once, the body is never waited for
        for path, size in (("/api/owner/settings", 10 * 1024 * 1024), ("/api/access/add", 2 * 1024 * 1024),
                           ("/api/telegram/token", 64 * 1024), ("/api/voice", 16 * 1024 * 1024),
                           ("/api/sync/stop", 5 * 1024 * 1024)):
            head = (f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1:{{port}}\r\nX-MIS: 1\r\n"
                    f"Content-Length: {size}\r\nConnection: close\r\n\r\n")
            with self.subTest(path=path):
                a, b = self.raw(self.old, head, b"{}"), self.raw(self.new, head, b"{}")
                self.assertTrue(a.startswith("HTTP/1."), a)
                self.assertEqual(a.split(" ", 1)[1], b.split(" ", 1)[1])
        # same reply body as the old server for an over-limit Content-Length (the route sees no body)
        big = {"X-MIS": "1", "Content-Length": str(64 * 1024)}
        self.same("POST", "/api/owner/settings", headers=big, body=b"x" * (64 * 1024))

    def test_chunked_body_not_read(self):
        # P2-0 (b): no Content-Length (chunked, never finished) -> the route gets no body and answers at once
        head = ("POST /api/owner/unknown HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-MIS: 1\r\n"
                "Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n")
        b = self.raw(self.new, head, b"4\r\n{}{}\r\n")
        self.assertEqual(b.split(" ", 1)[1], "200 OK")

    def test_no_reply_is_not_500(self):
        # P2-0 (c): a route that raises (bad Content-Length) or sends nothing: the old server closes the
        # connection without a reply; FastAPI cannot, so it answers 204 No Content (never 500)
        head = ("POST /api/owner/settings HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-MIS: 1\r\n"
                "Content-Length: abc\r\nConnection: close\r\n\r\n")
        import contextlib, io
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.raw(self.old, head), "")
        # (uvicorn itself answers 400 to a non-numeric Content-Length before any route runs)
        import web_handler

        def boom(self):
            raise RuntimeError("route failed")
        orig = web_handler.Routes.do_GET, web_handler.Routes.do_POST
        web_handler.Routes.do_POST = boom                       # a route that raises
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                r = self.call(self.new, "POST", "/api/owner/settings", headers={"X-MIS": "1", "Content-Length": "2"},
                              body=b"{}")
        finally:
            web_handler.Routes.do_POST = orig[1]
        self.assertEqual(r[0], 204)
        web_handler.Routes.do_GET = lambda self: None          # a route that sends nothing
        try:
            r = self.call(self.new, "GET", "/api/meta")
        finally:
            web_handler.Routes.do_GET = orig[0]
        self.assertEqual((r[0], r[2], r[1]["Cache-Control"]), (204, b"", "no-store"))

    def test_other_methods_refused(self):
        # the old server answers 501 to methods it does not know (its body is an HTML error page)
        for m in ("PUT", "DELETE", "OPTIONS"):
            with self.subTest(m=m):
                self.assertEqual(self.call(self.old, m, "/api/meta")[0], 501)
                self.assertEqual(self.call(self.new, m, "/api/meta")[0], 501)


if __name__ == "__main__":
    unittest.main()
