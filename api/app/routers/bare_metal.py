"""Bare metal (SPEC.md 16.2 and 17.2, phase 5a; programme section 9, B.7). Whole GPU servers, served from real host
records: an order takes tenant-ready hosts from the fleet, puts them on the tenant's overlay, images and validates them,
and records them with the OrchestrationAdapter (app/products/baremetal/service.py). Billed on allocation time
(node-seconds) from the acceptance time, with no dependency on GPU metrics (16.4): the customer controls the
operating system, so DCGM may not be running.

Every node counts 8 GPUs while it is allocated, in the one capacity ledger (docs/CAPACITY-LEDGER.md): against the
project's GPU quota (app/services/capacity.py), the tenant quota and the regional pool (placement.check). The order
writes a `platform_allocations` row of kind `bare_metal` so pool accounting and the contract see it. More routes (detail, reboot, reimage,
accept, images, reports) are in app/products/baremetal/routes.py.
"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models, permissions as perm, schemas
from ..auth import current_user
from ..db import get_db
from ..products.baremetal import service as bm
from ..products.baremetal.views import allocation_out as out
from ..products.platform import placement
from ..products.platform.catalogue import get_catalogue
from ..services import capacity
from .common import MAX_LIMIT, audit, page

router = APIRouter(prefix="/v1")
SERVICE = "bare_metal"
GPUS_PER_NODE = 8


def _get(db: Session, user: models.User, project: models.Project, allocation_id: str) -> models.BareMetalAllocation:
    a = db.scalar(select(models.BareMetalAllocation).where(
        models.BareMetalAllocation.id == allocation_id, models.BareMetalAllocation.organisation_id == user.organisation_id,
        models.BareMetalAllocation.project_id == project.id))
    if a is None:
        perm.deny("not_found", "Allocation not found", 404)
    return a


@router.get("/bare-metal")
def list_allocations(project_id: str, limit: int = Query(default=50, ge=1, le=MAX_LIMIT), cursor: str | None = None,
                     user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    q = select(models.BareMetalAllocation).where(models.BareMetalAllocation.organisation_id == user.organisation_id,
                                                 models.BareMetalAllocation.project_id == project.id)
    return page(db, q.order_by(models.BareMetalAllocation.created_at.desc(), models.BareMetalAllocation.id), limit, cursor, out)


@router.post("/bare-metal", status_code=201)
def allocate(project_id: str, body: schemas.BareMetalIn, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    wanted = body.nodes * GPUS_PER_NODE
    if not capacity.fits(db, project, wanted, "direct"):
        perm.deny("quota_exceeded", f"{wanted} GPUs would exceed the project quota of {project.gpu_quota}")
    org = db.get(models.Organisation, user.organisation_id)
    cat = get_catalogue()
    region, _ = placement.place(db, cat, org.id, project.id, body.region)
    victims = placement.check(db, cat, org, region, body.gpu_type, wanted)     # tenant quota, then the regional pool
    try:
        a = bm.provision(db, org, project, body.name, body.gpu_type, body.nodes, body.image_id, body.term, body.term_months,
                         user.email)
    except bm.BareMetalError as e:
        db.rollback()
        perm.deny(e.code, e.message, e.status)
    if victims:
        from ..products.platform.routes import preempt
        preempt(db, victims)
    placement.allocate(db, org.id, project.id, "bare_metal", a.id, region, a.gpu_type, wanted,
                       f"node.{a.gpu_type}.bare_metal", bm.now())
    audit(db, user, "bare_metal.allocate", a.id, {"after": {"gpu_type": a.gpu_type, "nodes": a.nodes, "image_id": a.image_id,
                                                            "term": a.term, "region": region,
                                                            "hosts": [h.id for h in bm.hosts_of(db, a)]}})
    db.commit()
    return out(a)


@router.delete("/bare-metal/{allocation_id}", status_code=200)
def release(allocation_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """Release returns every host through sanitisation (B.6); a host is tenant-ready again only with a passing report."""
    project = perm.require(db, user, project_id, "create", SERVICE)
    a = _get(db, user, project, allocation_id)
    if a.provisioning == "manual":
        perm.deny("manual_allocation", "This allocation is provisioned manually; it is released after migration (B.10)", 409)
    if a.status != "released":
        bm.release(db, a)
        audit(db, user, "bare_metal.release", a.id)
        db.commit()
    return out(a)
