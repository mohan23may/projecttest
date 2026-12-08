"""Section 8 handlers. Phase 2 holds event 3 (deploy) and endpoint deletion; later phases add the rest."""
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import config, models
from ..adapters.gateway import GatewayAdapter
from ..adapters.serving import EndpointSpec, Route, ServingAdapter

DEPLOYABLE = {"approved", "live"}  # SPEC.md 5: deploy only from approved. The project switch `require_eval_gate` is phase 4.


class LifecycleError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def choose_routing(max_replicas: int, requested: str | None) -> str:
    """SPEC.md 16.3: Dynamo when there is more than one replica, unless the caller overrides it."""
    if requested:
        return requested
    return "dynamo" if max_replicas > 1 else "direct"


def gpus_in_use(db: Session, project: models.Project) -> int:
    """GPUs held by the project's dedicated and batch endpoints and its queued or running training jobs."""
    endpoints = select(func.coalesce(func.sum(models.Endpoint.max_replicas * models.Endpoint.gpus_per_replica), 0)).where(
        models.Endpoint.organisation_id == project.organisation_id, models.Endpoint.project_id == project.id,
        models.Endpoint.type != "serverless", models.Endpoint.status != "deleted")
    jobs = select(func.coalesce(func.sum(models.TrainingJob.gpu_count), 0)).where(
        models.TrainingJob.organisation_id == project.organisation_id, models.TrainingJob.project_id == project.id,
        models.TrainingJob.status.in_(("queued", "running")))
    return db.scalar(endpoints) + db.scalar(jobs)


def has_cluster(db: Session, project: models.Project) -> bool:
    return bool(db.scalar(select(func.count()).select_from(models.ProjectCluster).where(models.ProjectCluster.project_id == project.id)))


def create_endpoint(db: Session, serving: ServingAdapter, project: models.Project, user: models.User, body) -> models.Endpoint:
    if body.min_replicas > body.max_replicas:
        raise LifecycleError(422, "invalid_request", "min_replicas is more than max_replicas")
    if body.type != "serverless":
        if not has_cluster(db, project):
            raise LifecycleError(409, "no_cluster", "Dedicated and batch endpoints need a cluster attached to the project (SPEC.md 15.2)")
        if not body.gpu_type:
            raise LifecycleError(422, "invalid_request", "gpu_type is required for dedicated and batch endpoints")
        wanted = body.max_replicas * body.gpus_per_replica
        if gpus_in_use(db, project) + wanted > project.gpu_quota:
            raise LifecycleError(403, "quota_exceeded", "The endpoint needs more GPUs than the project has left")
    routing = choose_routing(body.max_replicas, body.routing)
    endpoint = models.Endpoint(organisation_id=project.organisation_id, project_id=project.id, name=body.name, type=body.type,
                               gpu_type=body.gpu_type if body.type != "serverless" else None,
                               gpus_per_replica=body.gpus_per_replica, min_replicas=body.min_replicas,
                               max_replicas=body.max_replicas, engine=body.engine, routing=routing,
                               model_name=f"{project.name}/{body.name}", created_by=user.email)
    spec = EndpointSpec(project.organisation_id, project.id, body.name, body.type, endpoint.gpu_type, body.gpus_per_replica,
                        body.min_replicas, body.max_replicas, body.engine, routing)
    endpoint.external_id = serving.create_endpoint(spec)
    endpoint.status = serving.status(endpoint.external_id).state
    db.add(endpoint)
    db.flush()
    return endpoint


def routes_of(db: Session, endpoint: models.Endpoint) -> list[models.EndpointRoute]:
    return list(db.scalars(select(models.EndpointRoute).where(
        models.EndpointRoute.organisation_id == endpoint.organisation_id, models.EndpointRoute.endpoint_id == endpoint.id)))


def _set_stage(db: Session, version: models.ModelVersion, stage: str) -> None:
    # Catalogue versions are shared by every organisation, so one tenant's deploy never changes their stage.
    if version.organisation_id is not None:
        version.stage = stage


def _still_routed(db: Session, version_id: str) -> bool:
    return bool(db.scalar(select(func.count()).select_from(models.EndpointRoute).where(models.EndpointRoute.model_version_id == version_id)))


def deploy(db: Session, serving: ServingAdapter, gateway: GatewayAdapter, endpoint: models.Endpoint,
           version: models.ModelVersion, model: models.Model) -> list[models.EndpointRoute]:
    """SPEC.md 8, event 3, with the `replace` strategy: the version takes 100 percent of the endpoint's traffic."""
    if endpoint.status != "ready":
        raise LifecycleError(409, "endpoint_not_ready", f"Endpoint is {endpoint.status}")
    if version.stage not in DEPLOYABLE:
        raise LifecycleError(409, "version_not_approved", f"Version {version.version} is {version.stage}; only approved versions deploy")
    route = Route(version.id, version.artifact_uri, version.kind, model.base_model, 100)
    serving.set_routes(endpoint.external_id, [route])     # for a LoRA version the adapter loads it on the base model
    previous = routes_of(db, endpoint)
    for r in previous:
        db.delete(r)
    db.flush()
    db.add(models.EndpointRoute(organisation_id=endpoint.organisation_id, project_id=endpoint.project_id, endpoint_id=endpoint.id,
                                model_version_id=version.id, traffic_percent=100))
    db.flush()
    for r in previous:
        if r.model_version_id != version.id and not _still_routed(db, r.model_version_id):
            _set_stage(db, db.get(models.ModelVersion, r.model_version_id), "approved")
    _set_stage(db, version, "live")
    endpoint.url = config.GATEWAY_URL
    gateway.publish_endpoint(endpoint.id, endpoint.url, endpoint.model_name, endpoint.organisation_id, endpoint.project_id)
    return routes_of(db, endpoint)


def delete_endpoint(db: Session, serving: ServingAdapter, gateway: GatewayAdapter, endpoint: models.Endpoint) -> None:
    """Unpublish first so no traffic reaches a deployment that is going away (acceptance test 7)."""
    gateway.unpublish_endpoint(endpoint.id)
    serving.delete(endpoint.external_id)
    previous = routes_of(db, endpoint)
    for r in previous:
        db.delete(r)
    db.flush()
    for r in previous:
        if not _still_routed(db, r.model_version_id):
            _set_stage(db, db.get(models.ModelVersion, r.model_version_id), "approved")
    endpoint.status = "deleted"
    endpoint.url = None
    endpoint.deleted_at = datetime.now(timezone.utc)
