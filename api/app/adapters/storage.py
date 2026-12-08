"""StorageAdapter (SPEC.md section 3): the S3-compatible bucket on VAST. The mock keeps objects in memory."""
import hashlib
import hmac
import secrets
import time
from pathlib import Path
from dataclasses import dataclass
from typing import Iterator, Protocol

from .. import config


@dataclass(frozen=True)
class UploadTarget:
    uri: str
    url: str
    expires_at: int


class StorageAdapter(Protocol):
    def upload_url(self, uri: str, expires_seconds: int = 3600) -> UploadTarget: ...
    def size(self, uri: str) -> int | None: ...            # None when the object does not exist
    def read_lines(self, uri: str) -> Iterator[str]: ...
    def read_bytes(self, uri: str) -> bytes | None: ...


class MockStorage:
    def put(self, uri: str, data: bytes) -> None:
        """Stands in for the client's PUT to the pre-signed URL."""
        self.objects[uri] = data

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self._key = secrets.token_bytes(32)

    def sign(self, uri: str, expires: int) -> str:
        return hmac.new(self._key, f"{uri}:{expires}".encode(), hashlib.sha256).hexdigest()

    def upload_url(self, uri, expires_seconds=3600):
        """Points at the API's development-only upload route (`app/routers/dev.py`)."""
        expires = int(time.time()) + expires_seconds
        path = uri.removeprefix("s3://")
        url = f"{config.PUBLIC_API_URL}/v1/dev/storage/{path}?expires={expires}&signature={self.sign(uri, expires)}"
        return UploadTarget(uri, url, expires)

    def size(self, uri):
        data = self.objects.get(uri)
        return None if data is None else len(data)

    def read_lines(self, uri):
        yield from (self.read_bytes(uri) or b"").decode("utf-8", errors="replace").splitlines()

    def read_bytes(self, uri):
        return self.objects.get(uri)


class LocalStorage(MockStorage):
    """STORAGE_ADAPTER=local: objects are files under LOCAL_DATA_DIR/storage, so uploads survive a restart and the
    local trainer can read them. Development only, like the mock; production uses S3 on VAST."""

    def __init__(self, root: str | None = None) -> None:
        super().__init__()
        self.root = Path(root or config.LOCAL_DATA_DIR).resolve() / "storage"
        key_file = self.root.parent / ".upload-key"
        key_file.parent.mkdir(parents=True, exist_ok=True)
        if not key_file.exists():
            key_file.write_bytes(secrets.token_bytes(32))
        self._key = key_file.read_bytes()                  # stable, so upload URLs stay valid across a restart

    def path_for(self, uri: str) -> Path:
        rel = uri.removeprefix("s3://")
        p = (self.root / rel).resolve()
        if self.root not in p.parents:
            raise ValueError("path outside storage")
        return p

    def put(self, uri, data):
        p = self.path_for(uri)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def size(self, uri):
        p = self.path_for(uri)
        return p.stat().st_size if p.exists() else None

    def read_bytes(self, uri):
        p = self.path_for(uri)
        return p.read_bytes() if p.exists() else None


class NotBuiltStorage:
    def __getattr__(self, name):
        raise NotImplementedError("S3 storage adapter is phase 6 (SPEC.md 11)")


_instance = None


def get_storage() -> StorageAdapter:
    global _instance
    if _instance is None:
        _instance = {"mock": MockStorage, "local": LocalStorage}.get(config.STORAGE_ADAPTER, NotBuiltStorage)()
    return _instance
