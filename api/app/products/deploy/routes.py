"""Routes for the deployment tiers and the NVIDIA NIM catalogue. Every query filters by the caller's organisation."""
import re
import time
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ... import models, permissions as perm
from ...adapters.gateway import get_gateway
from ...adapters.serving import get_serving
from ...adapters.telemetry import ITL_METRIC, SPEC_METRICS, get_telemetry
from ...auth import current_user
from ...db import get_db
from ...routers.common import audit
from ...services import lifecycle, registry as reg
from . import manifests, planner
from .nim_catalogue import LLM_TASKS, TASKS, get_nim_catalogue
from .tables import Deployment

catalogue_router = APIRouter(prefix="/v1/inference", tags=["deployments"])
router = APIRouter(prefix="/v1/deployments", tags=["deployments"])
SERVICES = ["inference", "serverless"]


# ---- NVIDIA NIM catalogue ----

@catalogue_router.get("/nim-catalogue")
def nim_catalogue(task: str | None = None, q: str | None = Query(default=None, max_length=80), user=Depends(current_user)):
    """Public catalogue facts only; nothing about the caller's organisation."""
    items = get_nim_catalogue().items()
    if task:
        items = [i for i in items if i["task"] == task]
    if q:
        words = q.lower().split()
        items = [i for i in items if all(w in f"{i['id']} {i['description']} {i['task']}".lower() for w in words)]
    counts = {t: 0 for t in TASKS}
    for i in get_nim_catalogue().items():
        counts[i["task"]] += 1
    return {"items": items, "tasks": [{"key": t, "count": counts[t]} for t in TASKS]}


# ---- sources ----

class SourceIn(BaseModel):
    kind: str = Field(pattern="^(nim|model_version|hf)$")
    id: str = Field(min_length=1, max_length=200)


class LoadIn(BaseModel):
    requests_per_minute: int = Field(default=60, ge=1, le=1_000_000)
    prompt_tokens: int = Field(default=500, ge=1, le=1_000_000)
    output_tokens: int = Field(default=200, ge=1, le=100_000)


class SpeculativeIn(BaseModel):
    """Speculative decoding on a dedicated vLLM deployment (chart engine.speculative, vLLM --speculative-config)."""
    model_config = {"extra": "forbid"}
    method: str = Field(pattern="^(ngram|eagle3|mtp)$")
    num_speculative_tokens: int = Field(default=3, ge=1, le=8)
    # eagle3: the draft head (a Hugging Face id or a model-store URI); mtp: an optional separate MTP checkpoint.
    draft_model: str | None = Field(default=None, min_length=3, max_length=300, pattern=r"^[A-Za-z0-9][\w./:-]*$")


class EngineSettingsIn(BaseModel):
    """vLLM engine settings for a dedicated or shared deployment (the optimiser's recommended flags), rendered through
    the chart (engine.maxNumSeqs, maxNumBatchedTokens, kvCacheDtype, maxModelLen). Lower bounds and choices are the
    pinned vLLM v0.35.0's (optimiser facts vllm.json); upper bounds are platform limits."""
    model_config = {"extra": "forbid"}
    max_num_seqs: int | None = Field(default=None, ge=1, le=4096)
    # Below 10^6: Helm prints larger numbers in exponent form (1e+06), which vLLM would not parse.
    max_num_batched_tokens: int | None = Field(default=None, ge=1, le=524_288)
    kv_cache_dtype: str | None = Field(default=None, max_length=32)
    max_model_len: int | None = Field(default=None, ge=1, le=524_288)
    # --scheduling-policy (vllm/config/scheduler.py:20): priority lets the gateway's per-request priority order the queue.
    scheduling_policy: str | None = Field(default=None, pattern="^(fcfs|priority)$")

    @field_validator("kv_cache_dtype")
    @classmethod
    def _kv_choice(cls, v):
        from ..optimiser import facts
        if v is not None and v not in facts.engine_arg("vllm", "kv_cache_dtype")["choices"]:
            raise ValueError("kv_cache_dtype must be one of vLLM v0.35.0's --kv-cache-dtype choices")
        return v


class PlanIn(BaseModel):
    project_id: str | None = None
    source: SourceIn
    tier: str = Field(pattern="^(serverless|dedicated|shared|bare_metal)$")
    load: LoadIn = LoadIn()
    gpu_type: str | None = Field(default=None, pattern="^(H100|H200|B200)$")
    precision: str | None = Field(default=None, pattern="^(bf16|fp8|nvfp4|mxfp4)$")
    speculative: SpeculativeIn | None = None
    engine_settings: EngineSettingsIn | None = None


class CreateIn(PlanIn):
    name: str = Field(min_length=2, max_length=40, pattern="^[a-z0-9][a-z0-9-]*$")


def _params_from(text: str, default: float = 8.0) -> float:
    m = re.search(r"(\d+(?:\.\d+)?)\s*[bB]\b", text.replace("-", " ").replace("_", " "))
    return float(m.group(1)) if m else default


def _catalogue_version(db: Session, name: str) -> models.ModelVersion | None:
    """The approved registry version of a platform catalogue model with this name, if there is one."""
    return db.scalar(select(models.ModelVersion).join(models.Model, models.Model.id == models.ModelVersion.model_id)
                     .where(models.Model.source == "catalogue", models.Model.name == name, models.Model.organisation_id.is_(None))
                     .order_by(models.ModelVersion.version.desc()))


def resolve_source(db: Session, project: models.Project, s: SourceIn) -> tuple[dict, models.ModelVersion | None]:
    from ..inference.catalogue import SERVERLESS
    if s.kind == "nim":
        item = get_nim_catalogue().get(s.id)
        if item is None:
            perm.deny("not_found", "NIM not found in the catalogue", 404)
        version = _catalogue_version(db, item["name"])
        return ({"kind": "nim", "id": item["id"], "name": item["name"], "task": item["task"], "image": item["image"],
                 "params_b": item["params_b"], "active_params_b": item["active_params_b"], "engine": "nim",
                 "native_precision": item["native_precision"],
                 "serverless_name": item["name"] if item["name"] in SERVERLESS else None, "tiers": item["tiers"]}, version)
    if s.kind == "model_version":
        version = reg.get_version(db, project, s.id)
        if version is None:
            perm.deny("not_found", "Model version not found", 404)
        model = db.get(models.Model, version.model_id)
        params = _params_from(f"{model.base_model or ''} {model.name}")
        serverless = model.name if model.source == "catalogue" and model.name in SERVERLESS else None
        return ({"kind": "model_version", "id": version.id, "name": f"{model.name}-v{version.version}", "task": "chat",
                 "model_ref": version.artifact_uri, "params_b": params, "active_params_b": None, "engine": "vllm",
                 "lora": version.kind == "lora", "base_model": model.base_model, "serverless_name": serverless,
                 "tiers": planner.tiers_for(serverless or "", "chat")}, version)
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", s.id):
        perm.deny("invalid_request", "A Hugging Face source is <organisation>/<repository>", 422)
    # An open model from the library (the catalogue's licence-checked models) already has an approved version in the
    # model registry: the deployment serves that version, so nothing has to be registered first.
    library = library_name(s.id)
    version = _catalogue_version(db, library) if library else None
    return ({"kind": "hf", "id": s.id, "name": s.id.split("/")[1].lower(), "task": "chat", "model_ref": s.id,
             "params_b": _params_from(s.id), "active_params_b": None, "engine": "vllm", "serverless_name": None,
             "tiers": ["dedicated", "shared", "bare_metal"], "library_model": library,
             "model_version_id": version.id if version else None}, version)


def library_name(repo: str) -> str | None:
    """The library (catalogue) model whose Hugging Face repository this is, if any."""
    from ..inference.catalogue import CATALOGUE_PROVENANCE
    return next((n for n, p in CATALOGUE_PROVENANCE.items() if p["source_repo"].lower() == repo.lower()), None)


def _namespace(db: Session, project: models.Project) -> str:
    ns = db.scalar(select(models.ProjectCluster.namespace).where(models.ProjectCluster.project_id == project.id))
    return ns or manifests._slug(project.name)


def _cluster_name(db: Session, project: models.Project) -> str | None:
    """The Argo CD destination: the cluster the project's namespace is on (registered in Argo CD by its name)."""
    return db.scalar(select(models.Cluster.name).join(models.ProjectCluster, models.ProjectCluster.cluster_id == models.Cluster.id)
                     .where(models.ProjectCluster.project_id == project.id, models.Cluster.organisation_id == project.organisation_id))


def _render(db: Session, project: models.Project, tier: str, name: str, source: dict, plan: dict) -> tuple[list[dict], dict | None]:
    """The manifests and, for vLLM dedicated and shared deployments, the chart-based serving definition."""
    kw = {"tier": tier, "name": name, "namespace": _namespace(db, project), "source": source, "plan": plan,
          "tenant": project.organisation_id, "cluster": _cluster_name(db, project)}
    s = manifests.serving(**kw)
    summary = None if s is None else {k: v for k, v in s.items() if k not in ("application", "objects")}
    return manifests.render(**kw), summary


def _project_gpu(db: Session, project: models.Project) -> str | None:
    return db.scalar(select(models.Cluster.gpu_type).join(models.ProjectCluster, models.ProjectCluster.cluster_id == models.Cluster.id)
                     .where(models.ProjectCluster.project_id == project.id, models.Cluster.organisation_id == project.organisation_id,
                            models.Cluster.status == "ready"))


def _plan(db: Session, project: models.Project, body: PlanIn, name: str) -> tuple[dict, dict, models.ModelVersion | None]:
    source, version = resolve_source(db, project, body.source)
    if body.tier not in source["tiers"]:
        why = {"serverless": "is not offered on the serverless pool", "shared": "is not a chat model, so it does not run on an llm-d pool"}
        perm.deny("tier_not_available", f"{source['name']} {why.get(body.tier, 'cannot run on this tier')}", 422)
    gpu = body.gpu_type or _project_gpu(db, project)
    spec = body.speculative.model_dump() if body.speculative else None
    if spec:
        if body.tier != "dedicated" or source["engine"] != "vllm":
            perm.deny("speculative_not_available", "Speculative decoding is offered on the dedicated tier with vLLM only", 422)
        if spec["method"] == "eagle3" and not spec["draft_model"]:
            perm.deny("invalid_request", "EAGLE-3 speculative decoding needs a draft model", 422)
        if spec["method"] == "ngram" and spec["draft_model"]:
            perm.deny("invalid_request", "N-gram speculative decoding uses no draft model", 422)
    eng = body.engine_settings.model_dump(exclude_none=True) if body.engine_settings else None
    if eng:
        if body.tier not in ("dedicated", "shared") or source["engine"] != "vllm":
            perm.deny("engine_settings_not_available", "Engine settings apply to dedicated and shared vLLM deployments only", 422)
        from ..optimiser import facts
        arch = facts.model_arch(source.get("library_model") or source.get("id") or "") or facts.model_arch(
            (source.get("name") or "").rsplit("-v", 1)[0])
        if eng.get("max_model_len") and arch and arch.get("max_context") and eng["max_model_len"] > arch["max_context"]:
            perm.deny("invalid_request", f"max_model_len is above the model's context ({arch['max_context']})", 422)
    try:
        p = planner.plan(source=source, tier=body.tier, load=body.load.model_dump(), org_id=project.organisation_id,
                         gpu_type=gpu, precision=body.precision, speculative=spec, engine_settings=eng)
    except ValueError as e:
        perm.deny("too_large", str(e), 422)
    p["manifests"], p["serving"] = _render(db, project, body.tier, name, source, p)
    return source, p, version


def _project_id(project_id: str | None, body: PlanIn) -> str:
    pid = project_id or body.project_id
    if not pid:
        perm.deny("invalid_request", "project_id is required", 422)
    return pid


@router.post("/plan")
def plan_deployment(body: PlanIn, project_id: str | None = None, user=Depends(current_user), db: Session = Depends(get_db)):
    """Sizing, price and manifests for a deployment. Creates nothing."""
    project, _ = perm.require_any(db, user, _project_id(project_id, body), "read", SERVICES)
    source, p, _ = _plan(db, project, body, getattr(body, "name", None) or body.source.id.split("/")[-1])
    return {**p, "source": {k: source[k] for k in ("kind", "id", "name", "task", "engine")}}


def deployment_out(db: Session, d: Deployment) -> dict:
    endpoint = db.get(models.Endpoint, d.endpoint_id) if d.endpoint_id else None
    project = db.get(models.Project, d.project_id)
    out = {"id": d.id, "name": d.name, "tier": d.tier, "status": d.status, "source": d.source, "plan": d.plan,
           "endpoint_id": d.endpoint_id, "allocation_id": d.allocation_id, "created_by": d.created_by,
           "created_at": d.created_at.isoformat() if d.created_at else None}
    if endpoint is not None:
        out["status"] = "deleted" if endpoint.status == "deleted" else endpoint.status
        out["model"] = endpoint.model_name
    elif d.tier == "serverless":
        out["model"] = d.source.get("serverless_name")
    out["manifests"], out["serving"] = _render(db, project, d.tier, d.name, d.source, d.plan)
    return out


def _load(db: Session, user, project: models.Project, deployment_id: str) -> Deployment:
    d = db.scalar(select(Deployment).where(Deployment.id == deployment_id, Deployment.organisation_id == user.organisation_id,
                                           Deployment.project_id == project.id, Deployment.status != "deleted"))
    if d is None:
        perm.deny("not_found", "Deployment not found", 404)
    return d


@router.post("", status_code=201)
def create_deployment(body: CreateIn, project_id: str | None = None, user=Depends(current_user), db: Session = Depends(get_db)):
    pid = _project_id(project_id, body)
    service = "serverless" if body.tier == "serverless" else "inference"
    project = perm.require(db, user, pid, "create", service)
    if db.scalar(select(func.count()).select_from(Deployment).where(
            Deployment.organisation_id == project.organisation_id, Deployment.project_id == project.id,
            Deployment.name == body.name, Deployment.status != "deleted")):
        perm.deny("already_exists", "A deployment with this name exists in the project", 409)
    source, p, version = _plan(db, project, body, body.name)
    if source["kind"] == "hf" and body.tier != "bare_metal" and version is None:
        perm.deny("register_first", f"{source['id']} is not in the model library. Register it in the model registry first "
                  "(Model registry, Onboarding); then deploy the registered version", 422)
    plan = {k: v for k, v in p.items() if k not in ("manifests", "serving")}
    d = Deployment(organisation_id=project.organisation_id, project_id=project.id, name=body.name, tier=body.tier,
                   source=source, plan=plan, created_by=user.email)
    if body.tier == "serverless":
        d.status = "ready"
    elif body.tier == "bare_metal":
        alloc = db.scalar(select(models.BareMetalAllocation).where(
            models.BareMetalAllocation.organisation_id == project.organisation_id, models.BareMetalAllocation.project_id == project.id,
            models.BareMetalAllocation.status == "allocated", models.BareMetalAllocation.gpu_type == plan["gpu_type"]))
        if alloc is None:
            perm.deny("no_bare_metal", f"The project has no allocated {plan['gpu_type']} bare-metal servers. Order them under "
                      "Compute, Bare metal, then come back", 409)
        d.allocation_id, d.status = alloc.id, "manifests_ready"
    else:
        serving, gateway = get_serving(), get_gateway()
        spec = SimpleNamespace(name=body.name, type="dedicated", gpu_type=plan["gpu_type"], gpus_per_replica=plan.get("gpus_per_replica") or plan["tensor_parallel"],
                               min_replicas=1 if body.tier == "dedicated" else plan["replicas"], max_replicas=plan["replicas"],
                               engine="nim" if source["engine"] == "nim" else "vllm",
                               routing="llm-d" if body.tier == "shared" else None)
        try:
            endpoint = lifecycle.create_endpoint(db, serving, project, user, spec)
            if version is not None:
                from ...routers.endpoints import licence_gate
                licence_gate(db, version)
                lifecycle.deploy(db, serving, gateway, endpoint, version, db.get(models.Model, version.model_id),
                                 lifecycle.settings_for(db, project), "replace", None, user.email)
        except lifecycle.LifecycleError as e:
            db.rollback()
            perm.deny(e.code, e.message, e.status)
        d.endpoint_id, d.status = endpoint.id, endpoint.status
    db.add(d)
    db.flush()
    audit(db, user, "deployment.create", d.id, {"after": {"name": d.name, "tier": d.tier, "source": source["id"],
                                                          "model_version_id": version.id if version is not None else None,
                                                          "gpu_type": plan["gpu_type"], "gpu_count": plan["gpu_count"]}})
    db.commit()
    return deployment_out(db, d)


@router.get("")
def list_deployments(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "read", SERVICES)
    rows = db.scalars(select(Deployment).where(Deployment.organisation_id == user.organisation_id, Deployment.project_id == project.id,
                                               Deployment.status != "deleted").order_by(Deployment.created_at.desc()))
    return {"items": [deployment_out(db, d) for d in rows]}


@router.get("/{deployment_id}")
def get_deployment(deployment_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "read", SERVICES)
    return deployment_out(db, _load(db, user, project, deployment_id))


@router.delete("/{deployment_id}", status_code=204)
def delete_deployment(deployment_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "create", SERVICES)
    d = _load(db, user, project, deployment_id)
    if d.endpoint_id:
        endpoint = db.get(models.Endpoint, d.endpoint_id)
        if endpoint is not None and endpoint.status != "deleted":
            lifecycle.delete_endpoint(db, get_serving(), get_gateway(), endpoint)
    d.status, d.deleted_at = "deleted", datetime.now(timezone.utc)
    audit(db, user, "deployment.delete", d.id, {"before": {"tier": d.tier}, "after": {"status": "deleted"}})
    db.commit()


# ---- metrics and autoscaling ----

@router.get("/{deployment_id}/metrics")
def deployment_metrics(deployment_id: str, project_id: str, days: int = Query(default=7, ge=1, le=90),
                       user=Depends(current_user), db: Session = Depends(get_db)):
    """Requests, tokens, latency and cache hits for one deployment, from the gateway's per-request counts."""
    from ..gateway.analytics import summarise
    from ..gateway.routes import _key_names, _records
    project, _ = perm.require_any(db, user, project_id, "read", SERVICES)
    d = _load(db, user, project, deployment_id)
    recs, _ = _records(project, days, user.organisation_id)
    if d.endpoint_id:
        recs = [r for r in recs if r.get("resource_id") == d.endpoint_id]
    else:
        recs = [r for r in recs if r.get("model") == (d.source.get("serverless_name") or d.source.get("name"))]
    out = summarise(recs, [], {}, _key_names(db, project))
    endpoint = db.get(models.Endpoint, d.endpoint_id) if d.endpoint_id else None
    hours = days * 24
    tokens = out["totals"]["output_tokens"]
    gpu_hours = (endpoint.max_replicas * endpoint.gpus_per_replica * hours) if endpoint else 0
    out["efficiency"] = {"output_tokens_per_gpu_hour": round(tokens / gpu_hours, 1) if gpu_hours else None,
                         "gpu_hours_in_window": gpu_hours}
    # Time per output token (TPOT / inter-token latency) from the engine's own histogram, read through the telemetry
    # adapter, for vLLM dedicated and shared deployments; the gateway's counts above have no per-token timing.
    _, s = _render(db, project, d.tier, d.name, d.source, d.plan)
    tl = None
    if s is not None:
        end = time.time()
        tl = get_telemetry().token_latency(s["namespace"], s["release"], end - days * 86400, end)
    out["engine_latency"] = None if tl is None else {"metric": ITL_METRIC, **tl}
    # Speculative decoding acceptance (vLLM's spec_decode counters), only for deployments that use it.
    sd = None
    if s is not None and (d.plan or {}).get("speculative"):
        sd = get_telemetry().spec_decode(s["namespace"], s["release"], end - days * 86400, end)
    out["speculative"] = None if sd is None else {"method": d.plan["speculative"].get("method"),
                                                  "metrics": list(SPEC_METRICS.values()), **sd}
    return {"days": days, "deployment_id": d.id, **out}


class ScaleIn(BaseModel):
    model_config = {"extra": "forbid"}
    min_replicas: int = Field(ge=0, le=64)
    max_replicas: int = Field(ge=1, le=64)


@router.patch("/{deployment_id}")
def scale_deployment(deployment_id: str, body: ScaleIn, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """Autoscaling bounds (programme A1.16). min_replicas 0 scales to zero when idle; the quota counts max_replicas."""
    project = perm.require(db, user, project_id, "create", "inference")
    d = _load(db, user, project, deployment_id)
    if not d.endpoint_id:
        perm.deny("not_scalable", "Only dedicated and shared deployments have replicas", 422)
    if body.min_replicas > body.max_replicas:
        perm.deny("invalid_request", "min_replicas is more than max_replicas", 422)
    e = db.get(models.Endpoint, d.endpoint_id)
    extra = (body.max_replicas - e.max_replicas) * e.gpus_per_replica
    if extra > 0 and lifecycle.gpus_in_use(db, project) + extra > project.gpu_quota:
        perm.deny("quota_exceeded", "The new maximum needs more GPUs than the project has left", 403)
    before = {"min_replicas": e.min_replicas, "max_replicas": e.max_replicas}
    e.min_replicas, e.max_replicas = body.min_replicas, body.max_replicas
    serving = get_serving()
    if hasattr(serving, "scale"):
        serving.scale(e.external_id, body.min_replicas, body.max_replicas)
    d.plan = {**d.plan, "replicas": body.max_replicas, "min_replicas": body.min_replicas,
              "gpu_count": body.max_replicas * e.gpus_per_replica}
    audit(db, user, "deployment.scale", d.id, {"before": before, "after": body.model_dump()})
    db.commit()
    return deployment_out(db, d)
