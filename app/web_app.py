# -*- coding: utf-8 -*-
"""FastAPI server for the MIS (WORKPLAN P1-3): the same routes, status codes, headers and bodies as the old
standard-library server, because every request goes through the same Routes object (web_handler.py).
uvicorn listens on 127.0.0.1 only; the localhost guard and the X-MIS header check on admin POSTs stay in Routes."""
import os
import socket
import threading
import traceback
import uvicorn
from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from web_handler import Routes, body_limit, response_headers

# no /docs, /redoc or /openapi.json: the server answers only the MIS's own routes
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def _reply(code, b, ctype, extra=()):
    return Response(content=b, status_code=code, headers=dict(list(response_headers(ctype, len(b))) + list(extra)))


async def _read_body(request, limit):
    """The POST body, read only as far as the route would read it (WORKPLAN P2-0). The routes read exactly
    Content-Length bytes when it is between 1 and their limit, otherwise nothing; so a bigger Content-Length,
    or none at all (e.g. chunked), is never read into memory, and reading stops at Content-Length."""
    try:
        n = int(request.headers.get("content-length") or 0)
    except ValueError:
        return b""
    if n <= 0 or n > limit:
        return b""
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) >= n:
            break
    return bytes(buf[:n])


def _run_route(r, method):
    """Runs one route. The old server closed the connection without a reply when a route raised or sent
    nothing; uvicorn cannot do that (it would send 500), so that case answers 204 No Content (WORKPLAN P2-0)."""
    try:
        getattr(r, method)()
    except Exception:
        traceback.print_exc()
        r.reply = None
    if r.reply is None:
        r.reply = (204, b"", "text/plain")


@app.api_route("/{path:path}", methods=["GET", "POST"])
async def mis_route(request: Request, path: str):
    body = await _read_body(request, body_limit(request.scope["path"])) if request.method == "POST" else b""
    # the raw request target, exactly as the old server saw it (Routes parses path and query itself)
    raw = request.scope.get("raw_path") or request.scope["path"].encode("utf-8")
    target = raw.decode("latin-1") + ("?" + request.scope["query_string"].decode("latin-1")
                                      if request.scope.get("query_string") else "")
    r = Routes(target, request.headers, lambda n: body[:n], peer=request.client.host if request.client else "")
    # the routes are ordinary blocking code (SQLite, Tally): run them in a worker thread, as the old server did
    await run_in_threadpool(_run_route, r, "do_GET" if request.method == "GET" else "do_POST")
    code, b, ctype = r.reply
    if code == 204:
        return Response(status_code=204, headers={k: v for k, v in response_headers(ctype, 0)
                                                  if k != "Content-Length"})
    return _reply(code, b, ctype, r.extra_headers)


@app.api_route("/{path:path}", methods=["HEAD", "PUT", "DELETE", "PATCH", "OPTIONS"])
async def unsupported(path: str):
    # the old server answered 501 to every other method (so no CORS pre-flight ever succeeds)
    return _reply(501, b"unsupported method", "text/plain")


def bind_socket(port, host="127.0.0.1"):
    """A listening socket on host:port (127.0.0.1; 0.0.0.0 only with office-network access, P5-2); OSError if
    the port is taken.
    Windows quirk: SO_REUSEADDR there lets a SECOND program bind the same port, so bind exclusively instead
    (same as MisServer in mis.py)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name != "nt":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        s.bind((host, port))
        s.listen(128)
    except OSError:
        s.close()
        raise
    return s


class FastServer:
    """uvicorn on one bound socket, with the same calls as the old http.server
    (server_address, serve_forever, shutdown, server_close)."""

    def __init__(self, port, host="127.0.0.1"):
        self.socket = bind_socket(port, host)
        self.server_address = self.socket.getsockname()
        self.server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, server_header=False,
                                                    lifespan="off"))
        self._done = threading.Event()

    def serve_forever(self):
        try:
            self.server.run(sockets=[self.socket])
        finally:
            self._done.set()

    def shutdown(self):
        self.server.should_exit = True
        self._done.wait(15)

    def server_close(self):
        self.socket.close()
