# -*- coding: utf-8 -*-
"""Health check-in to AiFyn (WORKPLAN P2-6). Off unless the owner ticked "Health check-in" and the licence is
activated (it needs the install id and secret).

Every 6 hours: install id, app version, OS, uptime, books count, per-book last sync time and state, error counts
by kind and the update channel. The payload is built from an explicit allow-list (ALLOWED / BOOK_ALLOWED) and holds
no names, amounts or phone numbers: books are numbered, never named."""
import datetime as dt
import json
import platform
import threading
import time
import urllib.request

import consent
import outbound

EVERY_S = 6 * 3600
STALE_AFTER_DAYS = 2
ALLOWED = ("install_id", "app_version", "os", "uptime_s", "books_count", "books", "errors", "update_channel")
BOOK_ALLOWED = ("n", "source", "last_sync", "state")
STARTED = time.time()


def _book_state(c, now):
    if not c.get("enabled", 1):
        return "disabled"
    ls = c.get("last_sync")
    if not ls:
        return "never"
    try:
        age = now - dt.datetime.fromisoformat(str(ls)[:19])
    except ValueError:
        return "never"
    return "ok" if age.days < STALE_AFTER_DAYS else "stale"


def _clean_time(s):
    s = str(s or "")[:19]
    return s if s and all(ch.isdigit() or ch in "-:T " for ch in s) else None


def build(install_id, app_version, companies, sync_status=None, channel="stable", now=None, started=None,
          extra_errors=None):
    """The heartbeat body. companies = warehouse rows (only last_sync, enabled and source are read)."""
    now = now or dt.datetime.now()
    books = [{"n": i + 1, "source": str(c.get("source") or "tally") if str(c.get("source") or "tally").isalpha() else "other",
              "last_sync": _clean_time(c.get("last_sync")), "state": _book_state(c, now)}
             for i, c in enumerate(companies)]
    errors = {}
    for call in outbound.recent():                 # failed calls off the PC, by destination (metadata only)
        if not call["ok"] and call["error"] != "no consent":
            k = "outbound_" + call["dest"]
            errors[k] = errors.get(k, 0) + 1
    if sync_status and sync_status.get("phase") == "error":
        errors["sync"] = 1
    for k, v in (extra_errors or {}).items():          # e.g. update_failed (P2-7); kinds are fixed words
        if k.replace("_", "").isalnum() and isinstance(v, int):
            errors[k] = v
    body = {"install_id": install_id, "app_version": app_version,
            "os": f"{platform.system()} {platform.release()}"[:60],
            "uptime_s": int(time.time() - (started or STARTED)), "books_count": len(companies), "books": books,
            "errors": errors, "update_channel": channel if channel in ("stable", "pilot") else "stable"}
    # allow-list: nothing else can slip in
    body = {k: body[k] for k in ALLOWED}
    body["books"] = [{k: b[k] for k in BOOK_ALLOWED} for b in body["books"]]
    return body


class Heartbeat:
    def __init__(self, licence, cloud_url, payload):
        """licence = licence.IssuedLicence (credentials), cloud_url() -> base URL, payload(install_id) -> body."""
        self.licence, self.cloud_url, self.payload = licence, cloud_url, payload
        self.last = {"at": None, "ok": None, "why": ""}

    def send_once(self):
        """Sends one heartbeat if allowed. Returns True if sent, else False with the reason in self.last."""
        if not consent.allowed("heartbeat"):
            self.last = {"at": None, "ok": None, "why": "not ticked"}
            return False
        iid, sec = self.licence.credentials()
        base = (self.cloud_url() or "").rstrip("/")
        if not iid or not base:
            self.last = {"at": None, "ok": None, "why": "licence not activated" if not iid else "no cloud address"}
            return False
        body = json.dumps(self.payload(iid)).encode()
        req = urllib.request.Request(base + "/api/heartbeat", data=body,
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {iid}.{sec}"})
        try:
            with outbound.urlopen("aifyn_heartbeat", req, timeout=20) as r:
                r.read()
            self.last = {"at": dt.datetime.now().replace(microsecond=0).isoformat(), "ok": True, "why": ""}
            return True
        except Exception as ex:
            self.last = {"at": dt.datetime.now().replace(microsecond=0).isoformat(), "ok": False,
                         "why": type(ex).__name__}
            return False

    def loop(self, first_wait=120):
        time.sleep(first_wait)
        while True:
            self.send_once()
            time.sleep(EVERY_S)

    def start(self):
        threading.Thread(target=self.loop, name="heartbeat", daemon=True).start()
