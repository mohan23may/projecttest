"""Provision the Ed25519 signing key file (BAREMETAL_SIGNING_KEY_FILE) once, before the API starts.

    python scripts/make_signing_key.py /path/to/signing.pem

Writes a new PKCS#8 PEM private key with mode 0600 if the file does not exist; never overwrites an existing key (a
new key would invalidate every stored signature; rotate instead, docs/SECURITY.md "Signing key"). Prints the key id
and nothing secret. Used by the local single sign-on stack (docker-compose.yml, api-sso); in staging and production
the file comes from the secret store, and the API refuses to start without it outside AUTH_MODE=mock.
"""
import hashlib
import os
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def main(path: str) -> int:
    if os.path.exists(path):
        with open(path, "rb") as f:
            key = serialization.load_pem_private_key(f.read(), password=None)
        state = "kept"
    else:
        key = Ed25519PrivateKey.generate()
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption()))
        state = "created"
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    print(f"signing key {state}: ed25519:{hashlib.sha256(raw).hexdigest()[:16]}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: make_signing_key.py PATH")
    sys.exit(main(sys.argv[1]))
