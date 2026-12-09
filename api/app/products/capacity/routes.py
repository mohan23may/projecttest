"""Capacity planning routes (docs/FORECAST.md).

- /v1/projects/{project_id}/capacity-demand: a project's pipeline of demand items. Read needs `read` on the project;
  create, edit and delete need `create` (developer or project admin). Approving or committing an item, and changing an
  item that is approved or committed, needs an organisation admin.
- GET /v1/capacity/demand: every project's items (organisation admins).
- GET /v1/capacity/forecast: demand against supply. An organisation admin sees every project, supply and the
  recommendations; anyone else names a project they can read and sees only its share, without supply or totals.

Every query filters by the caller's organisation. The audit records ids and fields; a note is recorded only as present.
"""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import models as core, permissions as perm
from ...auth import current_user
from ...db import get_db
from ...routers.common import audit
from ..platform.catalogue import get_catalogue
from . import forecast as fc
from .models import DemandItem

router = APIRouter(tags=["capacity"])
MONTH = r"^\d{4}-(0[1-9]|1[0-2])$"
KINDS = "^(training|fine_tuning|inference|batch)$"
STAGE = "^(idea|proposed|approved|committed)$"
GPU = "^(H100|H200|B200)$"
FIELDS = ("name", "kind", "gpu_type", "gpu_count", "start_month", "duration_months", "every_months", "stage", "likelihood", "region")


class DemandIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=80)
    kind: str = Field(pattern=KINDS)
    gpu_type: str = Field(pattern=GPU)
    gpu_count: int = Field(ge=1, le=1024)
    start_month: str = Field(pattern=MONTH)
    duration_months: int | None = Field(default=None, ge=1, le=36)     # None: ongoing
    every_months: int | None = Field(default=None, ge=2, le=12)
    stage: str = Field(default="proposed", pattern=STAGE)
    likelihood: float | None = Field(default=None, ge=0, le=1)
    region: str | None = None
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _repeat(self):
        if self.every_months is not None and (self.duration_months or 1) > self.every_months:
            raise ValueError("duration_months must not be longer than every_months")
        return self


class DemandPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=2, max_length=80)
    kind: str | None = Field(default=None, pattern=KINDS)
    gpu_type: str | None = Field(default=None, pattern=GPU)
    gpu_count: int | None = Field(default=None, ge=1, le=1024)
    start_month: str | None = Field(default=None, pattern=MONTH)
    duration_months: int | None = Field(default=None, ge=1, le=36)
    ongoing: bool | None = None
    every_months: int | None = Field(default=None, ge=0, le=12)     # 0: stop repeating
    stage: str | None = Field(default=None, pattern=STAGE)
    likelihood: float | None = Field(default=None, ge=0, le=1)
    region: str | None = None
    note: str | None = Field(default=None, max_length=500)


def _region(region: str | None) -> str:
    cat = get_catalogue()
    region = region or cat.default_region
    r = cat.region(region)
    if r is None or r.status == "retired":
        perm.deny("invalid_request", f"Unknown region {region}", 422)
    return region


def _fields(i: DemandItem) -> dict:
    return {k: getattr(i, k) for k in FIELDS} | {"note": i.note is not None}


def _get(db: Session, user, project_id: str, item_id: str) -> DemandItem:
    i = db.get(DemandItem, item_id)
    if i is None or i.organisation_id != user.organisation_id or i.project_id != project_id:
        perm.deny("not_found", "Demand item not found", 404)
    return i


def _decide(user, stage: str) -> None:
    if stage in fc.FIRM and not user.is_org_admin:
        perm.deny("role_not_allowed", "Only an organisation admin can approve or commit demand")


@router.get("/v1/projects/{project_id}/capacity-demand")
def list_demand(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read")
    rows = db.scalars(select(DemandItem).where(DemandItem.organisation_id == user.organisation_id,
                                               DemandItem.project_id == project.id)
                      .order_by(DemandItem.start_month, DemandItem.name, DemandItem.created_at))
    return {"items": [fc.item_out(i, {project.id: project.name}) for i in rows], "stages": fc.DEFAULT_LIKELIHOOD}


@router.post("/v1/projects/{project_id}/capacity-demand", status_code=201)
def create_demand(project_id: str, body: DemandIn, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "create")
    _decide(user, body.stage)
    now = datetime.now(timezone.utc)
    i = DemandItem(organisation_id=user.organisation_id, project_id=project.id, name=body.name, kind=body.kind,
                   gpu_type=body.gpu_type, gpu_count=body.gpu_count, start_month=body.start_month,
                   duration_months=body.duration_months, every_months=body.every_months, stage=body.stage,
                   likelihood=body.likelihood if body.likelihood is not None else fc.DEFAULT_LIKELIHOOD[body.stage],
                   region=_region(body.region), note=body.note or None, created_by=user.email, created_at=now, updated_at=now,
                   decided_by=user.email if body.stage in fc.FIRM else None, decided_at=now if body.stage in fc.FIRM else None)
    db.add(i)
    db.flush()
    audit(db, user, "capacity_demand.create", i.id, {"project_id": project.id, "after": _fields(i)})
    db.commit()
    return fc.item_out(i, {project.id: project.name})


@router.get("/v1/projects/{project_id}/capacity-demand/{item_id}")
def get_demand(project_id: str, item_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read")
    return fc.item_out(_get(db, user, project.id, item_id), {project.id: project.name})


@router.patch("/v1/projects/{project_id}/capacity-demand/{item_id}")
def update_demand(project_id: str, item_id: str, body: DemandPatch, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "create")
    i = _get(db, user, project.id, item_id)
    _decide(user, i.stage)                       # an approved or committed item is changed by an admin only
    given = body.model_dump(exclude_unset=True)
    if "stage" in given and given["stage"] is not None:
        _decide(user, given["stage"])
    before = _fields(i)
    for k in ("name", "kind", "gpu_type", "gpu_count", "start_month"):
        if given.get(k) is not None:
            setattr(i, k, given[k])
    if given.get("ongoing"):
        i.duration_months, i.every_months = None, None
    elif "duration_months" in given:
        i.duration_months = given["duration_months"]
    if "every_months" in given:
        i.every_months = given["every_months"] or None
    if i.every_months is not None and (i.duration_months or 1) > i.every_months:
        perm.deny("invalid_request", "duration_months must not be longer than every_months", 422)
    if "region" in given:
        i.region = _region(given["region"])
    if "note" in given:
        i.note = given["note"] or None
    if given.get("stage") and given["stage"] != i.stage:
        i.stage = given["stage"]
        if given.get("likelihood") is None:
            i.likelihood = fc.DEFAULT_LIKELIHOOD[i.stage]
        if i.stage in fc.FIRM:
            i.decided_by, i.decided_at = user.email, datetime.now(timezone.utc)
    if given.get("likelihood") is not None:
        i.likelihood = given["likelihood"]
    i.updated_at = datetime.now(timezone.utc)
    after = _fields(i)
    audit(db, user, "capacity_demand.update", i.id, {"project_id": project.id,
                                                     "before": {k: v for k, v in before.items() if after[k] != v},
                                                     "after": {k: v for k, v in after.items() if before[k] != v}})
    db.commit()
    return fc.item_out(i, {project.id: project.name})


@router.delete("/v1/projects/{project_id}/capacity-demand/{item_id}", status_code=204)
def delete_demand(project_id: str, item_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "create")
    i = _get(db, user, project.id, item_id)
    _decide(user, i.stage)
    audit(db, user, "capacity_demand.delete", i.id, {"project_id": project.id, "before": _fields(i)})
    db.delete(i)
    db.commit()


@router.get("/v1/capacity/demand")
def org_demand(stage: str | None = Query(default=None, pattern=STAGE), user=Depends(current_user), db: Session = Depends(get_db)):
    """Every project's demand items (organisation admins)."""
    perm.require_org_admin(user)
    names = {p.id: p.name for p in db.scalars(select(core.Project).where(core.Project.organisation_id == user.organisation_id))}
    q = select(DemandItem).where(DemandItem.organisation_id == user.organisation_id)
    if stage:
        q = q.where(DemandItem.stage == stage)
    rows = sorted(db.scalars(q), key=lambda i: (names.get(i.project_id, ""), i.start_month, i.name))
    return {"items": [fc.item_out(i, names) for i in rows], "stages": fc.DEFAULT_LIKELIHOOD}


@router.get("/v1/capacity/forecast")
def forecast(horizon: int = Query(default=6, ge=1, le=18), scenario: str = Query(default="likely", pattern="^(committed|likely|all)$"),
             region: str | None = None, gpu_type: str | None = Query(default=None, pattern=GPU), project_id: str | None = None,
             user=Depends(current_user), db: Session = Depends(get_db)):
    """GPU demand per month and GPU type (baseline, pipeline, P50, P90, committed) against supply, with the first
    shortfall per GPU type, the contributing projects and items, and recommendations. Changes nothing."""
    if not user.is_org_admin:
        if not project_id:
            perm.deny("role_not_allowed", "The organisation-wide forecast needs an organisation admin; name a project_id to see its share")
        perm.require(db, user, project_id, "read")
    elif project_id:
        perm.get_project(db, user, project_id)
    if region is not None:
        _region(region)
    return fc.build(db, user, horizon=horizon, scenario=scenario, region=region, gpu_type=gpu_type, project_id=project_id)
