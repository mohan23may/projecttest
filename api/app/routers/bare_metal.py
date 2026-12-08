"""Bare metal (SPEC.md 16.2 and 17.2, phase 5a). Whole GPU servers, ordered and released through the
OrchestrationAdapter; Rafay runs the lifecycle. Billed on allocation time (node-seconds), with no dependency on GPU
metrics (16.4): the customer controls the operating system, so DCGM may not be running.

Every node counts 8 GPUs against the project's GPU quota while it is allocated.
"""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models, permissions as perm, schemas
from ..adapters.orchestration import OrchestrationAdapter, get_orchestration
from ..auth import current_user
from ..db import get_db
from ..services import lifecycle
from .common import MAX_LIMIT, audit, page

router = APIRouter(prefix="/v1")
SERVICE = "bare_metal"
GPUS_PER_NODE = 8


def out(a: models.BareMetalAllocation) -> dict:
    return {"id": a.id, "name": a.name, "gpu_type": a.gpu_type, "nodes": a.nodes, "gpus": a.nodes * a.gpus_per_node,
            "status": a.status, "created_at": a.created_at.isoformat(), "created_by": a.created_by,
            "released_at": a.released_at.isoformat() if a.released_at else None}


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
def allocate(project_id: str, body: schemas.BareMetalIn, user=Depends(current_user), db: Session = Depends(get_db),
             orch: OrchestrationAdapter = Depends(get_orchestration)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    wanted = body.nodes * GPUS_PER_NODE
    if lifecycle.gpus_in_use(db, project) + wanted > project.gpu_quota:
        perm.deny("quota_exceeded", f"{wanted} GPUs would exceed the project quota of {project.gpu_quota}")
    a = models.BareMetalAllocation(organisation_id=project.organisation_id, project_id=project.id, name=body.name,
                                   gpu_type=body.gpu_type, nodes=body.nodes, gpus_per_node=GPUS_PER_NODE, created_by=user.email)
    db.add(a)
    db.flush()
    a.external_id = orch.allocate_bare_metal(project.organisation_id, project.id, a.id, body.gpu_type, body.nodes)
    audit(db, user, "bare_metal.allocate", a.id, {"after": {"gpu_type": a.gpu_type, "nodes": a.nodes}})
    db.commit()
    return out(a)


@router.delete("/bare-metal/{allocation_id}", status_code=200)
def release(allocation_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
            orch: OrchestrationAdapter = Depends(get_orchestration)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    a = _get(db, user, project, allocation_id)
    if a.status != "released":
        orch.release_bare_metal(a.external_id)
        a.status, a.released_at = "released", datetime.now(timezone.utc)
        audit(db, user, "bare_metal.release", a.id)
        db.commit()
    return out(a)
