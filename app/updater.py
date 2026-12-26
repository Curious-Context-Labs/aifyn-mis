# -*- coding: utf-8 -*-
"""Signed updates with rollback (WORKPLAN P2-7).

Only for installs made by the AiFyn installer: env AIFYN_INSTALL_ROOT points at the folder that holds
    versions/<version>/        one folder per app version (the app code; data lives in AIFYN_DATA_DIR)
    current.json               {"current": v, "previous": v0, "pending": v1, "pinned": v|null, "channel": ...}
Without AIFYN_INSTALL_ROOT (every install before the installer) updates are off and nothing changes.

Flow: check (if the owner ticked "Automatic updates") → the cloud answers with a signed manifest and a download URL
→ verify the Ed25519 signature (public key below) and the zip's sha256 → unpack into versions/<v>/ → mark it
"pending". The launcher (launcher.py, at the install root) switches to it at the next quiet window (night, no sync
running), runs a start-up self-test (the server answers /v2 and the warehouse opens and migrates) and switches back
automatically if that fails. One previous version is kept. The owner can pin a version or roll back.
"""
import datetime as dt
import hashlib
import io
import json
import os
import shutil
import threading
import urllib.parse
import urllib.request
import zipfile

import consent
import outbound
from licence import verify_signed
from version import VERSION

# Placeholder public key (its private key was never kept); the owner replaces it with the public key from
# tools/keys.py whose private key is AIFYN_UPDATE_SIGNING_KEY on the release machine (NEEDED_FROM_OWNER #5).
UPDATE_PUBLIC_KEY = "tHL06kf2ykIJ25zJl/ravAVOgE6THtikYce+esE6QAQ="
CHANNELS = ("stable", "pilot")
MAX_ZIP = 200 * 1024 * 1024
QUIET_HOURS = range(1, 5)          # 01:00-04:59 local time


def vtuple(v):
    """'1.2.10' -> (1, 2, 10); anything odd sorts first."""
    try:
        return tuple(int(x) for x in str(v).split("."))
    except ValueError:
        return (-1,)


class UpdateError(Exception):
    pass


class Updater:
    def __init__(self, root=None, cloud_url=lambda: "", public_key=None, current_version=VERSION, now=dt.datetime.now):
        self.root = root if root is not None else (os.environ.get("AIFYN_INSTALL_ROOT") or "")
        self.cloud_url, self.public_key, self.version, self.now = cloud_url, public_key or UPDATE_PUBLIC_KEY, \
            current_version, now
        self._lock = threading.Lock()
        self.last = {"checked": None, "result": ""}

    # ------------------------------------------------------------ state
    def enabled(self):
        return bool(self.root) and os.path.isdir(os.path.join(self.root, "versions"))

    def _state_path(self):
        return os.path.join(self.root, "current.json")

    def state(self):
        try:
            with open(self._state_path(), encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            d = {}
        d.setdefault("current", self.version)
        d.setdefault("previous", None)
        d.setdefault("pending", None)
        d.setdefault("pinned", None)
        d.setdefault("channel", "stable")
        d.setdefault("last_failure", None)
        return d

    def _save(self, d):
        tmp = self._state_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=1)
        os.replace(tmp, self._state_path())

    def public(self):
        if not self.enabled():
            return {"enabled": False, "version": self.version,
                    "why": "Updates are installed by the AiFyn installer; this copy was not installed with it."}
        s = self.state()
        vers = sorted((v for v in os.listdir(os.path.join(self.root, "versions"))
                       if os.path.isdir(os.path.join(self.root, "versions", v))), key=vtuple)
        return dict(s, enabled=True, version=self.version, installed=vers, allowed=consent.allowed("updates"),
                    last_check=self.last)

    # ------------------------------------------------------------ owner actions
    def set_channel(self, ch):
        if ch not in CHANNELS:
            raise ValueError("channel must be stable or pilot")
        with self._lock:
            s = self.state(); s["channel"] = ch; self._save(s)

    def pin(self, v):
        """Stay on version v (must be installed); None = follow the channel again."""
        with self._lock:
            s = self.state()
            if v and not os.path.isdir(os.path.join(self.root, "versions", v)):
                raise ValueError(f"version {v} is not installed")
            s["pinned"] = v or None
            if v and v != s["current"]:
                s["pending"] = v                                 # switch to it at the next quiet window
            self._save(s)
            return s

    def rollback(self):
        """Back to the previous version at the next start (the launcher does the switch)."""
        with self._lock:
            s = self.state()
            if not s.get("previous") or not os.path.isdir(os.path.join(self.root, "versions", s["previous"])):
                raise ValueError("there is no previous version to go back to")
            s["pending"], s["pinned"] = s["previous"], s["previous"]
            self._save(s)
            return s

    # ------------------------------------------------------------ check / download / stage
    def _get(self, url, timeout=60, limit=MAX_ZIP):
        with outbound.urlopen("aifyn_updates", url, timeout=timeout) as r:
            b = r.read(limit + 1)
        if len(b) > limit:
            raise UpdateError("download too large")
        return b

    def check(self):
        """Asks the cloud for a newer version on our channel. Returns the verified manifest dict or None."""
        if not self.enabled():
            return None
        if not consent.allowed("updates"):
            self.last = {"checked": self.now().replace(microsecond=0).isoformat(), "result": "not ticked"}
            return None
        s = self.state()
        if s.get("pinned"):
            self.last = {"checked": self.now().replace(microsecond=0).isoformat(), "result": "pinned"}
            return None
        base = (self.cloud_url() or "").rstrip("/")
        if not base:
            raise UpdateError("no cloud address")
        q = urllib.parse.urlencode({"version": s["current"], "channel": s["channel"]})
        r = json.loads(self._get(f"{base}/api/update/check?{q}", timeout=20, limit=256 * 1024).decode("utf-8"))
        self.last = {"checked": self.now().replace(microsecond=0).isoformat(), "result": "up to date"}
        if not r.get("manifest"):
            return None
        m = self.verify_manifest(r["manifest"])
        if vtuple(m["version"]) <= vtuple(s["current"]) or vtuple(s["current"]) < vtuple(m.get("min_from_version", "0")):
            return None
        m["url"] = r.get("url") or ""
        self.last["result"] = f"{m['version']} available"
        return m

    def verify_manifest(self, doc):
        try:
            m = verify_signed(doc, self.public_key, "aifyn-update")
        except ImportError:
            raise UpdateError("cannot check signatures (cryptography missing)")
        if not m or not m.get("version") or not m.get("sha256"):
            raise UpdateError("bad signature")
        if m.get("channel") not in CHANNELS:
            raise UpdateError("bad channel")
        return m

    def stage(self, m, zip_bytes=None):
        """Downloads (unless given) and checks the package, unpacks it into versions/<v>/ and marks it pending."""
        b = zip_bytes if zip_bytes is not None else self._get(m["url"])
        if hashlib.sha256(b).hexdigest() != m["sha256"]:
            raise UpdateError("bad sha256")
        v = m["version"]
        if vtuple(v) == (-1,):
            raise UpdateError("bad version")
        dest = os.path.join(self.root, "versions", v)
        tmp = dest + ".partial"
        shutil.rmtree(tmp, ignore_errors=True)
        with zipfile.ZipFile(io.BytesIO(b)) as z:
            for n in z.namelist():                         # no absolute paths, no "..", no data/ folder
                parts = n.replace("\\", "/").split("/")
                if n.startswith(("/", "\\")) or ".." in parts or ":" in parts[0] or parts[0] == "data":
                    raise UpdateError("unsafe package")
            z.extractall(tmp)
        if not os.path.exists(os.path.join(tmp, "mis.py")):
            shutil.rmtree(tmp, ignore_errors=True)
            raise UpdateError("package has no mis.py")
        shutil.rmtree(dest, ignore_errors=True)
        os.replace(tmp, dest)
        with self._lock:
            s = self.state(); s["pending"] = v; self._save(s)
        return v

    def check_and_stage(self):
        m = self.check()
        return self.stage(m) if m else None

    def quiet(self, sync_running=False):
        return self.now().hour in QUIET_HOURS and not sync_running

    def prune(self):
        """Keep the current and one previous version (and a pending or pinned one)."""
        s = self.state()
        keep = {s.get("current"), s.get("previous"), s.get("pending"), s.get("pinned")}
        vd = os.path.join(self.root, "versions")
        for v in os.listdir(vd):
            if v not in keep and os.path.isdir(os.path.join(vd, v)):
                shutil.rmtree(os.path.join(vd, v), ignore_errors=True)
