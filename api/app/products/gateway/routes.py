"""`/v1/gateway`: guardrail switches per project, a test that runs them over a sample text without storing it, and the
NeMo Guardrails configuration a real gateway would load."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ... import permissions as perm
from ...adapters.gateway import get_gateway
from ...adapters.guardrails import (  # noqa: F401
    SAFETY_MODELS,
    config_id,
    get_rails,
    merged,
    render_config,
)
from ...auth import current_user
from ...db import get_db
from ...routers.common import audit
from .tables import GatewaySlo, GuardrailConfig

router = APIRouter(prefix="/v1/gateway", tags=["ai gateway"])
SERVICES = ["inference", "serverless"]



class TopicIn(BaseModel):
    enabled: bool = False
    allowed_topics: list[str] = Field(default=[], max_length=20)


class InputRails(BaseModel):
    model_config = {"extra": "forbid"}
    jailbreak: bool = False
    content_safety: bool = False
    topic_control: TopicIn = TopicIn()
    pii_masking: bool = False


class OutputRails(BaseModel):
    model_config = {"extra": "forbid"}
    content_safety: bool = False
    pii_masking: bool = False


class GuardrailsIn(BaseModel):
    model_config = {"extra": "forbid"}
    input: InputRails = InputRails()
    output: OutputRails = OutputRails()


class TestIn(BaseModel):
    project_id: str
    text: str = Field(min_length=1, max_length=4000)


def _row(db: Session, user, project) -> GuardrailConfig | None:
    return db.scalar(select(GuardrailConfig).where(GuardrailConfig.organisation_id == user.organisation_id,
                                                   GuardrailConfig.project_id == project.id))


def _out(cfg: dict, row: GuardrailConfig | None) -> dict:
    return {**merged(cfg), "revision": row.revision if row else 0, "updated_by": row.updated_by if row else None,
            "updated_at": row.updated_at.isoformat() if row and row.updated_at else None}


@router.get("/guardrails")
def get_guardrails(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "read", SERVICES)
    row = _row(db, user, project)
    return _out(row.config if row else {}, row)


@router.put("/guardrails")
def set_guardrails(project_id: str, body: GuardrailsIn, user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "create", SERVICES)
    row = _row(db, user, project)
    before = merged(row.config) if row else None
    cfg = merged(body.model_dump())
    if row is None:
        row = GuardrailConfig(organisation_id=project.organisation_id, project_id=project.id, config=cfg, revision=1,
                              updated_by=user.email)
        db.add(row)
    else:
        row.config, row.revision = cfg, row.revision + 1
        row.updated_by, row.updated_at = user.email, datetime.now(timezone.utc)
    db.flush()
    get_gateway().set_guardrails(project.id, cfg)
    audit(db, user, "gateway.guardrails.set", row.id, {"before": before, "after": cfg})
    db.commit()
    return _out(cfg, row)


@router.post("/guardrails/test")
def test_guardrails(body: TestIn, user=Depends(current_user), db: Session = Depends(get_db)):
    """Runs the project's input rails, then its output rails, over the text. The text is neither stored nor logged."""
    project, _ = perm.require_any(db, user, body.project_id, "read", SERVICES)
    row = _row(db, user, project)
    cfg = merged(row.config if row else {})
    rails = get_rails()
    first = rails.check_input(cfg, body.text)
    second = rails.check_output(cfg, first.text) if first.allowed else None
    fired = first.fired + (second.fired if second else [])
    allowed = first.allowed and (second.allowed if second else True)
    return {"allowed": allowed, "fired": fired, "masked_text": (second.text if second else first.text)}




@router.get("/config")
def gateway_config(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "read", SERVICES)
    row = _row(db, user, project)
    cfg = merged(row.config if row else {})
    # config_id: the directory the NeMo Guardrails server loads this config from (deploy/components/nemo-guardrails).
    return {"config_yml": render_config(cfg), "config_id": config_id(cfg)}


# ---- analytics and overview ----

def _window_ts(days: int) -> tuple[float, float]:
    g = get_gateway()
    now = g.clock() if hasattr(g, "clock") else datetime.now(timezone.utc).timestamp()
    return now - days * 86400, now + 1


def _records(project, days: int, organisation_id: str):
    g = get_gateway()
    start, end = _window_ts(days)
    recs = [r for r in getattr(g, "token_records", []) if r["organisation_id"] == organisation_id
            and r["project_id"] == project.id and start <= r["ts"] < end]
    refs = [r for r in getattr(g, "refusals", []) if r["organisation_id"] == organisation_id
            and r["project_id"] == project.id and start <= r["ts"] < end]
    return recs, refs


def _key_names(db: Session, project) -> dict[str, str]:
    from ... import models
    return {k.external_id: k.name for k in db.scalars(select(models.ApiKey).where(
        models.ApiKey.organisation_id == project.organisation_id, models.ApiKey.project_id == project.id))}


# ---- service-level objectives (docs/MEASUREMENTS.md) ----

SLO_TIERS = ("priority", "standard", "background", "batch")


class SloIn(BaseModel):
    model_config = {"extra": "forbid"}
    scope: str = Field(pattern="^(project|tier|key)$")
    ref: str = Field(default="", max_length=64)
    ttft_ms: int = Field(ge=10, le=600_000)
    itl_ms: int = Field(ge=1, le=10_000)


def _slo_rows(db: Session, project) -> list[GatewaySlo]:
    return list(db.scalars(select(GatewaySlo).where(GatewaySlo.organisation_id == project.organisation_id,
                                                    GatewaySlo.project_id == project.id)
                           .order_by(GatewaySlo.scope, GatewaySlo.ref)))


def _keys(db: Session, project) -> dict:
    from ... import models
    return {k.id: k for k in db.scalars(select(models.ApiKey).where(
        models.ApiKey.organisation_id == project.organisation_id, models.ApiKey.project_id == project.id))}


def slo_out(db: Session, project) -> dict:
    from .analytics import DEFAULT_SLO
    rows, keys = _slo_rows(db, project), _keys(db, project)
    one = lambda r: {"ttft_ms": r.ttft_ms, "itl_ms": r.itl_ms, "updated_by": r.updated_by,
                     "updated_at": r.updated_at.isoformat() if r.updated_at else None}
    project_row = next((r for r in rows if r.scope == "project"), None)
    return {"default": {**DEFAULT_SLO, "source": "perf/guidellm/targets.yaml defaults (placeholder until the first P1 run)"},
            "project": one(project_row) if project_row else None,
            "tiers": [{"tier": r.ref, **one(r)} for r in rows if r.scope == "tier"],
            "keys": [{"key_id": r.ref, "key": keys[r.ref].name if r.ref in keys else "deleted key", **one(r)}
                     for r in rows if r.scope == "key"],
            "precedence": ["key", "tier", "project", "default"]}


def slo_resolver(db: Session, project):
    """record -> the objective in force for it: the key's, else the tier's, else the project's, else the default."""
    from .analytics import DEFAULT_SLO
    rows, keys = _slo_rows(db, project), _keys(db, project)
    pick = lambda r: {"ttft_ms": r.ttft_ms, "itl_ms": r.itl_ms}
    by_key = {keys[r.ref].external_id: pick(r) for r in rows if r.scope == "key" and r.ref in keys}
    by_tier = {r.ref: pick(r) for r in rows if r.scope == "tier"}
    base = next((pick(r) for r in rows if r.scope == "project"), DEFAULT_SLO)
    return lambda rec: by_key.get(rec.get("key_id")) or by_tier.get(rec.get("service_tier", "standard")) or base


@router.get("/slo")
def get_slo(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """The service-level objectives goodput is measured against: the default, the project's, per tier and per key."""
    project, _ = perm.require_any(db, user, project_id, "read", SERVICES)
    return slo_out(db, project)


@router.put("/slo")
def set_slo(project_id: str, body: SloIn, user=Depends(current_user), db: Session = Depends(get_db)):
    """Sets the TTFT and ITL targets for the project, a service tier (`ref` the tier) or an API key (`ref` its id)."""
    project, _ = perm.require_any(db, user, project_id, "create", SERVICES)
    ref = "" if body.scope == "project" else body.ref
    if body.scope == "tier" and ref not in SLO_TIERS:
        perm.deny("invalid_request", f"ref must be one of {', '.join(SLO_TIERS)}", 422)
    if body.scope == "key" and ref not in _keys(db, project):
        perm.deny("not_found", "API key not found", 404)
    row = db.scalar(select(GatewaySlo).where(GatewaySlo.organisation_id == user.organisation_id, GatewaySlo.project_id == project.id,
                                             GatewaySlo.scope == body.scope, GatewaySlo.ref == ref))
    before = None if row is None else {"ttft_ms": row.ttft_ms, "itl_ms": row.itl_ms}
    if row is None:
        row = GatewaySlo(organisation_id=user.organisation_id, project_id=project.id, scope=body.scope, ref=ref,
                         ttft_ms=body.ttft_ms, itl_ms=body.itl_ms, updated_by=user.email)
        db.add(row)
    else:
        row.ttft_ms, row.itl_ms, row.updated_by = body.ttft_ms, body.itl_ms, user.email
        row.updated_at = datetime.now(timezone.utc)
    audit(db, user, "gateway.slo.set", project.id, {"scope": body.scope, "ref": ref, "before": before,
                                                    "after": {"ttft_ms": body.ttft_ms, "itl_ms": body.itl_ms}})
    db.commit()
    return slo_out(db, project)


@router.delete("/slo")
def delete_slo(project_id: str, scope: str = Query(pattern="^(project|tier|key)$"), ref: str = "", user=Depends(current_user),
               db: Session = Depends(get_db)):
    """Removes an objective; the next one in precedence (key, tier, project, default) applies again."""
    project, _ = perm.require_any(db, user, project_id, "create", SERVICES)
    ref = "" if scope == "project" else ref
    row = db.scalar(select(GatewaySlo).where(GatewaySlo.organisation_id == user.organisation_id, GatewaySlo.project_id == project.id,
                                             GatewaySlo.scope == scope, GatewaySlo.ref == ref))
    if row is None:
        perm.deny("not_found", "No objective set for that scope", 404)
    db.delete(row)
    audit(db, user, "gateway.slo.delete", project.id, {"scope": scope, "ref": ref})
    db.commit()
    return slo_out(db, project)


def cost_by_model(org_id: str, recs: list[dict]) -> dict[str, dict]:
    """Cost of each model's tokens at the organisation's per-token prices (BillingAdapter), and per million tokens.
    Dedicated deployments are billed on GPU time, not per token: their models report `gpu_time` and no amount here
    (Utilisation shows their cost per million tokens from GPU-hours)."""
    from decimal import Decimal
    from ...adapters.billing import get_billing
    b = get_billing()
    acc: dict[str, list] = {}
    for r in recs:
        a = acc.setdefault(r.get("model", ""), [Decimal(0), 0, 0, None])     # cost, priced tokens, unpriced tokens, currency
        tokens = r.get("input_tokens", 0) + r.get("cache_read_input_tokens", 0) + r.get("output_tokens", 0)
        if not r.get("sku_prefix"):
            a[2] += tokens
            continue
        for meter in ("input_tokens", "cache_read_input_tokens", "output_tokens"):
            if r.get(meter):
                p = b.price_for(org_id, f"{r['sku_prefix']}.{meter}")
                a[0] += Decimal(r[meter]) / p.units_per_pricing_unit * p.unit_price
                a[3] = p.currency
        a[1] += tokens
    out = {}
    for m, (cost, priced, unpriced, cur) in acc.items():
        basis = "gpu_time" if not priced else "token_prices" if not unpriced else "mixed"
        out[m] = {"cost": str(cost.quantize(Decimal("0.000001"))) if priced else None, "currency": cur,
                  "cost_per_million_tokens": str((cost / (Decimal(priced) / 1_000_000)).quantize(Decimal("0.0001"))) if priced else None,
                  "cost_basis": basis}
    return out


@router.get("/analytics")
def gateway_analytics(project_id: str, days: int = Query(default=7, ge=1, le=90), user=Depends(current_user),
                      db: Session = Depends(get_db)):
    """Traffic through the gateway for the project: counts and timings only. Latency in TTFT, ITL, TPOT and
    end-to-end percentiles, output tokens per second per request, goodput under the objectives of GET /slo, and the
    cost of each model's tokens at the organisation's prices (docs/MEASUREMENTS.md)."""
    from .analytics import summarise
    project, _ = perm.require_any(db, user, project_id, "read", SERVICES)
    recs, refs = _records(project, days, user.organisation_id)
    out = summarise(recs, refs, {}, _key_names(db, project), slo_for=slo_resolver(db, project))
    costs = cost_by_model(user.organisation_id, recs)
    none = {"cost": None, "currency": None, "cost_per_million_tokens": None, "cost_basis": "none"}
    out["by_model"] = [{**m, **costs.get(m["model"], none)} for m in out["by_model"]]
    return {"days": days, "slo": slo_out(db, project), **out}


@router.get("/overview")
def gateway_overview(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """Everything the gateway applies to this project, in one place (programme A1.3, A1.14, A1.17 to A1.20)."""
    from ... import models
    from ...adapters.gateway_dataplane import SHED_ORDER, TIERS
    from ..inference.catalogue import BATCH_MULTIPLIER, CACHED_FRACTION, TIER_MULTIPLIER
    from ..inference.tables import GatewayPolicy, Reservation, RoutingRule
    project, _ = perm.require_any(db, user, project_id, "read", SERVICES)
    org, pid = user.organisation_id, project.id
    count = lambda table, *w: db.scalar(select(func.count()).select_from(table).where(
        table.organisation_id == org, table.project_id == pid, *w)) or 0
    project_policy = db.scalar(select(GatewayPolicy).where(GatewayPolicy.organisation_id == org, GatewayPolicy.project_id == pid,
                                                           GatewayPolicy.api_key_id.is_(None)))
    row = _row(db, user, project)
    rails = merged(row.config if row else {})
    rails_on = sum([rails["input"]["jailbreak"], rails["input"]["content_safety"], rails["input"]["topic_control"]["enabled"],
                    rails["input"]["pii_masking"], rails["output"]["content_safety"], rails["output"]["pii_masking"]])
    from ...config import PUBLIC_API_URL
    base = PUBLIC_API_URL.rstrip("/") + "/v1/inference"
    return {
        "base_url": base,
        "formats": [
            {"name": "OpenAI Chat Completions", "path": "/chat/completions", "stream": True},
            {"name": "OpenAI Responses", "path": "/responses", "stream": False},
            {"name": "Anthropic Messages", "path": "/anthropic/v1/messages", "stream": False},
            {"name": "Embeddings", "path": "/embeddings", "stream": False},
            {"name": "Rerank", "path": "/rerank", "stream": False},
            {"name": "Batch (files)", "path": "/batches", "stream": False},
        ],
        "keys": count(models.ApiKey, models.ApiKey.revoked_at.is_(None)),
        "key_policies": count(GatewayPolicy, GatewayPolicy.api_key_id.is_not(None)),
        "project_policy": None if project_policy is None else {
            "requests_per_minute": project_policy.requests_per_minute, "tokens_per_minute": project_policy.tokens_per_minute,
            "token_budget": project_policy.token_budget, "approved_models": project_policy.approved_models},
        "routes": count(RoutingRule),
        "reservations": count(Reservation, Reservation.status == "active"),
        "guardrails_on": rails_on,
        "service_tiers": [{"tier": t, "price_multiplier": str(TIER_MULTIPLIER[t]), "shed_rank": SHED_ORDER.index(t) + 1} for t in TIERS]
        + [{"tier": "batch", "price_multiplier": str(BATCH_MULTIPLIER), "shed_rank": SHED_ORDER.index("batch") + 1}],
        "cached_input_price_fraction": str(CACHED_FRACTION),
    }
