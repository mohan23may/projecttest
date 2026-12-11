"""The tenant's contract: what was ordered, what is committed, reserved and allocated, and the customer's sign-off.

GET /v1/platform/contract reads the tenant Order (E1) with the capacity it commits; POST .../accept records the
organisation admin's sign-off over a SHA-256 of the order's terms, signed with the platform key that signs
bare-metal acceptance reports (products/baremetal/signing.py); POST .../verify checks that signature against the
terms as they are now, with the key the sign-off names (current or retired) and returns the key history. No prices are returned: amounts stay in the billing views, read through the BillingAdapter.
Every query filters by the caller's organisation.
"""
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ... import models as core, permissions as perm
from ...auth import current_user, step_up_org_admin
from ...db import get_db
from ...routers.common import audit
from ...services import capacity
from ..baremetal import signing
from . import models as pm, placement
from .catalogue import get_catalogue

router = APIRouter(prefix="/v1/platform/contract")


def _iso(t: datetime | None) -> str | None:
    if t is None:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).isoformat()


def tenant_order(db: Session, org_id: str) -> pm.Order | None:
    return db.scalar(select(pm.Order).where(pm.Order.organisation_id == org_id, pm.Order.kind == "tenant")
                     .order_by(pm.Order.created_at))


def committed(db: Session, org: core.Organisation) -> dict:
    quotas = {q.gpu_type: q.max_gpus for q in db.scalars(select(pm.TenantQuota).where(pm.TenantQuota.organisation_id == org.id))}
    return {"gpus": org.gpu_quota_total, "by_gpu_type": dict(sorted(quotas.items()))}


def terms(db: Session, org: core.Organisation, order: pm.Order) -> dict:
    """The terms a sign-off covers: the order as sold and the capacity it commits. Changing any of them after the
    sign-off makes the stored hash stale."""
    d = order.detail or {}
    return {"organisation_id": org.id, "order_ref": order.order_ref, "services": sorted(d.get("services", [])),
            "skus": sorted(d.get("skus", [])), "tenancy": d.get("tenancy", "shared"), "connectivity": d.get("connectivity", "connected"),
            "sovereign": bool(d.get("sovereign", False)), "billing_mode": org.billing_mode, "committed": committed(db, org)}


def terms_sha256(t: dict) -> str:
    return hashlib.sha256(signing.canonical(t).encode()).hexdigest()


def _sign_off(db: Session, org_id: str, order_id: str) -> pm.ContractSignOff | None:
    return db.scalar(select(pm.ContractSignOff).where(pm.ContractSignOff.organisation_id == org_id,
                                                      pm.ContractSignOff.order_id == order_id))


def sign_off_out(s: pm.ContractSignOff | None) -> dict | None:
    if s is None:
        return None
    return {"id": s.id, "signed_by": s.signed_by, "signed_at": _iso(s.signed_at), "terms_sha256": s.terms_sha256,
            "signature": s.signature, "key_id": s.key_id}


def _order_out(order: pm.Order, org: core.Organisation) -> dict:
    d = order.detail or {}
    return {"id": order.id, "order_ref": order.order_ref, "status": order.status, "created_at": _iso(order.created_at),
            "services": sorted(d.get("services", [])), "skus": sorted(d.get("skus", [])), "tenancy": d.get("tenancy", "shared"),
            "connectivity": d.get("connectivity", "connected"), "sovereign": bool(d.get("sovereign", False)),
            "billing_mode": org.billing_mode}


def _require_order(db: Session, org_id: str) -> pm.Order:
    order = tenant_order(db, org_id)
    if order is None:
        perm.deny("not_found", "No contract for this organisation", 404)
    return order


@router.get("")
def contract(user=Depends(current_user), db: Session = Depends(get_db)):
    """The tenant order and the capacity around it: committed (quota), reserved, allocated to projects, unallocated
    and in use. Organisation admins only; other tenants' figures are never included."""
    perm.require_org_admin(user)
    org = db.get(core.Organisation, user.organisation_id)
    order = tenant_order(db, org.id)
    cat = get_catalogue()
    reserved: dict[tuple[str, str], int] = defaultdict(int)
    for r in placement.active_reservations(db, org.id):
        reserved[(r.region, r.gpu_type)] += r.gpus
    pools = []
    for reg in cat.regions:
        for gpu_type in sorted(reg.pools):
            h = placement.holdings(db, reg.id, gpu_type)[org.id]
            if h.reserved or h.in_use or h.preemptible:
                pools.append({"region": reg.id, "gpu_type": gpu_type, "reserved": h.reserved, "in_use": h.in_use,
                              "preemptible": h.preemptible, "held": h.held})
    held_by_project: dict[str, float] = defaultdict(float)
    for a in db.scalars(select(pm.Allocation).where(pm.Allocation.organisation_id == org.id, pm.Allocation.ended_at.is_(None))):
        held_by_project[a.project_id] += a.gpus
    projects = db.scalars(select(core.Project).where(core.Project.organisation_id == org.id).order_by(core.Project.name)).all()
    allocated = int(db.scalar(select(func.coalesce(func.sum(core.Project.gpu_quota), 0))
                              .where(core.Project.organisation_id == org.id)))
    in_use_total, in_use_projects = capacity.organisation_in_use(db, org.id)
    sign_off = _sign_off(db, org.id, order.id) if order is not None else None
    db.commit()
    return {
        "order": _order_out(order, org) if order is not None else None,
        "committed": committed(db, org),
        "reserved": {"gpus": sum(reserved.values()),
                     "pools": [{"region": k[0], "gpu_type": k[1], "gpus": v} for k, v in sorted(reserved.items())]},
        "allocated_to_projects": {"gpus": allocated,
                                  "projects": [{"id": p.id, "name": p.name, "gpu_quota": p.gpu_quota,
                                                "held": round(held_by_project.get(p.id, 0.0), 2)} for p in projects]},
        "unallocated": org.gpu_quota_total - allocated,
        # one ledger (docs/CAPACITY-LEDGER.md): per project max(cluster, workloads) + direct, which counts bare metal,
        # training jobs and dedicated endpoints once; `pools` is the regional pool view of platform_allocations
        "in_use": {"gpus": in_use_total, "projects": in_use_projects, "pools": pools},
        "sign_off": sign_off_out(sign_off),
    }


@router.post("/accept")
def accept(user=Depends(step_up_org_admin), db: Session = Depends(get_db)):
    """Records the admin's sign-off of the current terms. Calling it again returns the same sign-off; if the terms
    changed since, it is refused with 409 and the stored sign-off stays as it was. Needs step-up authentication
    (`acr` at ORG_ADMIN_MIN_LOA) with single sign-on."""
    org = db.get(core.Organisation, user.organisation_id)
    order = _require_order(db, org.id)
    digest = terms_sha256(terms(db, org, order))
    existing = _sign_off(db, org.id, order.id)
    if existing is not None:
        if existing.terms_sha256 != digest:
            perm.deny("terms_changed", "The contract terms changed after they were signed", 409)
        return sign_off_out(existing)
    at = datetime.now(timezone.utc)
    payload = {"organisation_id": org.id, "order_id": order.id, "order_ref": order.order_ref, "terms_sha256": digest,
               "signed_by": user.email, "signed_at": _iso(at)}
    text, signature, key_id = signing.sign(payload)
    s = pm.ContractSignOff(organisation_id=org.id, order_id=order.id, signed_by=user.email, signed_at=at, terms_sha256=digest,
                           payload=text, signature=signature, key_id=key_id)
    db.add(s)
    db.flush()
    audit(db, user, "contract.accept", s.id, {"order_id": order.id})
    db.commit()
    return sign_off_out(s)


@router.post("/verify")
def verify(user=Depends(current_user), db: Session = Depends(get_db)):
    """Checks the stored signature with the platform key, and that the signed hash still matches the terms now."""
    perm.require_org_admin(user)
    org = db.get(core.Organisation, user.organisation_id)
    order = _require_order(db, org.id)
    s = _sign_off(db, org.id, order.id)
    if s is None:
        return {"valid": False, "reason": "not_signed", "signature_valid": False, "terms_match": False}
    history = signing.key_history()
    known = any(k["key_id"] == s.key_id for k in history)
    signature_valid = (known and signing.verify_with(s.key_id, s.payload, s.signature)
                       and json.loads(s.payload).get("terms_sha256") == s.terms_sha256)
    terms_match = s.terms_sha256 == terms_sha256(terms(db, org, order))
    if signature_valid and terms_match:
        reason = None
    elif not known:
        reason = "unknown_key"           # signed with a key that is neither current nor listed as retired
    else:
        reason = "signature_invalid" if not signature_valid else "terms_changed"
    status = next((k["status"] for k in history if k["key_id"] == s.key_id), "unknown")
    return {"valid": signature_valid and terms_match, "reason": reason, "signature_valid": signature_valid,
            "terms_match": terms_match, "key_id": s.key_id, "key_status": status, "key_history": history,
            "signed_at": _iso(s.signed_at)}
