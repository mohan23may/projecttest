"""Fleet routes: customer utilisation and token economics (`/v1/utilisation`), operator fleet views
(`/v1/internal/fleet`) and DCIM (`/v1/internal/dcim`), both behind the operator key.

Customer routes are project-scoped and need `read` on any service of the project; a caller sees only the resource
kinds of the services they can read. Every query filters on the caller's organisation, so another tenant's project
is `not_found` and their numbers never appear. Operator routes see every tenant.
"""
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import config, models as core, permissions as perm
from ...adapters import dcim as dc
from ...auth import current_user, operator
from ...db import get_db
from . import economics as eco, facility, views
from .resources import KIND_SERVICES, READ_SERVICES
from .tables import DcimSyncRun

customer = APIRouter(prefix="/v1/utilisation", tags=["utilisation"])
internal = APIRouter(prefix="/v1/internal/fleet", dependencies=[Depends(operator)], tags=["fleet (operator)"])
dcim = APIRouter(prefix="/v1/internal/dcim", dependencies=[Depends(operator)], tags=["dcim (operator)"])
KINDS = ("bare_metal", "instance", "cluster", "deployment", "slurm", "job", "workspace")


def _kinds(allowed: list[str]) -> set[str]:
    if "observability" in allowed:
        return set(KIND_SERVICES)
    return {k for k, services in KIND_SERVICES.items() if services & set(allowed)}


def _project(db: Session, user, project_id: str):
    project, allowed = perm.require_any(db, user, project_id, "read", READ_SERVICES)
    return project, _kinds(allowed)


# ------------------------------------------------------------------------------------------- customer

@customer.get("")
def utilisation(project_id: str, days: int = Query(default=7, ge=1, le=90), user=Depends(current_user),
                db: Session = Depends(get_db)):
    """GPU-hours held and busy, cost and idle cost, per day and per resource, with a recommendation per resource."""
    project, kinds = _project(db, user, project_id)
    return views.customer_utilisation(db, user.organisation_id, project.id, kinds, days)


@customer.get("/tokens")
def tokens(project_id: str, days: int = Query(default=7, ge=1, le=90), user=Depends(current_user), db: Session = Depends(get_db)):
    """Tokens per GPU-hour, cost per million output tokens, and the serverless cost of the same tokens, per
    deployment and per serverless model."""
    project, kinds = _project(db, user, project_id)
    return views.customer_tokens(db, project, kinds, days)


@customer.get("/resources/{kind}/{resource_id}")
def resource(kind: str, resource_id: str, project_id: str, days: int = Query(default=7, ge=1, le=90),
             user=Depends(current_user), db: Session = Depends(get_db)):
    """One resource: its GPUs now (per GPU) and an hourly series over the window."""
    project, kinds = _project(db, user, project_id)
    if kind not in KINDS:
        perm.deny("invalid_request", f"kind must be one of {', '.join(KINDS)}", 422)
    out = views.resource_detail(db, project, kinds, kind, resource_id, days) if kind in kinds else None
    if out is None:
        perm.deny("not_found", "Resource not found", 404)
    return out


# ------------------------------------------------------------------------------------------- operator: fleet

@internal.get("/utilisation")
def fleet_utilisation(days: int = Query(default=7, ge=1, le=90), region: str | None = None, gpu_type: str | None = None,
                      db: Session = Depends(get_db)):
    """Allocation and utilisation of the whole fleet, by pool, product, tenant and day, against the targets."""
    return views.fleet_utilisation(db, days, region, gpu_type)


@internal.get("/tenants/{organisation_id}/utilisation")
def tenant_utilisation(organisation_id: str, days: int = Query(default=7, ge=1, le=90), db: Session = Depends(get_db)):
    """One tenant's resources across all its projects (the customer view, for operations)."""
    if db.get(core.Organisation, organisation_id) is None:
        perm.deny("not_found", "Organisation not found", 404)
    return views.customer_utilisation(db, organisation_id, None, set(KIND_SERVICES), days)


@internal.get("/token-economics")
def token_economics(days: int = Query(default=7, ge=1, le=90), tps: float = Query(default=eco.SECTION_14_6_TPS, gt=0),
                    price: float = Query(default=eco.SECTION_14_6_PRICE, ge=0), db: Session = Depends(get_db)):
    """A1.23: tokens and revenue per GPU-hour per pool and model, serve-or-rent decision, P2 cost per million tokens,
    and the section 14.6 scenarios (`tps` and `price` change their inputs)."""
    return views.token_economics(db, days, tps, price)


# ------------------------------------------------------------------------------------------- operator: DCIM

@dcim.get("/sites")
def sites(db: Session = Depends(get_db)):
    return facility.sites(db)


@dcim.get("/racks")
def racks(site_id: str | None = None, db: Session = Depends(get_db)):
    return facility.racks(db, site_id)


@dcim.get("/racks/{rack_id}")
def rack(rack_id: str, db: Session = Depends(get_db)):
    out = facility.rack_detail(db, rack_id)
    if out is None:
        perm.deny("not_found", "Rack not found", 404)
    return out


@dcim.get("/capacity")
def capacity(gpu_type: str = Query(default="H200"), db: Session = Depends(get_db)):
    if gpu_type not in dc.SERVER_ENVELOPES:
        perm.deny("invalid_request", f"gpu_type must be one of {', '.join(dc.SERVER_ENVELOPES)}", 422)
    return facility.capacity(db, gpu_type)


@dcim.get("/alerts")
def alerts(severity: str | None = Query(default=None, pattern="^(critical|warning)$"), db: Session = Depends(get_db)):
    out = facility.alerts(db)
    if severity:
        out["items"] = [a for a in out["items"] if a["severity"] == severity]
    return out


@dcim.post("/sync")
def sync(db: Session = Depends(get_db)):
    """Pull sites, racks, devices and power feeds from the DCIM system (NetBox with DCIM_ADAPTER=netbox) and record
    what changed."""
    try:
        run = facility.sync(db)
    except Exception as e:                       # the DCIM system is unreachable or refused the request
        db.rollback()
        perm.deny("dcim_unavailable", f"DCIM sync failed: {type(e).__name__}: {str(e)[:200]}", 502)
    db.add(core.AuditLog(organisation_id="platform", actor="operator", action="dcim.sync", target=run.id,
                         detail={"summary": run.summary}))
    db.commit()
    return facility.sync_out(run)


@dcim.get("/sync-runs")
def sync_runs(limit: int = Query(default=20, ge=1, le=100), db: Session = Depends(get_db)):
    rows = db.scalars(select(DcimSyncRun).order_by(DcimSyncRun.at.desc()).limit(limit))
    return {"items": [facility.sync_out(r) for r in rows]}


# ------------------------------------------------------------------------------------------- development only

dev = APIRouter(prefix="/v1/dev/fleet")


class TelemetryIn(BaseModel):
    model_config = {"extra": "forbid"}
    sm: float | None = Field(default=None, ge=0, le=1)
    mem: float | None = Field(default=None, ge=0, le=1)
    temp_add: float | None = Field(default=None, ge=-20, le=40)
    xid: int | None = Field(default=None, ge=0, le=100)


class RackIn(BaseModel):
    model_config = {"extra": "forbid"}
    inlet_c: float | None = Field(default=None, ge=5, le=50)
    phase_skew: float | None = Field(default=None, ge=0, le=0.5)


@dev.put("/telemetry/{resource_id}")
def pin_telemetry(resource_id: str, body: TelemetryIn):
    """Pins the mock telemetry of one resource (demo staging). Mounted only with AUTH_MODE=mock and mock telemetry."""
    from ...adapters.telemetry import MockTelemetry, get_telemetry
    t = get_telemetry()
    if not isinstance(t, MockTelemetry):
        perm.deny("not_found", "Not found", 404)
    t.set_profile(resource_id, **body.model_dump(exclude_none=True))
    return {"resource_id": resource_id, **t.overrides[resource_id]}


@dev.put("/racks/{rack_id}")
def pin_rack(rack_id: str, body: RackIn):
    r = dc.get_readings()
    if type(r) is not dc.MockReadings:
        perm.deny("not_found", "Not found", 404)
    r.set_rack(rack_id, **body.model_dump(exclude_none=True))
    return {"rack_id": rack_id, **r.overrides[rack_id]}


def dev_enabled() -> bool:
    return config.AUTH_MODE == "mock" and config.TELEMETRY_ADAPTER == "mock"
