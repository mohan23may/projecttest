"""Development only. Mounted only when AUTH_MODE=mock and the adapters are mocks.

- `PUT /v1/dev/storage/...` accepts the PUT to a mock pre-signed URL, so uploads work without MinIO. The signature and
  expiry are checked like S3 would.
- `PUT /v1/dev/clock` moves the mock systems' clock back, so a demo can create usage history (`api/scripts/demo.py`).
"""
import hmac
import time

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from .. import permissions as perm
from ..adapters import evaluation, gateway, metering, orchestration, serving, training
from ..adapters.storage import MockStorage, StorageAdapter, get_storage

router = APIRouter(prefix="/v1/dev")



@router.put("/storage/{path:path}", status_code=200)
async def put_object(path: str, expires: int, signature: str, request: Request, storage: StorageAdapter = Depends(get_storage)):
    if not isinstance(storage, MockStorage):
        perm.deny("not_found", "Not found", 404)
    uri = "s3://" + path
    if expires < time.time() or not hmac.compare_digest(signature, storage.sign(uri, expires)):
        perm.deny("signature_invalid", "Upload URL is invalid or expired", 403)
    from .. import config
    body = await request.body()
    if len(body) > config.MAX_UPLOAD_MB * 1024 * 1024:
        perm.deny("too_large", f"Development storage accepts up to {config.MAX_UPLOAD_MB} MB (MAX_UPLOAD_MB)", 413)
    storage.put(uri, body)
    return {"uri": uri, "size_bytes": len(body)}


class ClockIn(BaseModel):
    offset_seconds: float = Field(ge=0, le=90 * 86400)   # how far in the past the mock systems think it is


@router.put("/clock")
def set_clock(body: ClockIn):
    offset = body.offset_seconds
    clock = (lambda: time.time() - offset) if offset else time.time
    from ..products.platform import adapters as platform
    for system in (serving.get_serving(), gateway.get_gateway(), training.get_training(), evaluation.get_eval(),
                   metering.get_metering(), orchestration.get_orchestration(), platform.get_clusters(),
                   platform.get_instances()):
        if hasattr(system, "clock"):
            system.clock = clock
    return {"offset_seconds": offset}
