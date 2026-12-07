# -*- coding: utf-8 -*-
"""AiFyn-issued licence on top of the local licence switch in ops.py (WORKPLAN P2-5).

The owner types a licence key on Owner settings → Activate. The app sends the key and a machine fingerprint (a
sha256 of the computer name and the OS install id: no names, no business data) to the AiFyn cloud and gets back an
install id, an install secret and a licence file signed with Ed25519. The file is checked offline with the public
key below. While the app can reach the cloud it refreshes the file once a day; after 30 days without contact it
shows a warning. It never deletes data and never stops reading the books. The effective state is the stricter of
the local switch (ops.Ops.licence) and this licence. No file = exactly today's behaviour.

Kept in data/licence.json: {"file": {signed licence}, "install_id": ..., "install_secret": ...}.
"""
import base64
import datetime as dt
import hashlib
import json
import os
import platform
import socket
import threading
import urllib.error
import urllib.request
import uuid

import outbound

# Placeholder public key (its private key was never kept). The owner replaces it with the public key printed by
# tools/keys.py whose private key is in the cloud's AIFYN_LICENCE_SIGNING_KEY (docs/NEEDED_FROM_OWNER.md #4).
LICENCE_PUBLIC_KEY = "aru8zqGoAvQ1oTUwsRPoicHmwZTHsYdZsC0zvFFVh/8="
GRACE_DAYS = 30


def _b64d(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def verify_signed(doc, public_key_b64, kind):
    """The payload dict of a signed document if the signature is good and its kind matches, else None.
    Raises ImportError when the cryptography package is missing."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        raw, sig = _b64d(doc["payload"]), _b64d(doc["sig"])
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64)).verify(sig, raw)
        p = json.loads(raw.decode("utf-8"))
    except (InvalidSignature, KeyError, TypeError, ValueError):
        return None
    return p if isinstance(p, dict) and p.get("kind") == kind else None


def _os_install_id():
    try:
        if os.name == "nt":
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as k:
                return winreg.QueryValueEx(k, "MachineGuid")[0]
        for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            if os.path.exists(p):
                return open(p).read().strip()
    except OSError:
        pass
    return str(uuid.getnode())


def fingerprint():
    """sha256 of computer name + OS install id (hex). Nothing readable leaves the PC."""
    return hashlib.sha256(f"{socket.gethostname().lower()}|{_os_install_id()}".encode()).hexdigest()


class IssuedLicence:
    def __init__(self, path, cloud_url=lambda: "", public_key=None, fp=fingerprint):
        self.path, self.cloud_url, self.fp = path, cloud_url, fp
        self.public_key = public_key or LICENCE_PUBLIC_KEY
        self._lock = threading.Lock()
        self._fp = None

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, d):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=1)
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def _fingerprint(self):
        if self._fp is None:
            self._fp = self.fp()
        return self._fp

    def status(self, today=None):
        """{"state": none | valid | expired | invalid | cannot_check, "active": bool, "text", "warning"?, ...}"""
        today = today or dt.date.today()
        d = self.load()
        if not d.get("file"):
            return {"state": "none", "active": True, "text": "not activated"}
        try:
            p = verify_signed(d["file"], self.public_key, "aifyn-licence")
        except ImportError:
            return {"state": "cannot_check", "active": True, "text": "activated",
                    "warning": "The licence can't be checked on this PC (the cryptography package is missing)."}
        if not p or p.get("fingerprint") != self._fingerprint():
            return {"state": "invalid", "active": False,
                    "text": "licence file is not valid for this computer - please activate again"}
        out = {"client": p.get("client", ""), "expires": p.get("expires", ""), "install_id": p.get("install_id", ""),
               "issued_at": p.get("issued_at", ""), "seats": p.get("seats"), "companies": p.get("companies")}
        if p.get("expires", "") < today.isoformat():
            return dict(out, state="expired", active=False, text=f"licence ended on {p.get('expires')}")
        out.update(state="valid", active=True, text=f"licensed until {p.get('expires')}")
        try:
            days = (today - dt.date.fromisoformat(p["issued_at"])).days
        except (KeyError, ValueError):
            days = GRACE_DAYS + 1
        if days > GRACE_DAYS:
            out["warning"] = (f"This PC has not reached AiFyn for {days} days. Please connect it to the internet; "
                              "the figures keep working.")
        return out

    def credentials(self):
        """(install_id, install_secret) once activated, else (None, None)."""
        d = self.load()
        return (d.get("install_id"), d.get("install_secret")) if d.get("install_secret") else (None, None)

    def _post(self, path, body, auth=None, timeout=20):
        base = (self.cloud_url() or "").rstrip("/")
        if not base.startswith("https://") and not base.startswith("http://127.0.0.1"):
            raise ValueError("The AiFyn cloud address is not set yet (config.json aifyn_cloud_url).")
        h = {"Content-Type": "application/json"}
        if auth:
            h["Authorization"] = f"Bearer {auth}"
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers=h)
        try:
            with outbound.urlopen("aifyn_licence", req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as ex:
            try:
                msg = json.loads(ex.read().decode("utf-8")).get("detail")
            except Exception:
                msg = None
            raise ValueError(msg or f"AiFyn cloud answered {ex.code}")

    def activate(self, key, app_version=""):
        r = self._post("/api/licence/activate", {"key": (key or "").strip().upper(),
                                                 "fingerprint": self._fingerprint(), "app_version": app_version})
        with self._lock:
            self._save({"file": r["licence"], "install_id": r["install_id"], "install_secret": r["install_secret"]})
        return self.status()

    def refresh(self):
        """Fresh licence file from the cloud (keeps the 30-day grace going). False if not activated."""
        iid, sec = self.credentials()
        if not iid:
            return False
        r = self._post("/api/licence/refresh", {}, auth=f"{iid}.{sec}")
        with self._lock:
            d = self.load()
            d["file"] = r["licence"]
            self._save(d)
        return True

    def public(self, today=None):
        s = self.status(today)
        s.pop("install_id", None)
        return s


def combine(local, issued):
    """Effective licence: the stricter of the local switch and the issued licence. Unchanged without a file."""
    if issued["state"] == "none":
        return local
    out = dict(local, issued=issued)
    if local["active"] and not issued["active"]:
        out["active"], out["text"] = False, issued["text"]
    if issued.get("warning"):
        out["warning"] = issued["warning"]
    return out
