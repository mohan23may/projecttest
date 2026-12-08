"""Operator-only routes: onboard a customer and set its services (SPEC.md 15.6); run the usage collector and billing
sync now instead of waiting for the reconciler (phase 5a)."""
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models, permissions as perm, schemas
from ..adapters.billing import BillingAdapter, get_billing
from ..adapters.metering import MeteringAdapter, get_metering
from ..adapters.orchestration import OrchestrationAdapter, get_orchestration
from ..auth import operator
from ..db import get_db

router = APIRouter(prefix="/v1/internal", dependencies=[Depends(operator)])


@router.post("/organisations", status_code=201)
def create_org(body: schemas.OrgIn, db: Session = Depends(get_db), orch: OrchestrationAdapter = Depends(get_orchestration)):
    if db.scalar(select(models.Organisation).where(models.Organisation.name == body.name)) is not None:
        perm.deny("already_exists", "Organisation exists", 409)
    org = models.Organisation(name=body.name, gpu_quota_total=body.gpu_quota_total, billing_mode=body.billing_mode,
                              rafay_org_id=orch.create_org(body.name))
    db.add(org)
    db.flush()
    db.add(models.User(organisation_id=org.id, email=body.admin_email, is_org_admin=True))
    for key in ("observability", "security"):
        db.add(models.Entitlement(organisation_id=org.id, service_key=key))
    db.commit()
    return {"id": org.id, "name": org.name}


@router.put("/organisations/{org_id}/entitlements")
def set_entitlements(org_id: str, body: schemas.EntitlementsIn, db: Session = Depends(get_db)):
    org = db.get(models.Organisation, org_id)
    if org is None:
        perm.deny("not_found", "Organisation not found", 404)
    known = set(db.scalars(select(models.Service.key)))
    unknown = set(body.services) - known
    if unknown:
        perm.deny("invalid_request", f"Unknown services: {sorted(unknown)}", 422)
    wanted = set(body.services) | {"observability", "security"}
    for e in db.scalars(select(models.Entitlement).where(models.Entitlement.organisation_id == org_id)):
        db.delete(e)
    db.flush()
    for key in wanted:
        db.add(models.Entitlement(organisation_id=org_id, service_key=key))
    db.commit()
    return {"organisation_id": org_id, "services": sorted(wanted)}


@router.post("/usage/collect")
def collect_usage(body: schemas.CollectIn | None = None, db: Session = Depends(get_db),
                  metering: MeteringAdapter = Depends(get_metering), billing: BillingAdapter = Depends(get_billing)):
    """Copy usage events, prices and rated lines now. Idempotent: running it twice changes nothing."""
    from ..services import ledger
    body = body or schemas.CollectIn()
    return ledger.run(db, metering, billing, body.organisation_ids, body.start, body.end)


@router.get("/runtimes")
def runtimes():
    """Connection check for every configured runtime (RUNTIME_URLS): health, models, documented metrics."""
    from ..adapters import runtimes as rt
    return {"runtimes": rt.probe_all(), "known_kinds": sorted(rt.PROFILES)}
