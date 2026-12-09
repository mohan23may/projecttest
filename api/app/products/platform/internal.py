"""Operator-only routes for Project C, platform (Sharon AI operations; `X-Operator-Key`).

- Orders (E1): an order creates the tenant. The tenant id is the organisation id; it is the Rafay organisation's
  name and the billing account's tenant reference, so both systems carry the same id.
- Tenant quotas (C.3), organisation sovereignty (C.9), catalogue publishing to SKU Studio (F.4).
- Billing reconciliation (C.6, E8): run the daily job, issue the billing platform's invoice, read the reports.
- Failure drills (E10): fail a node or a region in the mock cluster system. Mock only.
"""
from datetime import timezone

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import models as core, permissions as perm
from ...adapters.metering import MeteringAdapter, get_metering
from ...adapters.orchestration import OrchestrationAdapter, get_orchestration
from ...auth import operator
from ...db import get_db
from . import models as pm, reconciliation
from .adapters import get_clusters, get_platform_billing
from .catalogue import get_catalogue, get_sku_adapter
from .routes import order_out, policy_out, set_policy
from .schemas import DrillIn, InvoiceIn, OrderIn, QuotaIn, ReconcileIn, SovereigntyIn

router = APIRouter(prefix="/v1/internal/platform", dependencies=[Depends(operator)])
INCLUDED = ("observability", "security")
OPERATOR = "operator"


def _audit(db: Session, org_id: str, action: str, target: str, detail: dict | None = None) -> None:
    db.add(core.AuditLog(organisation_id=org_id, actor=OPERATOR, action=action, target=target, detail=detail))


@router.post("/orders", status_code=201)
def create_order(body: OrderIn, db: Session = Depends(get_db), orch: OrchestrationAdapter = Depends(get_orchestration)):
    """E1: an order creates the tenant in the orchestration system and the billing account, with one tenant id.
    Retrying with the same `order_ref` completes a partly done order and creates nothing twice."""
    cat = get_catalogue()
    unknown = [s for s in body.skus if cat.sku(s) is None or cat.sku(s).status == "retired"]
    if unknown:
        perm.deny("invalid_request", f"Unknown SKUs: {unknown}", 422)
    services = set(body.services) | {cat.sku(s).service_key for s in body.skus if cat.sku(s).service_key} | set(INCLUDED)
    known = set(db.scalars(select(core.Service.key)))
    if services - known:
        perm.deny("invalid_request", f"Unknown services: {sorted(services - known)}", 422)
    order = db.scalar(select(pm.Order).where(pm.Order.order_ref == body.order_ref))
    if order is not None and order.status == "completed":
        return order_out(order)
    org = db.scalar(select(core.Organisation).where(core.Organisation.name == body.customer_name))
    if org is not None and (order is None or order.organisation_id != org.id):
        perm.deny("already_exists", "An organisation with this name exists", 409)
    if org is None:
        org = core.Organisation(name=body.customer_name, gpu_quota_total=body.gpu_quota_total, billing_mode=body.billing_mode)
        db.add(org)
        db.flush()
        order = pm.Order(organisation_id=org.id, order_ref=body.order_ref, kind="tenant", status="in_progress",
                         created_by=OPERATOR, detail={"skus": body.skus, "catalogue_version": cat.version,
                                                      "tenancy": body.tenancy, "connectivity": body.connectivity})
        db.add(order)
        db.commit()                                   # recorded before calling out, so a retry finds it
    tenant_id = org.id
    org.rafay_org_id = orch.create_org(tenant_id)     # orchestration tenant named by the tenant id
    account = get_platform_billing().create_account(tenant_id, body.customer_name, body.billing_mode, org.rafay_org_id)
    if db.scalar(select(core.User).where(core.User.email == body.admin_email)) is None:
        db.add(core.User(organisation_id=org.id, email=body.admin_email, is_org_admin=True))
    have = set(db.scalars(select(core.Entitlement.service_key).where(core.Entitlement.organisation_id == org.id)))
    for key in sorted(services - have):
        db.add(core.Entitlement(organisation_id=org.id, service_key=key))
    if body.sovereign:
        set_policy(db, org.id, None, SovereigntyIn(sovereign=True), OPERATOR)
    order.status = "completed"
    order.detail = {**order.detail, "tenant_id": tenant_id, "rafay_org_id": org.rafay_org_id,
                    "billing_account_id": account["account_id"], "services": sorted(services), "sovereign": body.sovereign,
                    "tenancy": body.tenancy, "connectivity": body.connectivity,
                    "deployment_profile": "airgapped" if body.connectivity == "airgapped" else body.tenancy}
    _audit(db, org.id, "order.complete", order.id, {"order_ref": body.order_ref})
    db.commit()
    return order_out(order)


@router.get("/orders/{order_id}")
def get_order(order_id: str, db: Session = Depends(get_db)):
    o = db.get(pm.Order, order_id)
    if o is None:
        perm.deny("not_found", "Order not found", 404)
    return order_out(o)


def _org(db: Session, org_id: str) -> core.Organisation:
    org = db.get(core.Organisation, org_id)
    if org is None:
        perm.deny("not_found", "Organisation not found", 404)
    return org


@router.put("/organisations/{org_id}/quotas")
def set_quotas(org_id: str, body: QuotaIn, db: Session = Depends(get_db)):
    """C.3: per-tenant GPU quota by GPU type. Replaces the tenant's quota rows."""
    _org(db, org_id)
    for q in db.scalars(select(pm.TenantQuota).where(pm.TenantQuota.organisation_id == org_id)):
        db.delete(q)
    db.flush()
    for gpu_type, limit in body.quotas.items():
        if limit < 0:
            perm.deny("invalid_request", "Quotas are not negative", 422)
        db.add(pm.TenantQuota(organisation_id=org_id, gpu_type=gpu_type, max_gpus=limit))
    _audit(db, org_id, "quota.set", org_id, {"after": body.quotas})
    db.commit()
    return {"organisation_id": org_id, "quotas": body.quotas}


@router.put("/organisations/{org_id}/sovereignty")
def set_org_sovereignty(org_id: str, body: SovereigntyIn, db: Session = Depends(get_db)):
    """C.9: mark a tenant sovereign. Its data and control plane are then pinned to Australian regions."""
    _org(db, org_id)
    p = set_policy(db, org_id, None, body, OPERATOR)
    _audit(db, org_id, "sovereignty.set", org_id, {"after": {"sovereign": body.sovereign}})
    db.commit()
    return policy_out(p)


@router.post("/catalogue/publish")
def publish_catalogue():
    """F.4: publish the approved catalogue version to Rafay SKU Studio."""
    return get_sku_adapter().publish(get_catalogue())


@router.get("/catalogue/published")
def published_catalogue():
    cat = get_catalogue()
    pub = get_sku_adapter().published()
    return {"catalogue_version": cat.version, "checksum": cat.checksum, "published": pub,
            "in_step": bool(pub and pub["checksum"] == cat.checksum)}


@router.post("/reconcile")
def reconcile(body: ReconcileIn | None = None, db: Session = Depends(get_db),
              metering: MeteringAdapter = Depends(get_metering)):
    """C.6: the daily reconciliation job. Defaults to the previous UTC day for every organisation."""
    body = body or ReconcileIn()
    start = body.start.astimezone(timezone.utc) if body.start else None
    end = body.end.astimezone(timezone.utc) if body.end else None
    runs = reconciliation.run_daily(db, metering, get_platform_billing(), body.day, body.organisation_ids, start, end)
    return {"runs": [reconciliation.run_out(r) for r in runs]}


@router.get("/reconciliation-runs")
def reconciliation_runs(organisation_id: str | None = None, db: Session = Depends(get_db)):
    q = select(pm.ReconciliationRun).order_by(pm.ReconciliationRun.period_start)
    if organisation_id:
        q = q.where(pm.ReconciliationRun.organisation_id == organisation_id)
    return {"items": [reconciliation.run_out(r) for r in db.scalars(q)]}


@router.post("/invoices")
def issue_invoice(body: InvoiceIn, db: Session = Depends(get_db)):
    """Ask the billing platform to issue the invoice for a period (mock: from its own rated lines)."""
    _org(db, body.organisation_id)
    return get_platform_billing().issue_invoice(body.organisation_id, body.start.astimezone(timezone.utc),
                                                body.end.astimezone(timezone.utc))


@router.post("/drills/node-failure")
def node_failure(body: DrillIn, db: Session = Depends(get_db)):
    """E10: fail one node of a cluster in the mock cluster system."""
    adapter = get_clusters()
    if not hasattr(adapter, "fail_node"):
        perm.deny("not_available", "Failure drills run against the mock cluster system only", 501)
    d = db.get(pm.PlatformCluster, body.cluster_id or "")
    if d is None:
        perm.deny("not_found", "Cluster not found", 404)
    return {"cluster_id": d.cluster_id, "failed_node": adapter.fail_node(d.external_id)}


@router.post("/drills/region-outage")
def region_outage(body: DrillIn):
    adapter = get_clusters()
    if not hasattr(adapter, "fail_region"):
        perm.deny("not_available", "Failure drills run against the mock cluster system only", 501)
    if get_catalogue().region(body.region or "") is None:
        perm.deny("not_found", "Region not found", 404)
    adapter.fail_region(body.region)
    return {"region": body.region, "status": "down"}


@router.post("/drills/region-restore")
def region_restore(body: DrillIn):
    adapter = get_clusters()
    if not hasattr(adapter, "restore_region"):
        perm.deny("not_available", "Failure drills run against the mock cluster system only", 501)
    adapter.restore_region(body.region)
    return {"region": body.region, "status": "up"}
