# -*- coding: utf-8 -*-
"""Makes an Ed25519 key pair for AiFyn licence files (P2-5) or update packages (P2-7).

    python tools/keys.py

Prints both keys to the screen only (nothing is written to disk). Put the PRIVATE key in the secret store
(Vercel env AIFYN_LICENCE_SIGNING_KEY, or AIFYN_UPDATE_SIGNING_KEY for updates) and never commit it. Put the PUBLIC
key in the app (app/licence.py LICENCE_PUBLIC_KEY, or the updater's key) in place of the placeholder."""
import base64

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def make_pair():
    k = Ed25519PrivateKey.generate()
    priv = k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(priv).decode(), base64.b64encode(pub).decode()


if __name__ == "__main__":
    priv, pub = make_pair()
    print("PRIVATE key (secret store only, never commit):")
    print(priv)
    print()
    print("PUBLIC key (goes in the app):")
    print(pub)
