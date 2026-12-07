# -*- coding: utf-8 -*-
"""Builds a signed release of the PC app (WORKPLAN P2-7).

    AIFYN_UPDATE_SIGNING_KEY=<private key> python tools/build_release.py --channel stable [--notes "..."]

Writes dist/aifyn-mis-<version>.zip (app/ without data/, tests, caches, models, backups) and
dist/aifyn-mis-<version>.manifest.json: {"v":1, "payload": ..., "sig": ...} whose payload is
{kind: "aifyn-update", version, sha256 (of the zip), min_from_version, channel, notes}. Upload the zip anywhere
over HTTPS (Vercel Blob), then publish the manifest and the URL with POST /api/admin/update/publish."""
import argparse
import base64
import hashlib
import io
import json
import os
import re
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP = os.path.join(ROOT, "app")
SKIP_DIRS = {"data", "_tests", "__pycache__", "models", "_backup", "tally_exports", "_misc"}
SKIP_FILES = re.compile(r"\.(pyc|log|db|db-wal|db-shm)$")


def app_version(app=APP):
    src = open(os.path.join(app, "version.py"), encoding="utf-8").read()
    return re.search(r'VERSION = "([^"]+)"', src).group(1)


def build_zip(app=APP):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for root, dirs, files in os.walk(app):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("_backup"))
            for f in sorted(files):
                if SKIP_FILES.search(f):
                    continue
                p = os.path.join(root, f)
                rel = os.path.relpath(p, app).replace(os.sep, "/")
                info = zipfile.ZipInfo(rel, date_time=(2020, 1, 1, 0, 0, 0))   # same bytes for the same files
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, open(p, "rb").read())
    return buf.getvalue()


def sign(payload, key_b64):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    sig = Ed25519PrivateKey.from_private_bytes(base64.b64decode(key_b64.strip())).sign(raw)
    e = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")
    return {"v": 1, "payload": e(raw), "sig": e(sig)}


def build(key_b64, channel="stable", notes="", min_from="0.0.0", app=APP, out=os.path.join(ROOT, "dist"), version=None):
    version = version or app_version(app)
    z = build_zip(app)
    manifest = sign({"kind": "aifyn-update", "version": version, "sha256": hashlib.sha256(z).hexdigest(),
                     "min_from_version": min_from, "channel": channel, "notes": notes[:500]}, key_b64)
    os.makedirs(out, exist_ok=True)
    zp = os.path.join(out, f"aifyn-mis-{version}.zip")
    mp = os.path.join(out, f"aifyn-mis-{version}.manifest.json")
    open(zp, "wb").write(z)
    json.dump(manifest, open(mp, "w"), indent=1)
    return zp, mp


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", choices=("stable", "pilot"), default="stable")
    ap.add_argument("--notes", default="")
    ap.add_argument("--min-from", default="0.0.0")
    a = ap.parse_args()
    key = os.environ.get("AIFYN_UPDATE_SIGNING_KEY")
    if not key:
        sys.exit("Set AIFYN_UPDATE_SIGNING_KEY (private key from tools/keys.py) first.")
    for p in build(key, a.channel, a.notes, a.min_from):
        print(p)
