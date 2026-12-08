"""Console (control-plane) routes of the inference products. Signed-in users, `?project_id=` on every route, the
SPEC.md 15.4 permission check, and an audit record for every change. The values here are requests to the gateway
(Token Router) and the serving system: the console stores what was asked for and pushes it through the adapters;
the gateway enforces it (SPEC.md 17.2).

- A1.3 gateway policy: `/v1/inference/policies`
- A1.6 catalogue gate: `/v1/inference/catalogue`, `/v1/inference/models/{id}/provenance`
- A1.8 serverless: `/v1/inference/serverless/models` (public), `/v1/inference/serverless/signup`
- A1.14 prompt caching: `/v1/inference/cache-stats`; A1.5 reconciliation: `/v1/inference/reconciliation`
- A1.18 reserved throughput: `/v1/inference/reservations`
- A1.19 model routing: `/v1/inference/routes`
- A1.21 LoRA adapters: `/v1/inference/adapters`
- A1.22 onboarding pipeline: `/v1/inference/onboarding`
"""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import models, permissions as perm
from ...adapters.gateway import GatewayAdapter, get_gateway
from ...adapters.orchestration import OrchestrationAdapter, get_orchestration
from ...adapters.serving import LoraLimitError, ServingAdapter, get_serving
from ...auth import current_user, operator
from ...db import get_db
from ...routers.common import MAX_LIMIT, audit, page
from ...routers.endpoints import load_endpoint
from ...services import lifecycle, registry as reg
from . import onboarding as pipeline, usage
from .catalogue import CATALOGUE_PROVENANCE, SERVERLESS, catalogue_entry, check_deployable, licence_status, published_serverless, \
    serverless_entry
from .tables import GatewayPolicy, LoraAdapter, ModelProvenance, OnboardingRun, Reservation, RoutingRule, ServerlessSignup

router = APIRouter(prefix="/v1/inference", tags=["inference"])
internal = APIRouter(prefix="/v1/internal/inference", dependencies=[Depends(operator)], tags=["inference operator"])
SERVICES = ["inference", "serverless"]
RESERVABLE_SHARE = 0.5      # at most half of a model's shared pool can be reserved; the rest stays shared


def gw() -> GatewayAdapter:
    g = get_gateway()
    if not getattr(g, "serverless_models", None):
        g.configure_serverless(published_serverless())
    return g


def _iso(t: datetime | None) -> str | None:
    return None if t is None else (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).isoformat()


def _window(start: datetime | None, end: datetime | None) -> tuple[datetime, datetime]:
    now = datetime.fromtimestamp(get_gateway().clock(), timezone.utc)
    end = end or now + timedelta(seconds=1)
    return start or end - timedelta(days=31), end


# ---- A1.3 gateway policy ----

class PolicyIn(BaseModel):
    model_config = {"extra": "forbid"}
    requests_per_minute: int | None = Field(default=None, ge=1, le=1_000_000)
    tokens_per_minute: int | None = Field(default=None, ge=1, le=100_000_000)
    token_budget: int | None = Field(default=None, ge=0)            # tokens per calendar month (UTC)
    approved_models: list[str] | None = Field(default=None, max_length=200)


def policy_out(p: GatewayPolicy) -> dict:
    return {"id": p.id, "scope": "key" if p.api_key_id else "project", "api_key_id": p.api_key_id,
            "requests_per_minute": p.requests_per_minute, "tokens_per_minute": p.tokens_per_minute,
            "token_budget": p.token_budget, "approved_models": p.approved_models, "updated_by": p.updated_by,
            "updated_at": _iso(p.updated_at)}


def _push_policy(g, p: GatewayPolicy, key: models.ApiKey | None) -> None:
    value = {"requests_per_minute": p.requests_per_minute, "tokens_per_minute": p.tokens_per_minute,
             "token_budget": p.token_budget, "approved_models": p.approved_models}
    g.set_policy("key", key.external_id, value) if key else g.set_policy("project", p.project_id, value)


@router.get("/policies")
def list_policies(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "read", SERVICES)
    rows = db.scalars(select(GatewayPolicy).where(GatewayPolicy.organisation_id == user.organisation_id,
                                                  GatewayPolicy.project_id == project.id).order_by(GatewayPolicy.api_key_id))
    return {"items": [policy_out(p) for p in rows]}


def _set_policy(db, user, project, key: models.ApiKey | None, body: PolicyIn) -> dict:
    p = db.scalar(select(GatewayPolicy).where(GatewayPolicy.organisation_id == user.organisation_id,
                                              GatewayPolicy.project_id == project.id,
                                              GatewayPolicy.api_key_id == (key.id if key else None)))
    before = policy_out(p) if p else None
    if p is None:
        p = GatewayPolicy(organisation_id=project.organisation_id, project_id=project.id, api_key_id=key.id if key else None,
                          updated_by=user.email)
        db.add(p)
    for k, v in body.model_dump().items():
        setattr(p, k, v)
    p.updated_by, p.updated_at = user.email, datetime.now(timezone.utc)
    db.flush()
    _push_policy(gw(), p, key)
    audit(db, user, "inference.policy.set", key.id if key else project.id, {"before": before, "after": policy_out(p)})
    db.commit()
    return policy_out(p)


@router.put("/policies/project")
def set_project_policy(project_id: str, body: PolicyIn, user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "manage", SERVICES)
    return _set_policy(db, user, project, None, body)


def _key(db, user, project, api_key_id) -> models.ApiKey:
    key = db.scalar(select(models.ApiKey).where(models.ApiKey.id == api_key_id, models.ApiKey.organisation_id == user.organisation_id,
                                                models.ApiKey.project_id == project.id))
    if key is None:
        perm.deny("not_found", "API key not found", 404)
    return key


@router.put("/policies/keys/{api_key_id}")
def set_key_policy(api_key_id: str, project_id: str, body: PolicyIn, user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "manage", SERVICES)
    return _set_policy(db, user, project, _key(db, user, project, api_key_id), body)


@router.delete("/policies/keys/{api_key_id}", status_code=204)
def delete_key_policy(api_key_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "manage", SERVICES)
    key = _key(db, user, project, api_key_id)
    p = db.scalar(select(GatewayPolicy).where(GatewayPolicy.organisation_id == user.organisation_id,
                                              GatewayPolicy.project_id == project.id, GatewayPolicy.api_key_id == key.id))
    if p is None:
        perm.deny("not_found", "No policy for this key", 404)
    gw().set_policy("key", key.external_id, None)
    audit(db, user, "inference.policy.delete", key.id, {"before": policy_out(p)})
    db.delete(p)
    db.commit()


# ---- A1.6 catalogue gate ----

@router.get("/catalogue")
def catalogue(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """The approved list: catalogue models with licence and provenance, and the project's own models' gate status."""
    project, _ = perm.require_any(db, user, project_id, "read", SERVICES)
    own = db.scalars(select(models.Model).where(models.Model.organisation_id == user.organisation_id,
                                                models.Model.project_id == project.id).order_by(models.Model.name))
    items = [catalogue_entry(n) for n in CATALOGUE_PROVENANCE]
    return {"items": items, "approved": [i["name"] for i in items if i["licence_approved"]],
            "project_models": [{"model_id": m.id, "name": m.name, "source": m.source, "base_model": m.base_model,
                                **licence_status(db, m)} for m in own]}


class ProvenanceIn(BaseModel):
    model_config = {"extra": "forbid"}
    licence_id: str = Field(min_length=1, max_length=100)
    source_repo: str | None = Field(default=None, max_length=300)
    revision: str | None = Field(default=None, max_length=100)
    sha256: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")
    model_card: dict | None = None


def provenance_out(p: ModelProvenance) -> dict:
    return {"model_id": p.model_id, "licence_id": p.licence_id, "source_repo": p.source_repo, "revision": p.revision,
            "sha256": p.sha256, "model_card": p.model_card, "recorded_by": p.recorded_by, "recorded_at": _iso(p.recorded_at)}


def record_provenance(db: Session, user, project: models.Project, model: models.Model, body: ProvenanceIn) -> ModelProvenance:
    p = db.scalar(select(ModelProvenance).where(ModelProvenance.model_id == model.id,
                                                ModelProvenance.organisation_id == user.organisation_id))
    before = provenance_out(p) if p else None
    if p is None:
        p = ModelProvenance(model_id=model.id, organisation_id=project.organisation_id, project_id=project.id, recorded_by=user.email)
        db.add(p)
    for k, v in body.model_dump().items():
        setattr(p, k, v)
    p.recorded_by, p.recorded_at = user.email, datetime.now(timezone.utc)
    db.flush()
    audit(db, user, "inference.provenance.set", model.id, {"before": before, "after": provenance_out(p)})
    _refresh_blocks(db, model)
    return p


def _refresh_blocks(db: Session, model: models.Model) -> None:
    """Stops serving an endpoint whose models lose their approved licence, and resumes it when they regain it."""
    version_ids = set(db.scalars(select(models.ModelVersion.id).where(models.ModelVersion.model_id == model.id)))
    endpoint_ids = set(db.scalars(select(models.EndpointRoute.endpoint_id).where(
        models.EndpointRoute.organisation_id == model.organisation_id, models.EndpointRoute.model_version_id.in_(version_ids))))
    endpoint_ids |= set(db.scalars(select(LoraAdapter.endpoint_id).where(
        LoraAdapter.organisation_id == model.organisation_id, LoraAdapter.model_version_id.in_(version_ids),
        LoraAdapter.status == "loaded")))
    for eid in endpoint_ids:
        routed = db.scalars(select(models.EndpointRoute.model_version_id).where(models.EndpointRoute.endpoint_id == eid))
        adapters = db.scalars(select(LoraAdapter.model_version_id).where(LoraAdapter.endpoint_id == eid, LoraAdapter.status == "loaded"))
        bad = [m for m in {db.get(models.Model, db.get(models.ModelVersion, v).model_id) for v in [*routed, *adapters]}
               if not licence_status(db, m)["approved"]]
        gw().set_blocked(eid, f"{bad[0].name} has no approved licence" if bad else None)


@router.put("/models/{model_id}/provenance")
def set_provenance(model_id: str, project_id: str, body: ProvenanceIn, user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "create", ["models", *SERVICES])
    model = db.scalar(select(models.Model).where(models.Model.id == model_id, models.Model.organisation_id == user.organisation_id,
                                                 models.Model.project_id == project.id))
    if model is None:
        perm.deny("not_found", "Model not found", 404)
    p = record_provenance(db, user, project, model, body)
    db.commit()
    return {**provenance_out(p), **licence_status(db, model)}


# ---- A1.8 serverless ----

@router.get("/serverless/models")
def serverless_models():
    """Public: the serverless models with their published rate limits and per-token prices (placeholders)."""
    return {"items": [serverless_entry(n) for n in published_serverless()]}


class SignupIn(BaseModel):
    accept_terms: bool


@router.post("/serverless/signup", status_code=201)
def serverless_signup(project_id: str, body: SignupIn, user=Depends(current_user), db: Session = Depends(get_db),
                      orch: OrchestrationAdapter = Depends(get_orchestration)):
    """Self-service sign-up: the organisation gets the serverless entitlement and the project gets the service."""
    perm.require_org_admin(user)
    project = perm.get_project(db, user, project_id)
    if not body.accept_terms:
        perm.deny("terms_not_accepted", "Accept the serverless terms to sign up", 422)
    ent = db.scalar(select(models.Entitlement).where(models.Entitlement.organisation_id == user.organisation_id,
                                                     models.Entitlement.service_key == "serverless"))
    if ent is None:
        db.add(models.Entitlement(organisation_id=user.organisation_id, service_key="serverless"))
    elif ent.status != "active":
        ent.status = "active"
    if "serverless" not in perm.project_service_keys(db, project.id):
        db.add(models.ProjectService(project_id=project.id, service_key="serverless"))
    if db.get(ServerlessSignup, project.id) is None:
        db.add(ServerlessSignup(project_id=project.id, organisation_id=project.organisation_id, signed_up_by=user.email))
    db.flush()
    orch.publish_skus(project.rafay_project_id or project.id, sorted(perm.project_service_keys(db, project.id)))
    audit(db, user, "serverless.signup", project.id, {"after": {"serverless": True}})
    db.commit()
    return {"project_id": project.id, "serverless": True, "models": [serverless_entry(n) for n in published_serverless()]}


# ---- A1.14 cache hit rate and A1.5 reconciliation ----

@router.get("/cache-stats")
def cache_stats(project_id: str, start: datetime | None = Query(default=None, alias="from"),
                end: datetime | None = Query(default=None, alias="to"), user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "read", SERVICES)
    s, e = _window(start, end)
    return {"from": s.isoformat(), "to": e.isoformat(), "items": usage.cache_stats(user.organisation_id, project.id, s, e)}


@router.get("/reconciliation")
def reconciliation(project_id: str, start: datetime | None = Query(default=None, alias="from"),
                   end: datetime | None = Query(default=None, alias="to"), user=Depends(current_user), db: Session = Depends(get_db)):
    """Ledger tokens against the endpoints' own counts (A1.5, tests E6 and P10). Run the usage collector first."""
    project, _ = perm.require_any(db, user, project_id, "read", SERVICES)
    s, e = _window(start, end)
    return usage.reconcile(db, user.organisation_id, {project.id}, s, e)


@internal.get("/reconciliation")
def operator_reconciliation(organisation_id: str, start: datetime | None = Query(default=None, alias="from"),
                            end: datetime | None = Query(default=None, alias="to"), db: Session = Depends(get_db)):
    projects = set(db.scalars(select(models.Project.id).where(models.Project.organisation_id == organisation_id)))
    s, e = _window(start, end)
    return usage.reconcile(db, organisation_id, projects, s, e)


@internal.put("/pools/{pool}")
def set_pool(pool: str, tokens_per_minute: int = Query(ge=0)):
    """Operator: resize a capacity pool (`shared:<model>`, `endpoint:<id>`), e.g. to drain it or for an overload test."""
    gw().set_pool_capacity(pool, tokens_per_minute)
    return {"pool": pool, "tokens_per_minute": tokens_per_minute}


# ---- A1.18 reserved throughput ----

class ReservationIn(BaseModel):
    model: str
    tokens_per_minute: int = Field(ge=1000, le=10_000_000, multiple_of=1000)


def reservation_out(r: Reservation) -> dict:
    return {"id": r.id, "model": r.model, "tokens_per_minute": r.tokens_per_minute, "status": r.status,
            "sku": f"reserved.{r.model}.throughput", "created_at": _iso(r.created_at), "created_by": r.created_by,
            "cancelled_at": _iso(r.cancelled_at)}


def _reservation(db, user, project, reservation_id) -> Reservation:
    r = db.scalar(select(Reservation).where(Reservation.id == reservation_id, Reservation.organisation_id == user.organisation_id,
                                            Reservation.project_id == project.id))
    if r is None:
        perm.deny("not_found", "Reservation not found", 404)
    return r


@router.get("/reservations")
def list_reservations(project_id: str, limit: int = Query(default=50, ge=1, le=MAX_LIMIT), cursor: str | None = None,
                      user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "read", SERVICES)
    q = select(Reservation).where(Reservation.organisation_id == user.organisation_id, Reservation.project_id == project.id)
    return page(db, q.order_by(Reservation.created_at.desc(), Reservation.id), limit, cursor, reservation_out)


@router.post("/reservations", status_code=201)
def create_reservation(project_id: str, body: ReservationIn, user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "create", SERVICES)
    g = gw()
    if body.model not in g.serverless_models:
        perm.deny("model_not_found", f"{body.model} is not offered for reserved throughput", 404)
    room = int(SERVERLESS[body.model]["pool_tpm"] * RESERVABLE_SHARE) - g.reserved_tpm(body.model)
    if body.tokens_per_minute > room:
        perm.deny("insufficient_capacity", f"Only {max(room, 0)} tokens per minute can still be reserved for {body.model}", 409)
    r = Reservation(organisation_id=project.organisation_id, project_id=project.id, model=body.model,
                    tokens_per_minute=body.tokens_per_minute, created_by=user.email)
    db.add(r)
    db.flush()
    g.set_reservation(r.id, project.organisation_id, project.id, body.model, body.tokens_per_minute)
    audit(db, user, "inference.reservation.create", r.id, {"after": reservation_out(r)})
    db.commit()
    return reservation_out(r)


@router.delete("/reservations/{reservation_id}")
def cancel_reservation(reservation_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "create", SERVICES)
    r = _reservation(db, user, project, reservation_id)
    if r.status == "active":
        gw().cancel_reservation(r.id)
        r.status, r.cancelled_at = "cancelled", datetime.now(timezone.utc)
        audit(db, user, "inference.reservation.cancel", r.id, {"before": "active", "after": "cancelled"})
        db.commit()
    return reservation_out(r)


# ---- A1.19 model routing ----

class RuleIn(BaseModel):
    task: str | None = Field(default=None, max_length=60)
    max_price_per_mtok: float | None = Field(default=None, ge=0)   # compared with the target's output price
    targets: list[str] = Field(min_length=1, max_length=10)


class RouteIn(BaseModel):
    model_config = {"extra": "forbid"}
    rules: list[RuleIn] = Field(default=[], max_length=50)
    default: list[str] = Field(default=[], max_length=10)


def route_out(r: RoutingRule) -> dict:
    return {"id": r.id, "name": r.name, "model": f"route/{r.name}", "rules": r.rules, "default": r.default,
            "revision": r.revision, "updated_by": r.updated_by, "updated_at": _iso(r.updated_at)}


@router.get("/routes")
def list_routes(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "read", SERVICES)
    rows = db.scalars(select(RoutingRule).where(RoutingRule.organisation_id == user.organisation_id,
                                                RoutingRule.project_id == project.id).order_by(RoutingRule.name))
    return {"items": [route_out(r) for r in rows]}


@router.put("/routes/{name}")
def set_route(name: str, project_id: str, body: RouteIn, user=Depends(current_user), db: Session = Depends(get_db)):
    """Creates or replaces the rules behind `route/<name>`. Clients keep sending the same model name."""
    project, _ = perm.require_any(db, user, project_id, "create", SERVICES)
    if not (2 <= len(name) <= 40) or not name.replace("-", "").isalnum() or name != name.lower():
        perm.deny("invalid_request", "Route names are 2-40 lower-case letters, digits and hyphens", 422)
    if not body.rules and not body.default:
        perm.deny("invalid_request", "Give at least one rule or a default chain", 422)
    r = db.scalar(select(RoutingRule).where(RoutingRule.organisation_id == user.organisation_id,
                                            RoutingRule.project_id == project.id, RoutingRule.name == name))
    before = route_out(r) if r else None
    if r is None:
        r = RoutingRule(organisation_id=project.organisation_id, project_id=project.id, name=name, rules=[], default=[],
                        revision=0, updated_by=user.email)
        db.add(r)
    r.rules, r.default = [x.model_dump() for x in body.rules], list(body.default)
    r.revision += 1
    r.updated_by, r.updated_at = user.email, datetime.now(timezone.utc)
    db.flush()
    gw().set_route(project.id, name, {"rules": r.rules, "default": r.default})
    audit(db, user, "inference.route.set", r.id, {"before": before, "after": route_out(r)})
    db.commit()
    return route_out(r)


@router.delete("/routes/{name}", status_code=204)
def delete_route(name: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "create", SERVICES)
    r = db.scalar(select(RoutingRule).where(RoutingRule.organisation_id == user.organisation_id,
                                            RoutingRule.project_id == project.id, RoutingRule.name == name))
    if r is None:
        perm.deny("not_found", "Route not found", 404)
    gw().set_route(project.id, name, None)
    audit(db, user, "inference.route.delete", r.id, {"before": route_out(r)})
    db.delete(r)
    db.commit()


# ---- A1.21 LoRA adapters on a shared base deployment ----

class AdapterIn(BaseModel):
    endpoint_id: str
    model_version_id: str
    name: str = Field(min_length=2, max_length=40, pattern="^[a-z0-9][a-z0-9-]*$")


def adapter_out(db: Session, a: LoraAdapter) -> dict:
    v = db.get(models.ModelVersion, a.model_version_id)
    return {"id": a.id, "endpoint_id": a.endpoint_id, "model_version_id": a.model_version_id, "version": v.version if v else None,
            "name": a.name, "model": a.model_name, "status": a.status, "created_at": _iso(a.created_at), "created_by": a.created_by}


@router.get("/adapters")
def list_adapters(project_id: str, endpoint_id: str | None = None, user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "read", SERVICES)
    q = select(LoraAdapter).where(LoraAdapter.organisation_id == user.organisation_id, LoraAdapter.project_id == project.id,
                                  LoraAdapter.status == "loaded")
    if endpoint_id:
        q = q.where(LoraAdapter.endpoint_id == endpoint_id)
    return {"items": [adapter_out(db, a) for a in db.scalars(q.order_by(LoraAdapter.name))]}


@router.post("/adapters", status_code=201)
def load_adapter(project_id: str, body: AdapterIn, user=Depends(current_user), db: Session = Depends(get_db),
                 serving: ServingAdapter = Depends(get_serving)):
    project, endpoint = load_endpoint(db, user, project_id, body.endpoint_id, "create")
    version = reg.get_version(db, project, body.model_version_id)
    if version is None:
        perm.deny("not_found", "Model version not found", 404)
    if version.kind != "lora":
        perm.deny("not_an_adapter", "Only LoRA versions can be loaded as adapters", 422)
    routes = lifecycle.routes_of(db, endpoint)
    if not routes:
        perm.deny("not_deployed", "Deploy the base model to this endpoint first", 409)
    base = db.get(models.Model, db.get(models.ModelVersion, routes[0].model_version_id).model_id)
    model = db.get(models.Model, version.model_id)
    if not model.base_model or model.base_model != base.base_model:
        perm.deny("base_model_mismatch", f"The adapter is for {model.base_model}; the endpoint serves {base.base_model}", 409)
    try:
        check_deployable(db, model)
        auto = lifecycle._check_deployable(db, version, lifecycle.settings_for(db, project))   # same stage rule as deploy
    except lifecycle.LifecycleError as e:
        perm.deny(e.code, e.message, e.status)
    taken = db.scalar(select(LoraAdapter.id).where(LoraAdapter.endpoint_id == endpoint.id, LoraAdapter.name == body.name,
                                                   LoraAdapter.status == "loaded"))
    if taken:
        perm.deny("already_exists", "An adapter with this name is loaded on the endpoint", 409)
    a = LoraAdapter(organisation_id=project.organisation_id, project_id=project.id, endpoint_id=endpoint.id,
                    model_version_id=version.id, name=body.name, model_name=f"{endpoint.model_name}:{body.name}",
                    created_by=user.email)
    db.add(a)
    db.flush()
    try:
        serving.load_adapter(endpoint.external_id, body.name, version.artifact_uri)
    except LoraLimitError as e:
        perm.deny("max_loras_reached", str(e), 409)
    gw().publish_adapter(a.model_name, a.id, endpoint.id, project.organisation_id, project.id)
    if auto:
        audit(db, user, "model_version.stage", version.id, {"before": "candidate", "after": "approved",
                                                            "reason": "require_eval_gate is off"})
    audit(db, user, "inference.adapter.load", a.id, {"after": adapter_out(db, a)})
    db.commit()
    return adapter_out(db, a)


@router.delete("/adapters/{adapter_id}", status_code=204)
def unload_adapter(adapter_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
                   serving: ServingAdapter = Depends(get_serving)):
    project, _ = perm.require_any(db, user, project_id, "read", SERVICES)
    a = db.scalar(select(LoraAdapter).where(LoraAdapter.id == adapter_id, LoraAdapter.organisation_id == user.organisation_id,
                                            LoraAdapter.project_id == project.id, LoraAdapter.status == "loaded"))
    if a is None:
        perm.deny("not_found", "Adapter not found", 404)
    _, endpoint = load_endpoint(db, user, project_id, a.endpoint_id, "create")
    gw().unpublish_adapter(a.model_name)
    serving.unload_adapter(endpoint.external_id, a.name)
    a.status = "unloaded"
    audit(db, user, "inference.adapter.unload", a.id, {"before": "loaded", "after": "unloaded"})
    db.commit()


# ---- A1.22 onboarding pipeline ----

class OnboardingIn(BaseModel):
    model_config = {"extra": "forbid"}
    model_version_id: str
    endpoint_id: str
    quantisation: str = Field(default="fp8", pattern="^(none|fp8|int8|int4)$")
    gpu_type: str = Field(default="H200", pattern="^(H200|H100|B200)$")
    quality_tolerance: float = Field(default=0.01, ge=0, le=0.5)
    canary_percent: int = Field(default=10, ge=1, le=50)
    min_tokens_per_second: float | None = Field(default=None, ge=0)
    licence: ProvenanceIn | None = None          # the intake record; written before the licence gate runs


def run_out(r: OnboardingRun) -> dict:
    return {"id": r.id, "model_version_id": r.model_version_id, "endpoint_id": r.endpoint_id, "quantisation": r.quantisation,
            "quality_tolerance": r.quality_tolerance, "canary_percent": r.canary_percent, "status": r.status,
            "candidate_version_id": r.candidate_version_id, "steps": r.steps, "created_by": r.created_by,
            "created_at": _iso(r.created_at), "finished_at": _iso(r.finished_at)}


@router.post("/onboarding", status_code=201)
def start_onboarding(project_id: str, body: OnboardingIn, user=Depends(current_user), db: Session = Depends(get_db),
                     serving: ServingAdapter = Depends(get_serving)):
    project, endpoint = load_endpoint(db, user, project_id, body.endpoint_id, "create")
    version = reg.get_version(db, project, body.model_version_id)
    if version is None or version.organisation_id != user.organisation_id:
        perm.deny("not_found", "Model version not found in this project", 404)
    model = db.get(models.Model, version.model_id)
    if body.licence is not None:
        record_provenance(db, user, project, model, body.licence)
    run = OnboardingRun(organisation_id=project.organisation_id, project_id=project.id, model_version_id=version.id,
                        endpoint_id=endpoint.id, quantisation=body.quantisation, quality_tolerance=body.quality_tolerance,
                        canary_percent=body.canary_percent, created_by=user.email, steps=[])
    db.add(run)
    db.flush()
    pipeline.run(db, gw(), serving, project, user.email, version, endpoint, body.quantisation, body.gpu_type,
                 body.quality_tolerance, body.canary_percent, body.min_tokens_per_second, run)
    audit(db, user, "inference.onboarding.run", run.id, {"status": run.status,
                                                         "steps": [(s["step"], s["status"]) for s in run.steps]})
    db.commit()
    return run_out(run)


@router.get("/onboarding")
def list_onboarding(project_id: str, limit: int = Query(default=50, ge=1, le=MAX_LIMIT), cursor: str | None = None,
                    user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "read", SERVICES)
    q = select(OnboardingRun).where(OnboardingRun.organisation_id == user.organisation_id, OnboardingRun.project_id == project.id)
    return page(db, q.order_by(OnboardingRun.created_at.desc(), OnboardingRun.id), limit, cursor, run_out)


@router.get("/onboarding/{run_id}")
def get_onboarding(run_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "read", SERVICES)
    r = db.scalar(select(OnboardingRun).where(OnboardingRun.id == run_id, OnboardingRun.organisation_id == user.organisation_id,
                                              OnboardingRun.project_id == project.id))
    if r is None:
        perm.deny("not_found", "Onboarding run not found", 404)
    return run_out(r)
