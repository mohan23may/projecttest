"""Ed25519 signatures for acceptance and sanitisation reports (programme B.5, B.6).

A report is signed over its canonical JSON (sorted keys, no spaces). Anyone with the public key
(GET /v1/bare-metal/signing-key) can check it; the verify route does the same server-side.

The key. `BAREMETAL_SIGNING_KEY_FILE` holds the Ed25519 private key (PKCS#8 PEM). Outside AUTH_MODE=mock the API
refuses to start without that file (app/security.py), so a restart never replaces the key and invalidates every
stored signature; only in mock mode is a missing key generated (and written to the path when one is given).

Rotation. `BAREMETAL_SIGNING_PREVIOUS_KEYS_FILE` holds the public keys (SubjectPublicKeyInfo PEM, concatenated) of
retired signing keys. Signatures made with any of them still verify, and `key_history()` lists every key id with its
status, current first, which the verify responses return. Retired private keys are not kept.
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


class SigningKeyMissing(RuntimeError):
    pass


def _load() -> Ed25519PrivateKey:
    global _key
    if _key is None:
        path = config.BAREMETAL_SIGNING_KEY_FILE
        if config.AUTH_MODE != "mock" and not (path and os.path.isfile(path)):
            # app/security.py refuses to start like this; this is the same rule at the point of use.
            raise SigningKeyMissing("BAREMETAL_SIGNING_KEY_FILE must name an existing key file outside AUTH_MODE=mock")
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


def _key_id_of(pub: Ed25519PublicKey) -> str:
    raw = pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return "ed25519:" + hashlib.sha256(raw).hexdigest()[:16]


def key_id() -> str:
    return _key_id_of(public_key())


def previous_keys() -> dict[str, Ed25519PublicKey]:
    """Retired public keys by key id, from BAREMETAL_SIGNING_PREVIOUS_KEYS_FILE (read on each call; small file)."""
    path = config.BAREMETAL_SIGNING_PREVIOUS_KEYS_FILE
    if not path or not os.path.exists(path):
        return {}
    with open(path, "rb") as f:
        text = f.read().decode()
    out: dict[str, Ed25519PublicKey] = {}
    marker = "-----END PUBLIC KEY-----"
    for block in text.split(marker)[:-1]:
        pub = serialization.load_pem_public_key((block.strip() + "\n" + marker + "\n").encode())
        if isinstance(pub, Ed25519PublicKey):
            out[_key_id_of(pub)] = pub
    return out


def key_history() -> list[dict]:
    """Every key a stored signature may name: the current key first, then retired ones."""
    current = key_id()
    return [{"key_id": current, "status": "current"}] + [
        {"key_id": k, "status": "retired"} for k in sorted(previous_keys()) if k != current]


def public_key_for(kid: str) -> Ed25519PublicKey | None:
    if kid == key_id():
        return public_key()
    return previous_keys().get(kid)


def verify_with(kid: str, text: str, signature: str) -> bool:
    """Verify with the key the signature names, current or retired. An unknown key id is not valid."""
    pub = public_key_for(kid)
    return pub is not None and verify(text, signature, pub)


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
