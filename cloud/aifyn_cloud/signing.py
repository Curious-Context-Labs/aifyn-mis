# -*- coding: utf-8 -*-
"""Ed25519 signed documents (licence files P2-5, update manifests P2-7).

A signed document is JSON: {"v": 1, "payload": <base64url of the JSON bytes>, "sig": <base64url Ed25519 signature
of those bytes>}. Keys are base64 of the raw 32-byte key (tools/keys.py makes a pair). The PC app verifies the same
format with the public key embedded in it (app/licence.py)."""
import base64
import json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def b64e(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def b64d(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def private_key(b64):
    return Ed25519PrivateKey.from_private_bytes(base64.b64decode(b64.strip()))


def sign(payload, key_b64):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {"v": 1, "payload": b64e(raw), "sig": b64e(private_key(key_b64).sign(raw))}
