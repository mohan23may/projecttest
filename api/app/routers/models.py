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
from ..services import lifecycle, registry as reg
from .common import MAX_LIMIT, audit as _audit, page as _page

router = APIRouter(prefix="/v1")
SERVICE = "models"


def _model_out(db: Session, m: models.Model) -> dict:
    latest = reg.latest_version(db, m)
    return {"id": m.id, "name": m.name, "source": m.source, "base_model": m.base_model, "description": m.description,
            "license": m.license, "project_id": m.project_id, "created_at": m.created_at.isoformat(),
            "latest_version": _version_out(latest) if latest else None}


def _version_out(v: models.ModelVersion) -> dict:
    return {"id": v.id, "model_id": v.model_id, "version": v.version, "registry_version": v.registry_version, "artifact_uri": v.artifact_uri, "kind": v.kind,
            "stage": v.stage, "created_at": v.created_at.isoformat(), "created_by": v.created_by}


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
        version = reg.register_version(db, registry, model, user.email, artifact_uri=body.artifact_uri, kind=body.kind)
    except RegistryError as e:
        perm.deny("registry_unavailable", str(e), 502)
    _audit(db, user, "model_version.register", version.id, {"model_id": model.id, "version": version.version, "stage": "candidate"})
    db.commit()
    return _version_out(version)


@router.get("/model-versions/{version_id}")
def get_version(version_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """A version with its lineage. Endpoints are this project's only; dataset, job and evaluation are filled in by phases 3 and 4."""
    project = perm.require(db, user, project_id, "read", SERVICE)
    version = reg.get_version(db, project, version_id)
    if version is None:
        perm.deny("not_found", "Model version not found", 404)
    model = db.get(models.Model, version.model_id)
    serving = db.execute(select(models.Endpoint.id, models.Endpoint.name, models.EndpointRoute.traffic_percent)
                         .join(models.EndpointRoute, models.EndpointRoute.endpoint_id == models.Endpoint.id)
                         .where(models.EndpointRoute.model_version_id == version.id,
                                models.EndpointRoute.organisation_id == project.organisation_id,
                                models.EndpointRoute.project_id == project.id)).all()
    return {**_version_out(version), "model": {"id": model.id, "name": model.name, "source": model.source},
            "lineage": {"base_model": model.base_model, "dataset_id": version.dataset_id, "job_id": version.job_id,
                        "evaluation_id": version.eval_id,
                        "endpoints": [{"id": e.id, "name": e.name, "traffic_percent": e.traffic_percent} for e in serving]}}


def _stage_change(version_id: str, project_id: str, user, db: Session, change, action: str = "create",
                  not_author: bool = False) -> dict:
    """Approve, reject or archive (SPEC.md 15.3). Approve and reject are decisions: they need `manage` (project admins
    and organisation admins), and the approver may not be the version's author (separation of duties). Archive needs
    `create`."""
    project = perm.require(db, user, project_id, action, SERVICE)
    version = reg.get_version(db, project, version_id)
    if version is None:
        perm.deny("not_found", "Model version not found", 404)
    if not_author and version.created_by == user.email:
        perm.deny("separation_of_duties", "The author of a model version cannot approve it; ask another project admin")
    before = version.stage
    try:
        change(db, version, lifecycle.settings_for(db, project))
    except lifecycle.LifecycleError as e:
        perm.deny(e.code, e.message, e.status)
    _audit(db, user, "model_version.stage", version.id, {"before": before, "after": version.stage})
    db.commit()
    return _version_out(version)


@router.post("/model-versions/{version_id}/approve")
def approve(version_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """Needs `manage`, an approver who is not the version's author, and a passed evaluation while the project's
    `require_eval_gate` is on."""
    return _stage_change(version_id, project_id, user, db, lambda d, v, s: lifecycle.approve(d, v, s), "manage", True)


@router.post("/model-versions/{version_id}/reject")
def reject(version_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    return _stage_change(version_id, project_id, user, db, lambda d, v, s: lifecycle.reject(d, v), "manage")


@router.post("/model-versions/{version_id}/archive")
def archive(version_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    return _stage_change(version_id, project_id, user, db, lambda d, v, s: lifecycle.archive(d, v))
