# -*- coding: utf-8 -*-
"""Admin and install authentication (WORKPLAN P2-4).

- Admin: "Authorization: Bearer <AIFYN_ADMIN_TOKEN>". Without the env var every admin call is refused (503).
- Install: "Authorization: Bearer <install id>.<install secret>", issued at licence activation (P2-5). The cloud
  keeps only sha256(secret) under install:<id>."""
import hashlib
import hmac
import os
import secrets
import time

from fastapi import HTTPException, Request


def _bearer(request):
    h = request.headers.get("authorization") or ""
    return h[7:].strip() if h[:7].lower() == "bearer " else ""


def _hash(secret):
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def require_admin(request: Request):
    want = os.environ.get("AIFYN_ADMIN_TOKEN") or ""
    if not want:
        raise HTTPException(503, "admin token not configured")
    if not hmac.compare_digest(_bearer(request).encode(), want.encode()):
        raise HTTPException(401, "admin token required")
    return True


def issue_install(store, extra=None):
    """New install id + secret. Returns (install_id, secret); only the secret's hash is stored."""
    iid = "in_" + secrets.token_hex(8)
    secret = secrets.token_urlsafe(32)
    rec = {"secret_hash": _hash(secret), "created": str(int(time.time()))}
    rec.update({k: str(v) for k, v in (extra or {}).items()})
    store.hset(f"install:{iid}", rec)
    store.sadd("installs", iid)
    return iid, secret


def install_from_request(store, request):
    """The install id for a valid install bearer token, else None."""
    tok = _bearer(request)
    iid, _, secret = tok.partition(".")
    if not iid.startswith("in_") or not secret:
        return None
    rec = store.hgetall(f"install:{iid}")
    if not rec or rec.get("disabled") == "1":
        return None
    return iid if hmac.compare_digest(rec.get("secret_hash", ""), _hash(secret)) else None
