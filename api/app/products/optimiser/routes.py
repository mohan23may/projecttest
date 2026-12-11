"""Inference optimiser routes (docs/INFERENCE-OPTIMISER.md). Project-scoped like the deployment routes (`?project_id=`).

| Route | Who | What |
|---|---|---|
| `GET /v1/optimiser/workloads` | any signed-in user | the seven presets, every value with its basis |
| `POST /v1/optimiser/recommend?project_id=` | project_admin, developer (create on inference) | model, engine, flags, sizing, price, lane, recipe, gate |
| `POST /v1/optimiser/apply?project_id=` | project_admin, developer | creates a dedicated or shared deployment with the recommended flags |

Nothing is stored by recommend. Apply stores the deployment (through the deploy routes) and an `optimiser.apply`
audit entry with numbers and names only; no prompt is ever taken.
"""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ... import permissions as perm
from ...auth import current_user
from ...db import get_db
from ...routers.common import audit
from . import presets, recommend as rec

router = APIRouter(prefix="/v1/optimiser", tags=["optimiser"])
SERVICE = "inference"
WORKLOAD_PATTERN = "^(" + "|".join(presets.WORKLOADS) + ")$"


class SloIn(BaseModel):
    model_config = {"extra": "forbid"}
    ttft_p95_ms: int | None = Field(default=None, ge=10, le=600_000)
    itl_p95_ms: int | None = Field(default=None, ge=1, le=10_000)


class RecommendIn(BaseModel):
    model_config = {"extra": "forbid"}
    workload: str = Field(pattern=WORKLOAD_PATTERN)
    model: str | None = Field(default=None, min_length=2, max_length=200, pattern=r"^[A-Za-z0-9][\w./-]*$")
    gpu: str | None = Field(default=None, pattern="^(H100|H200|B200)$")
    slo: SloIn | None = None
    rpm: int | None = Field(default=None, ge=1, le=1_000_000)
    prompt_tokens: int | None = Field(default=None, ge=1, le=1_000_000)
    output_tokens: int | None = Field(default=None, ge=0, le=100_000)
    context: int | None = Field(default=None, ge=256, le=524_288)


class ApplyIn(RecommendIn):
    name: str = Field(min_length=2, max_length=40, pattern="^[a-z0-9][a-z0-9-]*$")
    tier: str = Field(default="dedicated", pattern="^(dedicated|shared)$")


def _recommend(org_id: str, body: RecommendIn) -> dict:
    try:
        return rec.recommend(org_id, body.model_dump(exclude={"name", "tier"}))
    except rec.OptimiserError as e:
        perm.deny(e.code, e.message, 422)


@router.get("/workloads")
def workloads(user=Depends(current_user)):
    """Public facts only: the presets and their bases; nothing about the caller's organisation."""
    p = presets.presets()
    return {"items": [p[w] for w in presets.WORKLOADS], "basis_kinds": list(presets.KINDS)}


@router.post("/recommend")
def recommend(body: RecommendIn, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    return {"project_id": project.id, **_recommend(project.organisation_id, body)}


@router.post("/apply", status_code=201)
def apply(body: ApplyIn, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """Creates the recommended deployment through the deploy path (POST /v1/deployments): a registered library model,
    vLLM, the recommended GPU, precision, speculative decoding and engine flags. Recomputed here, never taken from the
    caller."""
    from ..deploy import routes as deploy
    project = perm.require(db, user, project_id, "create", SERVICE)
    out = _recommend(project.organisation_id, body)
    r = out["recommended"]
    if r["model"]["source"] != "library":
        perm.deny("not_deployable", f"{r['model']['id']} is not in the model library; apply deploys library models with vLLM", 422)
    prec = r["precision"]["value"]
    if prec not in ("bf16", "fp8", "mxfp4"):
        perm.deny("quantise_first", f"The recommendation is {prec.upper()}: quantise with the recipe and pass the lm-eval "
                  "gate (onboarding pipeline) first, then deploy the quantised version", 422)
    version = deploy._catalogue_version(db, r["model"]["id"])
    if version is None:
        perm.deny("not_deployable", f"{r['model']['id']} has no approved library version", 422)
    flags = {f["name"]: f["value"] for f in r["flags"] if f["rendered"]}
    engine = {k: flags.get(k) for k in ("max_num_seqs", "max_num_batched_tokens", "kv_cache_dtype", "max_model_len")}
    spec = r["speculative"]
    speculative = None
    if spec.get("method") and body.tier == "dedicated":
        speculative = {"method": spec["method"], "num_speculative_tokens": spec["num_speculative_tokens"]}
    create = deploy.CreateIn(name=body.name, source={"kind": "model_version", "id": version.id}, tier=body.tier,
                             load={k: out["load"][k] for k in ("requests_per_minute", "prompt_tokens", "output_tokens")},
                             gpu_type=r["gpu"]["value"], precision=prec,
                             speculative=speculative, engine_settings=engine)
    d = deploy.create_deployment(create, project.id, user, db)
    audit(db, user, "optimiser.apply", d["id"], {"after": {
        "workload": body.workload, "model": r["model"]["id"], "gpu_type": r["gpu"]["value"], "precision": prec,
        "tier": body.tier, "engine_settings": {k: v for k, v in engine.items() if v is not None},
        "speculative": speculative["method"] if speculative else None}})
    db.commit()
    return {"deployment": d, "recommendation": r}
