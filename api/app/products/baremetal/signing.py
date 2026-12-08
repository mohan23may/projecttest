"""Ed25519 signatures for acceptance and sanitisation reports (programme B.5, B.6).

A report is signed over its canonical JSON (sorted keys, no spaces). Anyone with the public key
(GET /v1/bare-metal/signing-key) can check it; the verify route does the same server-side.
"""
import base64
import hashlib
import json
import os

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from ... import config

_key: Ed25519PrivateKey | None = None


def _load() -> Ed25519PrivateKey:
    global _key
    if _key is None:
        path = config.BAREMETAL_SIGNING_KEY_FILE
        if path and os.path.exists(path):
            with open(path, "rb") as f:
                _key = serialization.load_pem_private_key(f.read(), password=None)
        else:
            _key = Ed25519PrivateKey.generate()
            if path:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                               serialization.NoEncryption()))
    return _key


def public_key() -> Ed25519PublicKey:
    return _load().public_key()


def public_pem() -> str:
    return public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def key_id() -> str:
    raw = public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return "ed25519:" + hashlib.sha256(raw).hexdigest()[:16]


def canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def sign(payload: dict) -> tuple[str, str, str]:
    """Returns (canonical payload, base64 signature, key id)."""
    text = canonical(payload)
    return text, base64.b64encode(_load().sign(text.encode())).decode(), key_id()


def verify(text: str, signature: str, pub: Ed25519PublicKey | None = None) -> bool:
    try:
        (pub or public_key()).verify(base64.b64decode(signature), text.encode())
        return True
    except (InvalidSignature, ValueError):
        return False
