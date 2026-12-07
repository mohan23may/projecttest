"""Models and model versions (SPEC.md sections 6 and 9, phase 1).

Every route takes `project_id` as a query parameter, like `/me/access`, and is checked against the `models` service in
the order of SPEC.md 15.4. Stage changes (approve, reject, archive) arrive in phase 4.
"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models, permissions as perm, schemas
from ..adapters.registry import RegistryAdapter, RegistryError, get_registry
from ..auth import current_user
from ..db import get_db
from ..services import registry as reg

router = APIRouter(prefix="/v1")
SERVICE = "models"
MAX_LIMIT = 100


def _model_out(db: Session, m: models.Model) -> dict:
    latest = reg.latest_version(db, m)
    return {"id": m.id, "name": m.name, "source": m.source, "base_model": m.base_model, "description": m.description,
            "license": m.license, "project_id": m.project_id, "created_at": m.created_at.isoformat(),
            "latest_version": _version_out(latest) if latest else None}


def _version_out(v: models.ModelVersion) -> dict:
    return {"id": v.id, "model_id": v.model_id, "version": v.version, "registry_version": v.registry_version, "artifact_uri": v.artifact_uri, "kind": v.kind,
            "stage": v.stage, "created_at": v.created_at.isoformat(), "created_by": v.created_by}


def _page(db: Session, query, limit: int, cursor: str | None, render) -> dict:
    """Offset cursor. The cursor is opaque to clients so it can become a keyset cursor later without an API change."""
    try:
        offset = int(cursor) if cursor else 0
    except ValueError:
        perm.deny("invalid_request", "Bad cursor", 422)
    if offset < 0:
        perm.deny("invalid_request", "Bad cursor", 422)
    rows = list(db.scalars(query.offset(offset).limit(limit + 1)))
    more = len(rows) > limit
    return {"items": [render(r) for r in rows[:limit]], "next_cursor": str(offset + limit) if more else None}


def _audit(db, user, action, target, detail=None):
    db.add(models.AuditLog(organisation_id=user.organisation_id, actor=user.email, action=action, target=target, detail=detail))


def _model_or_404(db: Session, project: models.Project, model_id: str) -> models.Model:
    model = reg.get_model(db, project, model_id)
    if model is None:
        perm.deny("not_found", "Model not found", 404)
    return model


@router.get("/models")
def list_models(project_id: str, source: str | None = Query(default=None, pattern="^(catalogue|fine_tuned|uploaded)$"),
                limit: int = Query(default=50, ge=1, le=MAX_LIMIT), cursor: str | None = None,
                user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    return _page(db, reg.models_query(project, source), limit, cursor, lambda m: _model_out(db, m))


@router.post("/models", status_code=201)
def create_model(project_id: str, body: schemas.ModelIn, user=Depends(current_user), db: Session = Depends(get_db),
                 registry: RegistryAdapter = Depends(get_registry)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    taken = db.scalar(select(func.count()).select_from(models.Model).where(
        models.Model.organisation_id == project.organisation_id, models.Model.project_id == project.id, models.Model.name == body.name))
    if taken:
        perm.deny("already_exists", "A model with this name exists in the project", 409)
    try:
        model = reg.create_model(db, registry, project, user, **body.model_dump())
    except RegistryError as e:
        perm.deny("registry_unavailable", str(e), 502)
    _audit(db, user, "model.create", model.id, {"name": model.name, "source": model.source})
    db.commit()
    return _model_out(db, model)


@router.get("/models/{model_id}")
def get_model(model_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    return _model_out(db, _model_or_404(db, project, model_id))


@router.get("/models/{model_id}/versions")
def list_versions(model_id: str, project_id: str, limit: int = Query(default=50, ge=1, le=MAX_LIMIT), cursor: str | None = None,
                  user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    model = _model_or_404(db, project, model_id)
    return _page(db, reg.versions_query(model), limit, cursor, _version_out)


@router.post("/models/{model_id}/versions", status_code=201)
def register_version(model_id: str, project_id: str, body: schemas.ModelVersionIn, user=Depends(current_user),
                     db: Session = Depends(get_db), registry: RegistryAdapter = Depends(get_registry)):
    """Register an uploaded artifact as a new `candidate` version. Fine-tuned versions are registered by phase 3."""
    project = perm.require(db, user, project_id, "create", SERVICE)
    model = _model_or_404(db, project, model_id)
    if model.source != "uploaded":
        perm.deny("invalid_request", f"Versions of a {model.source} model cannot be uploaded", 409)
    try:
        version = reg.register_version(db, registry, model, user, artifact_uri=body.artifact_uri, kind=body.kind)
    except RegistryError as e:
        perm.deny("registry_unavailable", str(e), 502)
    _audit(db, user, "model_version.register", version.id, {"model_id": model.id, "version": version.version, "stage": "candidate"})
    db.commit()
    return _version_out(version)


@router.get("/model-versions/{version_id}")
def get_version(version_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """A version with its lineage. Dataset, job, evaluation and endpoints are filled in by phases 2 to 4."""
    project = perm.require(db, user, project_id, "read", SERVICE)
    version = reg.get_version(db, project, version_id)
    if version is None:
        perm.deny("not_found", "Model version not found", 404)
    model = db.get(models.Model, version.model_id)
    return {**_version_out(version), "model": {"id": model.id, "name": model.name, "source": model.source},
            "lineage": {"base_model": model.base_model, "dataset_id": version.dataset_id, "job_id": version.job_id,
                        "evaluation_id": version.eval_id, "endpoints": []}}
