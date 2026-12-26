# -*- coding: utf-8 -*-
"""Update checks (WORKPLAN P2-7). The release machine signs a manifest (tools/build_release.py, key
AIFYN_UPDATE_SIGNING_KEY) and uploads the zip (Vercel Blob or any HTTPS URL); the admin publishes manifest + URL per
channel. PCs ask GET /api/update/check?version=&channel= and verify the signature and sha256 themselves, so the
cloud only stores and hands out what was published (it keeps no data about the PC beyond the request)."""
import base64
import json
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .auth import require_admin

CHANNELS = ("stable", "pilot")


def _vt(v):
    try:
        return tuple(int(x) for x in str(v).split("."))
    except ValueError:
        return (-1,)


class Publish(BaseModel):
    manifest: dict
    url: str = Field(max_length=1000, pattern=r"^https://")


def _payload(doc):
    try:
        p = json.loads(base64.urlsafe_b64decode(doc["payload"] + "=" * (-len(doc["payload"]) % 4)))
    except (KeyError, TypeError, ValueError):
        raise HTTPException(422, "manifest is not a signed AiFyn document")
    if p.get("kind") != "aifyn-update" or p.get("channel") not in CHANNELS or _vt(p.get("version")) == (-1,):
        raise HTTPException(422, "manifest payload is not an AiFyn update")
    return p


def router(store):
    r = APIRouter()

    @r.post("/api/admin/update/publish")
    def publish(body: Publish, _=Depends(require_admin)):
        p = _payload(body.manifest)
        store.set(f"upd:{p['channel']}", json.dumps({"manifest": body.manifest, "url": body.url,
                                                     "version": p["version"]}))
        return {"ok": True, "channel": p["channel"], "version": p["version"]}

    @r.get("/api/update/check")
    def check(version: str = "0", channel: str = "stable"):
        if channel not in CHANNELS or not re.fullmatch(r"[0-9.]{1,20}", version):
            raise HTTPException(422, "bad version or channel")
        raw = store.get(f"upd:{channel}")
        if not raw:
            return {"ok": True, "manifest": None}
        d = json.loads(raw)
        if _vt(d["version"]) <= _vt(version):
            return {"ok": True, "manifest": None}
        return {"ok": True, "manifest": d["manifest"], "url": d["url"], "version": d["version"]}

    return r
