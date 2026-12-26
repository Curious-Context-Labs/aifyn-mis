# -*- coding: utf-8 -*-
"""AiFyn-issued licences (WORKPLAN P2-5).

Admin creates a licence (client label, seats = PCs, companies, expiry) and gets a licence key once; the cloud keeps
only its hash. A PC activates with the key and a machine fingerprint (a hash; no names) and receives an install id,
an install secret and a signed licence file (Ed25519, private key env AIFYN_LICENCE_SIGNING_KEY). The app checks
the file offline; it refreshes it while it can reach the cloud (30-day grace without contact, then a warning)."""
import datetime as dt
import hashlib
import os
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .auth import issue_install, require_admin
from .signing import sign

KEY_RE = re.compile(r"^AIFYN(-[A-Z2-9]{4}){4}$")
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _khash(key):
    return hashlib.sha256(key.strip().upper().encode()).hexdigest()


def new_key():
    return "AIFYN-" + "-".join("".join(secrets.choice(ALPHABET) for _ in range(4)) for _ in range(4))


class NewLicence(BaseModel):
    client_label: str = Field(min_length=1, max_length=80)
    seats: int = Field(default=1, ge=1, le=100)
    companies: int = Field(default=0, ge=0, le=1000)          # 0 = no limit
    expires: dt.date


class Activate(BaseModel):
    key: str = Field(max_length=40)
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    app_version: str = Field(default="", max_length=40)


def _signing_key():
    k = os.environ.get("AIFYN_LICENCE_SIGNING_KEY") or ""
    if not k:
        raise HTTPException(503, "licence signing key not configured")
    return k


def licence_file(rec, lid, iid, fingerprint, today=None):
    today = today or dt.date.today()
    payload = {"kind": "aifyn-licence", "licence_id": lid[:16], "client": rec["label"], "install_id": iid,
               "fingerprint": fingerprint, "seats": int(rec["seats"]), "companies": int(rec["companies"]),
               "expires": rec["expires"], "issued_at": today.isoformat()}
    return sign(payload, _signing_key())


def router(store, require_install, today=lambda: dt.date.today()):
    r = APIRouter()

    @r.post("/api/admin/licences")
    def create(body: NewLicence, _=Depends(require_admin)):
        key = new_key()
        lid = _khash(key)
        store.hset(f"licence:{lid}", {"label": body.client_label, "seats": body.seats, "companies": body.companies,
                                      "expires": body.expires.isoformat(), "created": today().isoformat(),
                                      "revoked": "0"})
        store.sadd("licences", lid)
        return {"ok": True, "licence_key": key, "licence_id": lid[:16]}

    @r.get("/api/admin/licences")
    def listing(_=Depends(require_admin)):
        out = []
        for lid in sorted(store.smembers("licences")):
            rec = store.hgetall(f"licence:{lid}")
            out.append({"licence_id": lid[:16], "client_label": rec.get("label"), "seats": int(rec.get("seats", 0)),
                        "companies": int(rec.get("companies", 0)), "expires": rec.get("expires"),
                        "revoked": rec.get("revoked") == "1",
                        "activations": len(store.smembers(f"licence:{lid}:fps"))})
        return {"ok": True, "licences": out}

    @r.post("/api/admin/licences/{lid16}/revoke")
    def revoke(lid16: str, _=Depends(require_admin)):
        for lid in store.smembers("licences"):
            if lid[:16] == lid16:
                store.hset(f"licence:{lid}", {"revoked": "1"})
                return {"ok": True}
        raise HTTPException(404, "no such licence")

    @r.post("/api/licence/activate")
    def activate(body: Activate):
        key = body.key.strip().upper()
        if not KEY_RE.match(key):
            raise HTTPException(400, "that is not an AiFyn licence key")
        lid = _khash(key)
        rec = store.hgetall(f"licence:{lid}")
        if not rec:
            raise HTTPException(404, "licence key not found")
        if rec.get("revoked") == "1":
            raise HTTPException(403, "this licence has been stopped")
        if rec["expires"] < today().isoformat():
            raise HTTPException(403, f"this licence ended on {rec['expires']}")
        fps = store.smembers(f"licence:{lid}:fps")
        if body.fingerprint not in fps and len(fps) >= int(rec["seats"]):
            raise HTTPException(403, "all PCs for this licence are in use")
        _signing_key()                                    # refuse before creating anything
        store.sadd(f"licence:{lid}:fps", body.fingerprint)
        iid, secret = issue_install(store, {"licence": lid, "fingerprint": body.fingerprint})
        return {"ok": True, "install_id": iid, "install_secret": secret,
                "licence": licence_file(rec, lid, iid, body.fingerprint, today())}

    @r.post("/api/licence/refresh")
    def refresh(request: Request, iid=Depends(require_install)):
        inst = store.hgetall(f"install:{iid}")
        lid = inst.get("licence", "")
        rec = store.hgetall(f"licence:{lid}") if lid else {}
        if not rec:
            raise HTTPException(404, "no licence for this install")
        if rec.get("revoked") == "1":
            raise HTTPException(403, "this licence has been stopped")
        return {"ok": True, "licence": licence_file(rec, lid, iid, inst.get("fingerprint", ""), today())}

    return r
