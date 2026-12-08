"""Development only: accepts the PUT to a mock pre-signed URL, so the upload flow works without MinIO.

Mounted only when STORAGE_ADAPTER=mock and AUTH_MODE=mock. The signature and expiry are checked like S3 would.
"""
import hmac
import time

from fastapi import APIRouter, Depends, Request

from .. import permissions as perm
from ..adapters.storage import MockStorage, StorageAdapter, get_storage

router = APIRouter(prefix="/v1/dev/storage")
MAX_BYTES = 50 * 1024 * 1024


@router.put("/{path:path}", status_code=200)
async def put_object(path: str, expires: int, signature: str, request: Request, storage: StorageAdapter = Depends(get_storage)):
    if not isinstance(storage, MockStorage):
        perm.deny("not_found", "Not found", 404)
    uri = "s3://" + path
    if expires < time.time() or not hmac.compare_digest(signature, storage.sign(uri, expires)):
        perm.deny("signature_invalid", "Upload URL is invalid or expired", 403)
    body = await request.body()
    if len(body) > MAX_BYTES:
        perm.deny("too_large", "Mock storage accepts up to 50 MB", 413)
    storage.put(uri, body)
    return {"uri": uri, "size_bytes": len(body)}
