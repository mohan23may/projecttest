"""Section 8 handlers for serving (events 3 and 4) and the model version stage machine (SPEC.md 5)."""
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import config, models
from ..adapters.gateway import GatewayAdapter
from ..adapters.serving import EndpointSpec, Route, ServingAdapter

SERVING_STAGES = ("approved", "canary", "live")   # a version in one of these may be routed to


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
    """GPUs held by the project's dedicated and batch endpoints, its queued or running training jobs and its bare-metal nodes."""
    endpoints = select(func.coalesce(func.sum(models.Endpoint.max_replicas * models.Endpoint.gpus_per_replica), 0)).where(
        models.Endpoint.organisation_id == project.organisation_id, models.Endpoint.project_id == project.id,
        models.Endpoint.type != "serverless", models.Endpoint.status != "deleted")
    jobs = select(func.coalesce(func.sum(models.TrainingJob.gpu_count), 0)).where(
        models.TrainingJob.organisation_id == project.organisation_id, models.TrainingJob.project_id == project.id,
        models.TrainingJob.status.in_(("queued", "running")))
    bare_metal = select(func.coalesce(func.sum(models.BareMetalAllocation.nodes * models.BareMetalAllocation.gpus_per_node), 0)).where(
        models.BareMetalAllocation.organisation_id == project.organisation_id, models.BareMetalAllocation.project_id == project.id,
        models.BareMetalAllocation.status == "allocated")
    return db.scalar(endpoints) + db.scalar(jobs) + db.scalar(bare_metal)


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
    db.add(endpoint)
    db.flush()
    spec = EndpointSpec(endpoint.id, project.organisation_id, project.id, body.name, body.type, endpoint.gpu_type,
                        body.gpus_per_replica, body.min_replicas, body.max_replicas, body.engine, routing)
    endpoint.external_id = serving.create_endpoint(spec)
    endpoint.status = serving.status(endpoint.external_id).state
    return endpoint


def settings_for(db: Session, project: models.Project) -> models.ProjectSettings:
    s = db.get(models.ProjectSettings, project.id)
    if s is None:
        s = models.ProjectSettings(project_id=project.id, organisation_id=project.organisation_id,
                                   require_eval_gate=True, auto_approve=False, max_regression=0.0)
        db.add(s)
        db.flush()
    return s


def routes_of(db: Session, endpoint: models.Endpoint) -> list[models.EndpointRoute]:
    return list(db.scalars(select(models.EndpointRoute).where(
        models.EndpointRoute.organisation_id == endpoint.organisation_id, models.EndpointRoute.endpoint_id == endpoint.id)
        .order_by(models.EndpointRoute.traffic_percent.desc())))


def canary_of(db: Session, endpoint: models.Endpoint) -> models.EndpointCanary | None:
    return db.get(models.EndpointCanary, endpoint.id)


def restage(db: Session, version_id: str) -> None:
    """Derives a serving version's stage from its routes: stable somewhere -> live; only as a canary -> canary;
    no longer routed -> approved. Catalogue versions are shared by every organisation and keep their stage."""
    db.flush()
    v = db.get(models.ModelVersion, version_id)
    if v is None or v.organisation_id is None or v.stage not in SERVING_STAGES:
        return
    routes = list(db.scalars(select(models.EndpointRoute).where(models.EndpointRoute.model_version_id == v.id)))
    canary_endpoints = set(db.scalars(select(models.EndpointCanary.endpoint_id).where(models.EndpointCanary.canary_version_id == v.id)))
    if any(r.endpoint_id not in canary_endpoints for r in routes):
        v.stage = "live"
    elif routes:
        v.stage = "canary"
    else:
        v.stage = "approved"


def _check_deployable(db: Session, version: models.ModelVersion, settings: models.ProjectSettings) -> bool:
    """Returns True when the version had to be approved on the way because the project does not require the gate."""
    if version.stage in SERVING_STAGES:
        return False
    if version.stage == "candidate" and not settings.require_eval_gate:
        version.stage = "approved"
        return True
    if version.stage == "candidate":
        raise LifecycleError(409, "version_not_approved",
                             f"Version {version.version} is a candidate; it must pass evaluation and be approved first")
    raise LifecycleError(409, "version_not_deployable", f"Version {version.version} is {version.stage}")


def _route(version: models.ModelVersion, model: models.Model, percent: int) -> Route:
    return Route(version.id, version.artifact_uri, version.kind, model.base_model, percent)


def _publish(gateway: GatewayAdapter, endpoint: models.Endpoint) -> None:
    endpoint.url = config.GATEWAY_URL
    gateway.publish_endpoint(endpoint.id, endpoint.url, endpoint.model_name, endpoint.organisation_id, endpoint.project_id)


def deploy(db: Session, serving: ServingAdapter, gateway: GatewayAdapter, endpoint: models.Endpoint,
           version: models.ModelVersion, model: models.Model, settings: models.ProjectSettings,
           strategy: str = "replace", traffic_percent: int | None = None, actor: str = "console") -> bool:
    """SPEC.md 8, event 3. `replace` gives the version 100 percent. `canary` adds it beside the stable route.
    Returns True when the version was approved on the way (require_eval_gate is off)."""
    if endpoint.status != "ready":
        raise LifecycleError(409, "endpoint_not_ready", f"Endpoint is {endpoint.status}")
    if canary_of(db, endpoint) is not None:
        raise LifecycleError(409, "canary_in_progress", "Promote or roll back the canary on this endpoint first")
    current = routes_of(db, endpoint)
    if strategy == "canary":
        if traffic_percent is None or not 1 <= traffic_percent <= 99:
            raise LifecycleError(422, "invalid_request", "A canary needs traffic_percent from 1 to 99")
        if len(current) != 1:
            raise LifecycleError(409, "no_stable_route", "A canary needs one stable version on the endpoint; deploy with replace first")
        if current[0].model_version_id == version.id:
            raise LifecycleError(409, "already_serving", "This version already serves the endpoint")
    elif traffic_percent not in (None, 100):
        raise LifecycleError(422, "invalid_request", "replace always sends 100 percent; use strategy canary for a split")
    auto_approved = _check_deployable(db, version, settings)

    if strategy == "replace":
        serving.set_routes(endpoint.external_id, [_route(version, model, 100)])   # LoRA versions load on their base model
        for r in current:
            db.delete(r)
        db.flush()
        db.add(models.EndpointRoute(organisation_id=endpoint.organisation_id, project_id=endpoint.project_id,
                                    endpoint_id=endpoint.id, model_version_id=version.id, traffic_percent=100))
    else:
        stable = current[0]
        stable_version = db.get(models.ModelVersion, stable.model_version_id)
        stable_model = db.get(models.Model, stable_version.model_id)
        serving.set_routes(endpoint.external_id, [_route(stable_version, stable_model, 100 - traffic_percent),
                                                  _route(version, model, traffic_percent)])
        stable.traffic_percent = 100 - traffic_percent
        db.add(models.EndpointRoute(organisation_id=endpoint.organisation_id, project_id=endpoint.project_id,
                                    endpoint_id=endpoint.id, model_version_id=version.id, traffic_percent=traffic_percent))
        db.add(models.EndpointCanary(endpoint_id=endpoint.id, organisation_id=endpoint.organisation_id,
                                     project_id=endpoint.project_id, canary_version_id=version.id,
                                     stable_version_id=stable_version.id, started_by=actor))
    db.flush()
    for vid in {r.model_version_id for r in current} | {version.id}:
        restage(db, vid)
    _publish(gateway, endpoint)
    return auto_approved


def _finish_canary(db: Session, serving: ServingAdapter, endpoint: models.Endpoint, keep_version_id: str) -> tuple[str, str]:
    canary = canary_of(db, endpoint)
    if canary is None:
        raise LifecycleError(409, "no_canary", "There is no canary on this endpoint")
    keep = db.get(models.ModelVersion, keep_version_id)
    serving.set_routes(endpoint.external_id, [_route(keep, db.get(models.Model, keep.model_id), 100)])
    for r in routes_of(db, endpoint):
        if r.model_version_id == keep_version_id:
            r.traffic_percent = 100
        else:
            db.delete(r)
    pair = (canary.canary_version_id, canary.stable_version_id)
    db.delete(canary)
    db.flush()
    for vid in pair:
        restage(db, vid)
    return pair


def promote(db: Session, serving: ServingAdapter, endpoint: models.Endpoint) -> tuple[str, str]:
    """SPEC.md 8, event 4: the canary takes 100 percent; the previous version leaves the endpoint."""
    canary = canary_of(db, endpoint)
    return _finish_canary(db, serving, endpoint, canary.canary_version_id if canary else "")


def rollback(db: Session, serving: ServingAdapter, endpoint: models.Endpoint) -> tuple[str, str]:
    """Undoes a canary: the stable version is restored at 100 percent."""
    canary = canary_of(db, endpoint)
    return _finish_canary(db, serving, endpoint, canary.stable_version_id if canary else "")


def delete_endpoint(db: Session, serving: ServingAdapter, gateway: GatewayAdapter, endpoint: models.Endpoint) -> None:
    """Unpublish first so no traffic reaches a deployment that is going away (acceptance test 7)."""
    gateway.unpublish_endpoint(endpoint.id)
    serving.delete(endpoint.external_id)
    canary = canary_of(db, endpoint)
    if canary is not None:
        db.delete(canary)
    previous = routes_of(db, endpoint)
    for r in previous:
        db.delete(r)
    db.flush()
    for r in previous:
        restage(db, r.model_version_id)
    endpoint.status = "deleted"
    endpoint.url = None
    endpoint.deleted_at = datetime.now(timezone.utc)


# Manual stage changes (SPEC.md 6: approve, reject, archive).

def _own(version: models.ModelVersion) -> None:
    if version.organisation_id is None:
        raise LifecycleError(409, "catalogue_version", "Catalogue versions are managed by Sharon AI")


def latest_evaluation(db: Session, version: models.ModelVersion) -> models.Evaluation | None:
    return db.scalar(select(models.Evaluation).where(
        models.Evaluation.organisation_id == version.organisation_id, models.Evaluation.model_version_id == version.id,
        models.Evaluation.status == "succeeded").order_by(models.Evaluation.finished_at.desc()).limit(1))


def approve(db: Session, version: models.ModelVersion, settings: models.ProjectSettings) -> None:
    _own(version)
    if version.stage != "candidate":
        raise LifecycleError(409, "invalid_stage", f"Only a candidate can be approved; this version is {version.stage}")
    if settings.require_eval_gate:
        ev = latest_evaluation(db, version)
        if ev is None or not ev.gate_passed:
            raise LifecycleError(409, "eval_gate_not_passed", "The latest evaluation has not passed the gate")
    version.stage = "approved"


def reject(db: Session, version: models.ModelVersion) -> None:
    _own(version)
    if version.stage not in ("candidate", "approved"):
        raise LifecycleError(409, "invalid_stage", f"A {version.stage} version cannot be rejected")
    version.stage = "rejected"


def archive(db: Session, version: models.ModelVersion) -> None:
    _own(version)
    if db.scalar(select(func.count()).select_from(models.EndpointRoute).where(models.EndpointRoute.model_version_id == version.id)):
        raise LifecycleError(409, "version_in_use", "Remove the version from its endpoints first")
    if version.stage == "archived":
        raise LifecycleError(409, "invalid_stage", "Already archived")
    version.stage = "archived"
