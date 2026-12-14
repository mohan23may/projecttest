"""Data plane: what customers' applications call with an API key (A1.8, A1.9, A1.20).

Base URLs:
- OpenAI clients: `<api>/v1/inference` (so `/v1/inference/chat/completions`, `/completions`, `/responses`,
  `/embeddings`, `/models`, `/files`, `/batches`); rerank at `/v1/inference/rerank` (the Cohere/TEI shape vLLM serves).
- Anthropic clients: `<api>/v1/inference/anthropic` (so `/v1/inference/anthropic/v1/messages`), key in `x-api-key`.

Keys are checked by the gateway (it holds them; the console keeps no secret). Every request goes through the gateway
adapter, which applies policy, tiers and routing and meters tokens; this router only translates formats. Prompts and
replies pass through and are never stored.
"""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Body, Depends, File, Form, Header, Query, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import config, models, permissions as perm
from ...adapters.gateway import GatewayError, get_gateway
from ...adapters.storage import get_storage
from ...db import get_db
from ..platform import commercial, providers as external
from . import batch as batch_sys, formats
from .catalogue import published_serverless
from .tables import BatchJob, InferenceFile

router = APIRouter(prefix="/v1/inference", tags=["inference data plane"])
MAX_FILE_BYTES = 100 * 1024 * 1024


def gateway():
    """The gateway, configured with the published serverless pool (A1.8)."""
    gw = get_gateway()
    if not getattr(gw, "serverless_models", None):
        gw.configure_serverless(published_serverless())
    return gw


class Caller:
    def __init__(self, key: dict, project: models.Project, serverless_allowed: bool,
                 allowed_tiers: tuple[str, ...] | None = None, db: Session | None = None) -> None:
        self.key, self.project, self.serverless_allowed, self.db = key, project, serverless_allowed, db
        self.organisation_id, self.project_id = project.organisation_id, project.id
        self.allowed_tiers = allowed_tiers   # from the approved commercial profile; None = no profile, all open

    def check_tier(self, tier: str) -> None:
        if self.allowed_tiers is not None and tier not in self.allowed_tiers:
            raise GatewayError(403, "tier_not_in_plan",
                               f"The {tier} tier is not in this organisation's plan; ask your account team to add it")

    def infer(self, req):
        self.check_tier(req.service_tier)
        if external.is_external(req.model):
            return self._external(req)
        return gateway().infer_for_key(self.key, req, self.serverless_allowed)

    def _external(self, req):
        """`ext/<connection>/<model>`: an approved external inference cloud (platform/providers.py). The key's scope and
        the project's guardrails apply as they do for every other model; the gateway records the refusals."""
        gw = gateway()
        if "inference" not in self.key["scopes"]:
            raise GatewayError(403, "scope_not_allowed", "Key does not allow inference")
        try:
            rails = gw.guardrails.get(self.project_id) if req.kind == "chat" else None
            if rails:
                req = gw._input_rails(rails, req)
            out = external.infer(self.db, self, req, gw.clock)
        except GatewayError as e:
            gw.refusals.append({"ts": gw.clock(), "organisation_id": self.organisation_id, "project_id": self.project_id,
                                "key_id": self.key["external_id"], "model": req.model, "code": e.code, "status": e.status})
            raise
        if rails and out.get("text"):
            from ...adapters.guardrails import get_rails
            res = get_rails().check_output(rails, out["text"])
            out["text"] = res.text if res.allowed else "I can't help with that."
            out["guardrails"] = res.fired
        return out


def _caller(db: Session, authorization: str, x_api_key: str) -> Caller:
    bearer = x_api_key or authorization.removeprefix("Bearer ").strip()
    key = gateway().authenticate(bearer)
    project = db.get(models.Project, key["project_id"])
    if project is None or project.organisation_id != key["organisation_id"]:
        raise GatewayError(401, "invalid_api_key", "Invalid or revoked API key")
    allowed = "serverless" in perm.entitled_keys(db, project.organisation_id) and \
        "serverless" in perm.project_service_keys(db, project.id)
    return Caller(key, project, allowed, commercial.approved_tiers(db, project.organisation_id), db)


def _err(e: GatewayError, anthropic: bool = False) -> JSONResponse:
    body, headers = (formats.anthropic_error if anthropic else formats.openai_error)(e)
    return JSONResponse(body, status_code=e.status, headers=headers)


def _call(db, authorization, x_api_key, fn, anthropic=False):
    try:
        return fn(_caller(db, authorization, x_api_key))
    except GatewayError as e:
        return _err(e, anthropic)


@router.post("/chat/completions")
def chat_completions(body: dict = Body(...), authorization: str = Header(default=""), x_api_key: str = Header(default=""),
                     x_task: str | None = Header(default=None), db: Session = Depends(get_db)):
    """OpenAI Chat Completions, with `stream: true` as server-sent events."""
    def run(c: Caller):
        req = formats.from_chat(body, x_task)
        r = c.infer(req)
        f = formats.finish(r, req)
        if body.get("stream"):
            include = bool((body.get("stream_options") or {}).get("include_usage"))
            return StreamingResponse(formats.chat_chunks(r, f, include), media_type="text/event-stream")
        return formats.chat_response(r, f)
    return _call(db, authorization, x_api_key, run)


@router.post("/completions")
def completions(body: dict = Body(...), authorization: str = Header(default=""), x_api_key: str = Header(default=""),
                x_task: str | None = Header(default=None), db: Session = Depends(get_db)):
    """OpenAI legacy Completions: a raw prompt, with `suffix` for fill-in-the-middle code completion (vLLM
    entrypoints/openai/completion/api_router.py:37-38). Same gateway, policy, tiers and metering as chat; no streaming."""
    def run(c: Caller):
        if body.get("stream"):
            raise GatewayError(400, "unsupported_parameter", "Streaming is offered on /chat/completions")
        req = formats.from_completions(body, x_task)
        r = c.infer(req)
        return formats.completion_response(r, formats.finish(r, req))
    return _call(db, authorization, x_api_key, run)


@router.post("/responses")
def responses(body: dict = Body(...), authorization: str = Header(default=""), x_api_key: str = Header(default=""),
              x_task: str | None = Header(default=None), db: Session = Depends(get_db)):
    """OpenAI Responses. Nothing is stored, so `store` is always false and `previous_response_id` is refused."""
    def run(c: Caller):
        if body.get("previous_response_id"):
            raise GatewayError(400, "unsupported_parameter", "Responses are not stored; send the full input instead")
        if body.get("stream"):
            raise GatewayError(400, "unsupported_parameter", "Streaming is offered on /chat/completions")
        req = formats.from_responses(body, x_task)
        r = c.infer(req)
        return formats.responses_response(r, formats.finish(r, req), body)
    return _call(db, authorization, x_api_key, run)


@router.post("/anthropic/v1/messages")
def messages(body: dict = Body(...), authorization: str = Header(default=""), x_api_key: str = Header(default=""),
             x_task: str | None = Header(default=None), db: Session = Depends(get_db)):
    """Anthropic Messages."""
    def run(c: Caller):
        if body.get("stream"):
            raise GatewayError(400, "unsupported_parameter", "Streaming is offered on /chat/completions")
        req = formats.from_messages(body, x_task)
        r = c.infer(req)
        return formats.messages_response(r, formats.finish(r, req))
    return _call(db, authorization, x_api_key, run, anthropic=True)


@router.post("/embeddings")
def embeddings(body: dict = Body(...), authorization: str = Header(default=""), x_api_key: str = Header(default=""),
               db: Session = Depends(get_db)):
    def run(c: Caller):
        return formats.embeddings_response(c.infer(formats.from_embeddings(body)), body)
    return _call(db, authorization, x_api_key, run)


@router.post("/rerank")
def rerank(body: dict = Body(...), authorization: str = Header(default=""), x_api_key: str = Header(default=""),
           db: Session = Depends(get_db)):
    def run(c: Caller):
        return formats.rerank_response(c.infer(formats.from_rerank(body)), body)
    return _call(db, authorization, x_api_key, run)


@router.get("/models")
def list_models(authorization: str = Header(default=""), x_api_key: str = Header(default=""), db: Session = Depends(get_db)):
    """The models this key can call: serverless models (if enabled), the project's endpoints, adapters and routes, and
    the external models its organisation is approved for."""
    def run(c: Caller):
        gw, items = gateway(), []
        if c.serverless_allowed:
            items += [{"id": m, "object": "model", "owned_by": "shared-pool", "type": v["type"]} for m, v in gw.serverless_models.items()]
        items += [{"id": n, "object": "model", "owned_by": "project", "type": "chat"}
                  for n, p in gw.published.items() if p["project_id"] == c.project_id]
        items += [{"id": n, "object": "model", "owned_by": "project", "type": "lora"}
                  for n, a in gw.adapters.items() if a["project_id"] == c.project_id]
        items += [{"id": f"route/{name}", "object": "model", "owned_by": "project", "type": "route"}
                  for (pid, name) in gw.routes if pid == c.project_id]
        items += [{"id": m["model"], "object": "model", "owned_by": m["provider"], "type": "external"}
                  for m in external.models_for(c.db, c.organisation_id) if m["enabled"]]
        return {"object": "list", "data": items}
    return _call(db, authorization, x_api_key, run)


# ---- files and batches (A1.9), in the OpenAI shape ----

def _ts(t: datetime | None) -> int | None:
    if t is None:
        return None
    return int((t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp())


def file_out(f: InferenceFile) -> dict:
    return {"id": f.id, "object": "file", "bytes": f.bytes, "created_at": _ts(f.created_at), "filename": f.filename,
            "purpose": f.purpose, "status": "processed"}


def _file(db: Session, c: Caller, file_id: str) -> InferenceFile:
    f = db.scalar(select(InferenceFile).where(InferenceFile.id == file_id, InferenceFile.organisation_id == c.organisation_id,
                                              InferenceFile.project_id == c.project_id))
    if f is None:
        raise GatewayError(404, "not_found", "File not found")
    return f


def _uri(c: Caller, file_id: str) -> str:
    return f"s3://{config.DATASET_BUCKET}/{c.organisation_id}/{c.project_id}/inference-files/{file_id}.jsonl"


@router.post("/files")
def upload_file(file: UploadFile = File(...), purpose: str = Form(...), authorization: str = Header(default=""),
                x_api_key: str = Header(default=""), db: Session = Depends(get_db)):
    """Upload a JSONL batch input file. The content goes to object storage through the StorageAdapter; only its
    metadata is kept here."""
    def run(c: Caller):
        data = file.file.read(MAX_FILE_BYTES + 1)          # read only after the key is checked
        if purpose != "batch":
            raise GatewayError(400, "invalid_request", "Only purpose 'batch' is supported")
        if len(data) > MAX_FILE_BYTES:
            raise GatewayError(413, "file_too_large", "Batch files are limited to 100 MB")
        lines = batch_sys.validate_lines(data)
        f = InferenceFile(organisation_id=c.organisation_id, project_id=c.project_id, purpose="batch",
                          filename=(file.filename or "batch.jsonl")[:255], bytes=len(data), lines=len(lines), uri="")
        db.add(f)
        db.flush()
        f.uri = _uri(c, f.id)
        get_storage().put(f.uri, data)
        db.commit()
        return file_out(f)
    return _call(db, authorization, x_api_key, run)


@router.get("/files/{file_id}")
def get_file(file_id: str, authorization: str = Header(default=""), x_api_key: str = Header(default=""),
             db: Session = Depends(get_db)):
    return _call(db, authorization, x_api_key, lambda c: file_out(_file(db, c, file_id)))


@router.get("/files/{file_id}/content")
def file_content(file_id: str, authorization: str = Header(default=""), x_api_key: str = Header(default=""),
                 db: Session = Depends(get_db)):
    def run(c: Caller):
        data = get_storage().read_bytes(_file(db, c, file_id).uri)
        if data is None:
            raise GatewayError(404, "not_found", "File content not found")
        return Response(data, media_type="application/jsonl")
    return _call(db, authorization, x_api_key, run)


def batch_out(b: BatchJob) -> dict:
    return {"id": b.id, "object": "batch", "endpoint": b.endpoint, "errors": None, "input_file_id": b.input_file_id,
            "completion_window": b.completion_window, "status": b.status, "output_file_id": b.output_file_id,
            "error_file_id": b.error_file_id, "created_at": _ts(b.created_at), "in_progress_at": _ts(b.in_progress_at),
            "expires_at": _ts(b.expires_at), "completed_at": _ts(b.completed_at), "expired_at": _ts(b.expired_at),
            "cancelled_at": _ts(b.cancelled_at), "failed_at": None,
            "request_counts": b.request_counts or {"total": 0, "completed": 0, "failed": 0}, "metadata": b.batch_metadata}


def _when(ts: float | None) -> datetime | None:
    return None if ts is None else datetime.fromtimestamp(ts, timezone.utc)


def refresh(db: Session, b: BatchJob) -> BatchJob:
    """Mirrors the batch system's state; registers output and error files once they are written."""
    if b.status not in ("validating", "in_progress", "cancelling"):
        return b
    st = batch_sys.get_batch().status(b.external_id)
    b.request_counts = {"total": st.total, "completed": st.completed, "failed": st.failed}
    b.in_progress_at = b.in_progress_at or _when(st.in_progress_at)
    if st.state in ("completed", "expired", "cancelled"):
        b.status = st.state
        setattr(b, {"completed": "completed_at", "expired": "expired_at", "cancelled": "cancelled_at"}[st.state], _when(st.finished_at))
        for written, attr, uri in ((st.output_written, "output_file_id", st.output_uri),
                                   (st.error_written, "error_file_id", st.error_uri)):
            if written and uri:
                data = get_storage().read_bytes(uri) or b""
                f = InferenceFile(organisation_id=b.organisation_id, project_id=b.project_id, purpose="batch_output",
                                  filename=f"{b.id}_{attr.split('_')[0]}.jsonl", bytes=len(data),
                                  lines=len(data.splitlines()), uri=uri)
                db.add(f)
                db.flush()
                setattr(b, attr, f.id)
    else:
        b.status = st.state
    db.commit()
    return b


def _batch(db: Session, c: Caller, batch_id: str) -> BatchJob:
    b = db.scalar(select(BatchJob).where(BatchJob.id == batch_id, BatchJob.organisation_id == c.organisation_id,
                                         BatchJob.project_id == c.project_id))
    if b is None:
        raise GatewayError(404, "not_found", "Batch not found")
    return b


@router.post("/batches")
def create_batch(body: dict = Body(...), authorization: str = Header(default=""), x_api_key: str = Header(default=""),
                 db: Session = Depends(get_db)):
    """Create a batch over an uploaded file. Runs on spare capacity within `completion_window`; billed at the batch rate."""
    def run(c: Caller):
        c.check_tier("batch")
        window = body.get("completion_window", "24h")
        if window not in batch_sys.WINDOWS:
            raise GatewayError(400, "invalid_request", f"completion_window must be one of {list(batch_sys.WINDOWS)}")
        if body.get("endpoint") not in batch_sys.ENDPOINTS:
            raise GatewayError(400, "invalid_request", f"endpoint must be one of {list(batch_sys.ENDPOINTS)}")
        f = _file(db, c, str(body.get("input_file_id")))
        if f.purpose != "batch":
            raise GatewayError(400, "invalid_request", "input_file_id must be a file uploaded with purpose 'batch'")
        lines = batch_sys.validate_lines(get_storage().read_bytes(f.uri) or b"")
        if any(l["url"] != body["endpoint"] for l in lines):
            raise GatewayError(400, "invalid_batch_file", "Every line's url must match the batch endpoint")
        created = datetime.fromtimestamp(gateway().clock(), timezone.utc)
        b = BatchJob(organisation_id=c.organisation_id, project_id=c.project_id, api_key_id=c.key["external_id"],
                     endpoint=body["endpoint"], input_file_id=f.id, completion_window=window,
                     batch_metadata=body.get("metadata"), created_at=created,
                     expires_at=created + timedelta(seconds=batch_sys.WINDOWS[window]))
        db.add(b)
        db.flush()
        spec = batch_sys.BatchSpec(b.id, c.organisation_id, c.project_id, c.key["external_id"], b.endpoint, f.uri,
                                   _uri(c, b.id + "-output"), _uri(c, b.id + "-errors"), batch_sys.WINDOWS[window],
                                   c.serverless_allowed)
        b.external_id = batch_sys.get_batch().submit(spec)
        b.status = "in_progress"
        b.in_progress_at = created
        b.request_counts = {"total": len(lines), "completed": 0, "failed": 0}
        db.commit()
        return batch_out(b)
    return _call(db, authorization, x_api_key, run)


@router.get("/batches")
def list_batches(limit: int = Query(default=20, ge=1, le=100), authorization: str = Header(default=""),
                 x_api_key: str = Header(default=""), db: Session = Depends(get_db)):
    def run(c: Caller):
        rows = db.scalars(select(BatchJob).where(BatchJob.organisation_id == c.organisation_id, BatchJob.project_id == c.project_id)
                          .order_by(BatchJob.created_at.desc(), BatchJob.id).limit(limit))
        return {"object": "list", "data": [batch_out(refresh(db, b)) for b in rows]}
    return _call(db, authorization, x_api_key, run)


@router.get("/batches/{batch_id}")
def get_batch(batch_id: str, authorization: str = Header(default=""), x_api_key: str = Header(default=""),
              db: Session = Depends(get_db)):
    return _call(db, authorization, x_api_key, lambda c: batch_out(refresh(db, _batch(db, c, batch_id))))


@router.post("/batches/{batch_id}/cancel")
def cancel_batch(batch_id: str, authorization: str = Header(default=""), x_api_key: str = Header(default=""),
                 db: Session = Depends(get_db)):
    def run(c: Caller):
        b = _batch(db, c, batch_id)
        if b.status in ("validating", "in_progress"):
            batch_sys.get_batch().cancel(b.external_id)
        return batch_out(refresh(db, b))
    return _call(db, authorization, x_api_key, run)
