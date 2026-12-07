"""Operator-only routes: onboard a customer and set its services (SPEC.md 15.6)."""
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models, permissions as perm, schemas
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
