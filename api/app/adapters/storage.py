"""StorageAdapter (SPEC.md section 3): the S3-compatible bucket on VAST. The mock keeps objects in memory."""
import hashlib
import hmac
import secrets
import time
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
        """Points at the API's development-only upload route (`app/routers/dev_storage.py`)."""
        expires = int(time.time()) + expires_seconds
        path = uri.removeprefix("s3://")
        url = f"{config.PUBLIC_API_URL}/v1/dev/storage/{path}?expires={expires}&signature={self.sign(uri, expires)}"
        return UploadTarget(uri, url, expires)

    def size(self, uri):
        data = self.objects.get(uri)
        return None if data is None else len(data)

    def read_lines(self, uri):
        yield from self.objects.get(uri, b"").decode("utf-8", errors="replace").splitlines()


class NotBuiltStorage:
    def __getattr__(self, name):
        raise NotImplementedError("S3 storage adapter is phase 6 (SPEC.md 11)")


_instance = None


def get_storage() -> StorageAdapter:
    global _instance
    if _instance is None:
        _instance = MockStorage() if config.STORAGE_ADAPTER == "mock" else NotBuiltStorage()
    return _instance
