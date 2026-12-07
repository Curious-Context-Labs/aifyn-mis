# -*- coding: utf-8 -*-
"""Starts the right app version and switches versions safely (WORKPLAN P2-7). The installer (P2-8) copies this file
to the install root and starts it at boot:  python launcher.py   (AIFYN_INSTALL_ROOT = that folder).

Each turn: if current.json has a "pending" version, switch to it (the old one becomes "previous") and run its
start-up self-test (`mis.py --self-test`: the warehouse opens and migrates, the server answers /v2). If the test
fails, switch straight back and record "last_failure" (the heartbeat reports it). Then run the current version.
When the app exits with EXIT_RESTART (an update is ready and it is a quiet time) the loop goes round again.
Data lives in AIFYN_DATA_DIR, outside the version folders, so switching never touches it."""
import datetime as dt
import json
import os
import shutil
import subprocess
import sys

EXIT_RESTART = 75


def _state_path(root):
    return os.path.join(root, "current.json")


def read_state(root):
    try:
        with open(_state_path(root), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(root, s):
    tmp = _state_path(root) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, indent=1)
    os.replace(tmp, _state_path(root))


def self_test(root, version, python=sys.executable, timeout=180, env=None):
    """True if the version's own start-up check passes."""
    vd = os.path.join(root, "versions", version)
    if not os.path.exists(os.path.join(vd, "mis.py")):
        return False
    try:
        r = subprocess.run([python, "mis.py", "--self-test"], cwd=vd, env=env or os.environ.copy(),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def switch_pending(root, test=self_test, now=dt.datetime.now):
    """Applies a pending version. Returns "switched", "rolled back" or "" (nothing pending)."""
    s = read_state(root)
    new, old, prev = s.get("pending"), s.get("current"), s.get("previous")
    if not new or new == old:
        if new:
            s["pending"] = None
            save_state(root, s)
        return ""
    s.update(current=new, previous=old, pending=None)
    save_state(root, s)
    if test(root, new):
        s["last_failure"] = None
        save_state(root, s)
        keep = {new, old, s.get("pinned")}
        vd = os.path.join(root, "versions")
        for v in os.listdir(vd):                       # one previous version is kept
            if v not in keep and os.path.isdir(os.path.join(vd, v)):
                shutil.rmtree(os.path.join(vd, v), ignore_errors=True)
        return "switched"
    # the new version failed its self-test: straight back to the old one
    s.update(current=old, previous=prev, last_failure={"version": new, "why": "self-test failed",
                                                       "at": now().replace(microsecond=0).isoformat()})
    if s.get("pinned") == new:
        s["pinned"] = None
    save_state(root, s)
    return "rolled back"


def mark_installed(root, version, data_dir=None):
    """Run by the installer (P2-8) once its files are in place: `version` becomes current; on an upgrade the version
    it replaces becomes "previous" (for rollback) and the owner's channel and pin are kept. Also records the data
    folder in install.json."""
    s = read_state(root)
    old = s.get("current")
    if old and old != version:
        s["previous"] = old
    s.update(current=version, pending=None)
    s.setdefault("channel", "stable")
    save_state(root, s)
    if data_dir:
        with open(os.path.join(root, "install.json"), "w", encoding="utf-8") as f:
            json.dump({"data_dir": data_dir}, f)


def run(root, python=sys.executable):
    env = os.environ.copy()
    env["AIFYN_INSTALL_ROOT"] = root
    try:                                   # the installer writes the data folder here (%ProgramData%\AiFyn\MIS\data)
        with open(os.path.join(root, "install.json"), encoding="utf-8") as f:
            data_dir = json.load(f).get("data_dir")
    except (OSError, ValueError):
        data_dir = None
    env.setdefault("AIFYN_DATA_DIR", data_dir or os.path.join(root, "data"))
    os.makedirs(env["AIFYN_DATA_DIR"], exist_ok=True)
    while True:
        switch_pending(root, lambda r, v: self_test(r, v, python, env=env))
        cur = read_state(root).get("current")
        vd = os.path.join(root, "versions", str(cur))
        if not os.path.exists(os.path.join(vd, "mis.py")):
            print("[launcher] no app version to start", flush=True)
            return 1
        rc = subprocess.run([python, "mis.py", "--no-browser"], cwd=vd, env=env).returncode
        if rc != EXIT_RESTART:
            return rc


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--installed":    # launcher.py --installed <version> [<data folder>]
        mark_installed(os.environ.get("AIFYN_INSTALL_ROOT") or os.path.dirname(os.path.abspath(__file__)),
                       sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)
        sys.exit(0)
    sys.exit(run(os.environ.get("AIFYN_INSTALL_ROOT") or os.path.dirname(os.path.abspath(__file__))))
