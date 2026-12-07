# -*- coding: utf-8 -*-
"""The AiFyn cloud as one FastAPI app (Vercel Python function; region bom1 = Mumbai). WORKPLAN P2-4.
Later tasks add routers here: licence (P2-5), heartbeat (P2-6), updates (P2-7), relay (P3), AI (P4)."""
import time

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from . import VERSION
from .auth import install_from_request, require_admin
from .logs import get_logger
from .store import store_from_env

log = get_logger("aifyn.cloud")


def create_app(store=None, today=None, clock=None, telegram=None, relay_wait=None, sleep=None, whatsapp=None,
               ai_client=None):
    store = store if store is not None else store_from_env()
    app = FastAPI(title="AiFyn cloud", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store
    if store.kind == "memory":
        log.warning("using the in-memory store (set KV_REST_API_URL / KV_REST_API_TOKEN for Upstash)")

    @app.middleware("http")
    async def access_log(request: Request, call_next):
        t = time.time()
        try:
            resp = await call_next(request)
        except Exception as ex:                  # never the body or the query string
            log.error("%s %s -> 500 %s", request.method, request.url.path, type(ex).__name__)
            return JSONResponse({"ok": False, "error": "internal error"}, status_code=500)
        route = request.scope.get("route")
        path = getattr(route, "path", None) or "(no route)"
        log.info("%s %s -> %s %dms", request.method, path, resp.status_code, (time.time() - t) * 1000)
        return resp

    @app.get("/api/health")
    def health():
        return {"ok": True, "service": "aifyn-cloud", "version": VERSION, "store": store.kind}

    def install(request: Request):
        iid = install_from_request(store, request)
        if not iid:
            raise HTTPException(401, "install token required")
        return iid

    app.state.require_install = install
    from . import licence
    app.include_router(licence.router(store, install, **({"today": today} if today else {})))
    from . import heartbeat, updates
    app.include_router(updates.router(store))
    from . import relay
    kw = {k: v for k, v in (("clock", clock), ("wait", relay_wait), ("sleep", sleep)) if v is not None}
    from .whatsapp import WhatsAppRelay
    wa = WhatsAppRelay(store, sender=whatsapp, **({"clock": clock} if clock else {}))
    rr = relay.router(store, install, telegram=telegram, whatsapp=wa, **kw)
    wa.attach(rr.state)
    app.state.relay = rr.state
    app.include_router(rr)
    app.include_router(wa.router())
    app.include_router(heartbeat.router(store, install, **({"clock": clock} if clock else {})))
    from . import ai
    akw = {"clock": clock} if clock else {}
    if ai_client is not None:
        akw["client_factory"] = lambda: ai_client
    app.include_router(ai.router(store, install, **akw))

    @app.get("/api/admin/ping")
    def admin_ping(_=Depends(require_admin)):
        return {"ok": True}

    @app.get("/api/install/ping")
    def install_ping(iid=Depends(install)):
        return {"ok": True, "install_id": iid}

    return app
