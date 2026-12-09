"""Endpoints and deploy (SPEC.md sections 6, 8 and 16.3, phase 2).

A serverless endpoint belongs to the `serverless` service; dedicated and batch endpoints belong to `inference`.
Every route takes `?project_id=`. Deploy with `replace` or `canary`; finish a canary with promote or rollback.
Metrics arrive in phase 5b. Deploy refuses a model without an approved licence (programme document A1.6).
"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models, permissions as perm, schemas
from ..adapters.gateway import GatewayAdapter, get_gateway
from ..adapters.serving import ServingAdapter, get_serving
from ..auth import current_user
from ..db import get_db
from ..services import lifecycle, registry as reg
from .common import MAX_LIMIT, audit, page

router = APIRouter(prefix="/v1")
SERVICES = ["inference", "serverless"]


def endpoint_out(db: Session, e: models.Endpoint) -> dict:
    routes = []
    for r in lifecycle.routes_of(db, e):
        v = db.get(models.ModelVersion, r.model_version_id)
        m = db.get(models.Model, v.model_id)
        routes.append({"model_version_id": v.id, "model_id": m.id, "model_name": m.name, "base_model": m.base_model, "version": v.version,
                       "kind": v.kind, "traffic_percent": r.traffic_percent})
    canary = lifecycle.canary_of(db, e)
    for r in routes:
        r["role"] = "canary" if canary and r["model_version_id"] == canary.canary_version_id else "stable"
    return {"id": e.id, "project_id": e.project_id, "name": e.name, "type": e.type, "gpu_type": e.gpu_type,
            "gpus_per_replica": e.gpus_per_replica, "min_replicas": e.min_replicas, "max_replicas": e.max_replicas,
            "engine": e.engine, "routing": e.routing, "status": e.status, "url": e.url, "model": e.model_name,
            "routes": routes, "canary": None if canary is None else {
                "canary_version_id": canary.canary_version_id, "stable_version_id": canary.stable_version_id,
                "started_at": canary.started_at.isoformat(), "started_by": canary.started_by},
            "created_at": e.created_at.isoformat(), "created_by": e.created_by}


def load_endpoint(db: Session, user: models.User, project_id: str, endpoint_id: str, action: str) -> tuple[models.Project, models.Endpoint]:
    """Checks the project, finds the endpoint inside it, then checks the action on the endpoint's own service."""
    project = perm.get_project(db, user, project_id)
    endpoint = db.scalar(select(models.Endpoint).where(
        models.Endpoint.id == endpoint_id, models.Endpoint.organisation_id == user.organisation_id,
        models.Endpoint.project_id == project.id, models.Endpoint.status != "deleted"))
    if endpoint is None:
        perm.require_any(db, user, project_id, "read", SERVICES)  # someone with no access gets the access error first
        perm.deny("not_found", "Endpoint not found", 404)
    perm.require(db, user, project_id, action, perm.ENDPOINT_SERVICE[endpoint.type])
    return project, endpoint


def _raise(e: lifecycle.LifecycleError):
    perm.deny(e.code, e.message, e.status)


@router.get("/endpoints")
def list_endpoints(project_id: str, limit: int = Query(default=50, ge=1, le=MAX_LIMIT), cursor: str | None = None,
                   user=Depends(current_user), db: Session = Depends(get_db)):
    project, readable = perm.require_any(db, user, project_id, "read", SERVICES)
    types = [t for t, s in perm.ENDPOINT_SERVICE.items() if s in readable]
    q = (select(models.Endpoint).where(models.Endpoint.organisation_id == user.organisation_id, models.Endpoint.project_id == project.id,
                                       models.Endpoint.status != "deleted", models.Endpoint.type.in_(types))
         .order_by(models.Endpoint.name, models.Endpoint.id))
    return page(db, q, limit, cursor, lambda e: endpoint_out(db, e))


@router.post("/endpoints", status_code=201)
def create_endpoint(project_id: str, body: schemas.EndpointIn, user=Depends(current_user), db: Session = Depends(get_db),
                    serving: ServingAdapter = Depends(get_serving)):
    project = perm.require(db, user, project_id, "create", perm.ENDPOINT_SERVICE[body.type])
    taken = db.scalar(select(models.Endpoint.id).where(
        models.Endpoint.organisation_id == user.organisation_id, models.Endpoint.project_id == project.id,
        models.Endpoint.name == body.name, models.Endpoint.status != "deleted"))
    if taken:
        perm.deny("already_exists", "An endpoint with this name exists in the project", 409)
    try:
        endpoint = lifecycle.create_endpoint(db, serving, project, user, body)
    except lifecycle.LifecycleError as e:
        _raise(e)
    audit(db, user, "endpoint.create", endpoint.id, {"after": {"name": endpoint.name, "type": endpoint.type, "routing": endpoint.routing}})
    db.commit()
    return endpoint_out(db, endpoint)


@router.get("/endpoints/{endpoint_id}")
def get_endpoint(endpoint_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    _, endpoint = load_endpoint(db, user, project_id, endpoint_id, "read")
    return endpoint_out(db, endpoint)


@router.post("/endpoints/{endpoint_id}/deploy")
def deploy(endpoint_id: str, project_id: str, body: schemas.DeployIn, user=Depends(current_user), db: Session = Depends(get_db),
           serving: ServingAdapter = Depends(get_serving), gateway: GatewayAdapter = Depends(get_gateway)):
    project, endpoint = load_endpoint(db, user, project_id, endpoint_id, "create")
    version = reg.get_version(db, project, body.model_version_id)
    if version is None:
        perm.deny("not_found", "Model version not found", 404)
    before = _split(db, endpoint)
    try:
        licence_gate(db, version)
        auto = lifecycle.deploy(db, serving, gateway, endpoint, version, db.get(models.Model, version.model_id),
                                lifecycle.settings_for(db, project), body.strategy, body.traffic_percent, user.email)
    except lifecycle.LifecycleError as e:
        _raise(e)
    if auto:
        audit(db, user, "model_version.stage", version.id, {"before": "candidate", "after": "approved",
                                                            "reason": "require_eval_gate is off"})
    audit(db, user, "endpoint.deploy", endpoint.id, {"before": before, "after": _split(db, endpoint), "strategy": body.strategy})
    db.commit()
    return endpoint_out(db, endpoint)


def licence_gate(db: Session, version: models.ModelVersion) -> None:
    """Programme document A1.6: a model without an approved licence cannot be deployed (app/products/inference)."""
    from ..products.inference.catalogue import check_deployable
    check_deployable(db, db.get(models.Model, version.model_id))


def _split(db: Session, endpoint: models.Endpoint) -> dict:
    return {r.model_version_id: r.traffic_percent for r in lifecycle.routes_of(db, endpoint)}


def _finish(endpoint_id, project_id, user, db, serving, action):
    _, endpoint = load_endpoint(db, user, project_id, endpoint_id, "create")
    before = _split(db, endpoint)
    try:
        (lifecycle.promote if action == "promote" else lifecycle.rollback)(db, serving, endpoint)
    except lifecycle.LifecycleError as e:
        _raise(e)
    audit(db, user, f"endpoint.{action}", endpoint.id, {"before": before, "after": _split(db, endpoint)})
    db.commit()
    return endpoint_out(db, endpoint)


@router.post("/endpoints/{endpoint_id}/promote")
def promote(endpoint_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
            serving: ServingAdapter = Depends(get_serving)):
    """The canary takes 100 percent; the previous version leaves the endpoint (SPEC.md 8, event 4)."""
    return _finish(endpoint_id, project_id, user, db, serving, "promote")


@router.post("/endpoints/{endpoint_id}/rollback")
def rollback(endpoint_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
             serving: ServingAdapter = Depends(get_serving)):
    """Removes the canary and restores the stable version at 100 percent."""
    return _finish(endpoint_id, project_id, user, db, serving, "rollback")


@router.delete("/endpoints/{endpoint_id}", status_code=204)
def delete_endpoint(endpoint_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
                    serving: ServingAdapter = Depends(get_serving), gateway: GatewayAdapter = Depends(get_gateway)):
    _, endpoint = load_endpoint(db, user, project_id, endpoint_id, "create")
    lifecycle.delete_endpoint(db, serving, gateway, endpoint)
    audit(db, user, "endpoint.delete", endpoint.id, {"before": {"status": "ready"}, "after": {"status": "deleted"}})
    db.commit()
