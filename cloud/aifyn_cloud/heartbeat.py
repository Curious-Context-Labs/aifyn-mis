# -*- coding: utf-8 -*-
"""Heartbeats from the PCs and the admin view of installs (WORKPLAN P2-6).

A PC that has the owner's consent sends POST /api/heartbeat every 6 hours (install auth). The body is checked
against an explicit allow-list (unknown keys are refused, strings are short): install id, app version, OS, uptime,
books count, per-book last sync time and state, error counts by kind, update channel. No names, amounts or phone
numbers. The cloud keeps the latest heartbeat per install and 30 days of history."""
import datetime as dt
import json
import time
from typing import Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

from .auth import require_admin

HISTORY_DAYS = 30
MAX_HISTORY = HISTORY_DAYS * 4 + 20          # every 6 hours, with some room


class Book(BaseModel):
    model_config = ConfigDict(extra="forbid")
    n: int = Field(ge=1, le=10000)                          # position only, never the company name
    source: str = Field(default="tally", max_length=20, pattern=r"^[a-z_]+$")
    last_sync: Optional[str] = Field(default=None, max_length=25, pattern=r"^[0-9T:\-+. ]*$")
    state: Literal["ok", "stale", "never", "disabled"]


class Heartbeat(BaseModel):
    model_config = ConfigDict(extra="forbid")
    install_id: str = Field(max_length=40, pattern=r"^in_[0-9a-f]+$")
    app_version: str = Field(max_length=40, pattern=r"^[0-9A-Za-z._\-]+$")
    os: str = Field(max_length=60, pattern=r"^[0-9A-Za-z._\- ]+$")
    uptime_s: int = Field(ge=0)
    books_count: int = Field(ge=0, le=10000)
    books: List[Book] = Field(default_factory=list, max_length=200)
    errors: Dict[str, int] = Field(default_factory=dict, max_length=50)
    update_channel: Literal["stable", "pilot"] = "stable"


def _health(hb):
    states = [b["state"] for b in hb.get("books", [])]
    if not states:
        return "no books"
    if all(s == "ok" for s in states):
        return "ok"
    return "attention"


def router(store, require_install, clock=time.time):
    r = APIRouter()

    @r.post("/api/heartbeat")
    def heartbeat(body: Heartbeat, iid=Depends(require_install)):
        if body.install_id != iid:
            raise HTTPException(403, "install id does not match the token")
        for k in body.errors:
            if len(k) > 40 or not k.replace("_", "").isalnum():
                    raise HTTPException(422, "bad error kind")
        now = clock()
        rec = dict(body.model_dump(), received_at=int(now))
        txt = json.dumps(rec, separators=(",", ":"))
        store.set(f"hb:latest:{iid}", txt)
        key = f"hb:hist:{iid}"
        store.rpush(key, txt)
        store.ltrim(key, -MAX_HISTORY, -1)
        cut = now - HISTORY_DAYS * 86400
        while True:                                       # drop history older than 30 days
            first = store.lrange(key, 0, 0)
            if not first or json.loads(first[0]).get("received_at", 0) >= cut:
                break
            store.lpop(key)
        store.sadd("hb:installs", iid)
        return {"ok": True}

    def installs():
        out = []
        for iid in sorted(store.smembers("hb:installs") | store.smembers("installs")):
            raw = store.get(f"hb:latest:{iid}")
            hb = json.loads(raw) if raw else {}
            seen = hb.get("received_at")
            out.append({"install_id": iid, "version": hb.get("app_version"), "os": hb.get("os"),
                        "channel": hb.get("update_channel"), "books": hb.get("books_count"),
                        "last_seen": dt.datetime.fromtimestamp(seen, dt.timezone.utc).strftime("%Y-%m-%d %H:%M") if seen else None,
                        "hours_since": round((clock() - seen) / 3600, 1) if seen else None,
                        "sync_health": _health(hb) if hb else "never reported",
                        "errors": hb.get("errors", {})})
        return out

    @r.get("/api/admin/installs")
    def admin_installs(_=Depends(require_admin)):
        return {"ok": True, "installs": installs()}

    @r.get("/api/admin/installs/{iid}/history")
    def admin_history(iid: str, _=Depends(require_admin)):
        return {"ok": True, "history": [json.loads(x) for x in store.lrange(f"hb:hist:{iid}", 0, -1)]}

    @r.get("/admin", response_class=HTMLResponse)
    def admin_page():
        # the page holds no data; it asks for the admin token and calls the token-protected JSON endpoint
        return ADMIN_HTML

    return r


ADMIN_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>AiFyn admin</title>
<meta name="referrer" content="no-referrer">
<style>body{font:14px system-ui,sans-serif;margin:24px;color:#121417;background:#f6f5f1}
table{border-collapse:collapse;width:100%;background:#fff}th,td{padding:6px 8px;border-bottom:1px solid #e5e2da;text-align:left}
th{color:#626872}input{padding:6px 10px;min-width:280px}.bad{color:#b83a27}.ok{color:#0e7c5a}</style></head>
<body><h1>AiFyn installs</h1>
<p><input type="password" id="tok" placeholder="Admin token"> <button id="go">Show</button> <span id="msg"></span></p>
<table id="t"></table>
<script>
const $=s=>document.querySelector(s),esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
try{$("#tok").value=sessionStorage.getItem("aifyn_admin")||""}catch(e){}
async function load(){const t=$("#tok").value.trim();try{sessionStorage.setItem("aifyn_admin",t)}catch(e){}
  const r=await fetch("/api/admin/installs",{headers:{Authorization:"Bearer "+t}});
  if(!r.ok){$("#msg").textContent="Refused ("+r.status+")";$("#msg").className="bad";return}
  $("#msg").textContent="";const d=await r.json();
  $("#t").innerHTML="<tr><th>Install</th><th>Version</th><th>Channel</th><th>OS</th><th>Books</th><th>Last seen (UTC)</th><th>Sync</th><th>Errors</th></tr>"+
   d.installs.map(i=>`<tr><td>${esc(i.install_id)}</td><td>${esc(i.version)}</td><td>${esc(i.channel)}</td><td>${esc(i.os)}</td><td>${esc(i.books)}</td>`+
   `<td class="${i.hours_since>12?"bad":""}">${esc(i.last_seen||"never")}</td><td class="${i.sync_health==="ok"?"ok":"bad"}">${esc(i.sync_health)}</td>`+
   `<td>${esc(Object.entries(i.errors||{}).map(([k,v])=>k+": "+v).join(", "))}</td></tr>`).join("")}
$("#go").onclick=load;if($("#tok").value)load();
</script></body></html>"""
