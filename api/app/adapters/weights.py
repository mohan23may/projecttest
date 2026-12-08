"""WeightsSourceAdapter: reads the files of a model or adapter to import (docs/FINE-TUNING.md, "Weights import").

- `s3://` sources are read through the StorageAdapter, under the project's own prefix only. The request lists the
  files and pins each one's SHA-256 (object storage has no trustworthy hash of its own).
- `hf://<owner>/<repo>` sources use the Hugging Face Hub HTTP API: the file list with LFS hashes
  (`GET /api/models/{repo}/revision/{revision}?blobs=true`) and each file (`GET /{repo}/resolve/{revision}/{path}`),
  pinned to a 40-character commit. `MockHub` (default) holds repositories put there by tests and the demo; `HubSource`
  is the real client. A Hub token, when needed, is read from the environment at call time and never stored.
"""
import os
from typing import Protocol

import httpx

from .. import config


class SourceError(Exception):
    pass


class HubAdapter(Protocol):
    def list_files(self, repo: str, revision: str) -> list[dict]: ...      # [{path, size, sha256 (LFS) or None}]
    def read(self, repo: str, revision: str, path: str) -> bytes | None: ...


class MockHub:
    def __init__(self) -> None:
        self.repos: dict[tuple[str, str], dict[str, bytes]] = {}
        self.lfs_sha: dict[tuple[str, str, str], str] = {}

    def put(self, repo: str, revision: str, files: dict[str, bytes]) -> None:
        import hashlib
        self.repos[(repo, revision)] = dict(files)
        for path, data in files.items():
            if path.endswith(".safetensors"):
                self.lfs_sha[(repo, revision, path)] = hashlib.sha256(data).hexdigest()

    def list_files(self, repo, revision):
        files = self.repos.get((repo, revision))
        if files is None:
            raise SourceError(f"{repo}@{revision[:12]} not found on the Hub")
        return [{"path": p, "size": len(d), "sha256": self.lfs_sha.get((repo, revision, p))} for p, d in files.items()]

    def read(self, repo, revision, path):
        return self.repos.get((repo, revision), {}).get(path)


class HubSource:
    def __init__(self, base_url: str | None = None, client: httpx.Client | None = None, token=None) -> None:
        self.client = client or httpx.Client(base_url=(base_url or config.HF_API_URL).rstrip("/"), timeout=60,
                                             follow_redirects=True)
        self.token = token or (lambda: os.getenv(config.HF_TOKEN_ENV, ""))

    def _headers(self) -> dict:
        t = self.token()
        return {"Authorization": f"Bearer {t}"} if t else {}

    def list_files(self, repo, revision):
        r = self.client.get(f"/api/models/{repo}/revision/{revision}", params={"blobs": "true"}, headers=self._headers())
        if r.status_code in (401, 403, 404):
            raise SourceError(f"{repo}@{revision[:12]}: {r.status_code} from the Hub (private repositories need a token)")
        if r.status_code != 200:
            raise SourceError(f"Hub returned {r.status_code}")
        return [{"path": s["rfilename"], "size": s.get("size"), "sha256": (s.get("lfs") or {}).get("sha256")}
                for s in r.json().get("siblings", [])]

    def read(self, repo, revision, path):
        r = self.client.get(f"/{repo}/resolve/{revision}/{path}", headers=self._headers())
        return r.content if r.status_code == 200 else None


_hub = None


def get_hub() -> HubAdapter:
    global _hub
    if _hub is None:
        _hub = HubSource() if config.WEIGHTS_SOURCE_ADAPTER == "hf" else MockHub()
    return _hub


def reset() -> None:
    global _hub
    _hub = None
