"""Datasets (SPEC.md sections 6 and 9, phase 3). Part of the `models` service, like the rest of the model lifecycle."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config, models, permissions as perm, schemas
from ..adapters.storage import StorageAdapter, get_storage
from ..auth import current_user
from ..db import get_db
from ..services.datasets import FORMAT_KIND, validate_jsonl
from .common import MAX_LIMIT, audit, page

router = APIRouter(prefix="/v1")
SERVICE = "models"


def dataset_out(d: models.Dataset) -> dict:
    return {"id": d.id, "project_id": d.project_id, "name": d.name, "uri": d.uri, "format": d.format,
            "kind": FORMAT_KIND.get(d.format, "chat"), "rows": d.rows,
            "size_bytes": d.size_bytes, "status": d.status, "validation": d.validation, "classification": d.classification,
            "created_at": d.created_at.isoformat(), "created_by": d.created_by}


def project_prefix(project: models.Project) -> str:
    return f"s3://{config.DATASET_BUCKET}/{project.organisation_id}/{project.id}/"


def load_dataset(db: Session, project: models.Project, dataset_id: str) -> models.Dataset:
    d = db.scalar(select(models.Dataset).where(models.Dataset.id == dataset_id, models.Dataset.organisation_id == project.organisation_id,
                                               models.Dataset.project_id == project.id))
    if d is None:
        perm.deny("not_found", "Dataset not found", 404)
    return d


def _convert(storage: StorageAdapter, d: models.Dataset) -> dict:
    """`documents` datasets: turn the uploaded file into training text next to it (`<id>.jsonl`)."""
    import json
    import zipfile
    from pathlib import PurePosixPath
    from ..services import documents
    source = d.uri
    raw = storage.read_bytes(source)
    if raw is None:
        perm.deny("upload_missing", "Nothing has been uploaded to the dataset's location yet", 409)
    try:
        records, report = documents.convert(PurePosixPath(source).name, raw)
    except (ValueError, OSError, zipfile.BadZipFile) as e:          # a broken zip, too many files
        perm.deny("invalid_upload", str(e), 422)
    d.uri = source.rsplit("/", 1)[0] + ".jsonl"
    storage.put(d.uri, "\n".join(json.dumps(r, ensure_ascii=False) for r in records).encode())
    d.format = "jsonl"
    return {"source_uri": source, **report}


def _validate(db: Session, storage: StorageAdapter, d: models.Dataset) -> None:
    source = _convert(storage, d) if d.format == "documents" else None
    size = storage.size(d.uri)
    if size is None:
        perm.deny("upload_missing", "Nothing has been uploaded to the dataset's location yet", 409)
    kind = FORMAT_KIND.get(d.format, "chat")
    project = db.get(models.Project, d.project_id)
    result = validate_jsonl(storage.read_lines(d.uri), kind, project_prefix(project),
                            (lambda uri: storage.size(uri) is not None) if kind == "multimodal" else None)
    if source is not None:
        result["documents"] = source
    d.size_bytes, d.rows, d.validation = size, result["valid_rows"], result
    d.status = "ready" if result["error_count"] == 0 else "invalid"


@router.get("/datasets")
def list_datasets(project_id: str, limit: int = Query(default=50, ge=1, le=MAX_LIMIT), cursor: str | None = None,
                  user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    q = (select(models.Dataset).where(models.Dataset.organisation_id == user.organisation_id, models.Dataset.project_id == project.id)
         .order_by(models.Dataset.created_at.desc(), models.Dataset.id))
    return page(db, q, limit, cursor, dataset_out)


@router.post("/datasets", status_code=201)
def create_dataset(project_id: str, body: schemas.DatasetIn, user=Depends(current_user), db: Session = Depends(get_db),
                   storage: StorageAdapter = Depends(get_storage)):
    """Without `uri`, returns a pre-signed upload URL; after the upload, call `POST /datasets/{id}/complete`."""
    project = perm.require(db, user, project_id, "create", SERVICE)
    if db.scalar(select(models.Dataset.id).where(models.Dataset.organisation_id == user.organisation_id,
                                                 models.Dataset.project_id == project.id, models.Dataset.name == body.name)):
        perm.deny("already_exists", "A dataset with this name exists in the project", 409)
    prefix = project_prefix(project)
    if body.uri is not None and (not body.uri.startswith(prefix) or ".." in body.uri):
        perm.deny("uri_outside_project", f"Point only to data under {prefix}", 422)
    d = models.Dataset(organisation_id=project.organisation_id, project_id=project.id, name=body.name, format=body.format,
                       uri=body.uri or "", created_by=user.email, classification=body.classification)
    db.add(d)
    db.flush()
    upload = None
    if body.format == "documents":
        from pathlib import PurePosixPath
        from ..services.documents import DOCUMENT_EXTENSIONS
        name = PurePosixPath((body.filename or "").replace("\\", "/")).name
        ext = PurePosixPath(name).suffix.lower()
        if ext not in DOCUMENT_EXTENSIONS or body.uri is not None:
            perm.deny("invalid_request", f"documents need a filename ending in one of {sorted(DOCUMENT_EXTENSIONS)}", 422)
        d.uri = f"{prefix}datasets/{d.id}/source{ext}"
        target = storage.upload_url(d.uri)
        upload = {"url": target.url, "method": "PUT", "expires_at": target.expires_at}
    elif body.uri is None:
        d.uri = f"{prefix}datasets/{d.id}.jsonl"
        target = storage.upload_url(d.uri)
        upload = {"url": target.url, "method": "PUT", "expires_at": target.expires_at}
    else:
        _validate(db, storage, d)
    audit(db, user, "dataset.create", d.id, {"after": {"name": d.name, "status": d.status, "classification": d.classification}})
    db.commit()
    return {**dataset_out(d), "upload": upload}


@router.get("/datasets/{dataset_id}")
def get_dataset(dataset_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    return dataset_out(load_dataset(db, project, dataset_id))


@router.post("/datasets/{dataset_id}/complete")
def complete_upload(dataset_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
                    storage: StorageAdapter = Depends(get_storage)):
    """Checks the uploaded file and records the row count and validation result."""
    project = perm.require(db, user, project_id, "create", SERVICE)
    d = load_dataset(db, project, dataset_id)
    before = d.status
    _validate(db, storage, d)
    audit(db, user, "dataset.validate", d.id, {"before": before, "after": d.status})
    db.commit()
    return dataset_out(d)
