"""Service catalogue (always) and sample data (development only)."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models

SERVICES = [
    ("bare_metal", "Bare metal", "Infrastructure", "bare_metal", "sharon_built"),
    ("k8s", "Managed Kubernetes", "Infrastructure", "ai_platform", "rafay_white_label"),
    ("slurm", "Managed Slurm", "Infrastructure", "ai_platform", "rafay_white_label"),
    ("gpu_instances", "GPU instances", "Infrastructure", "ai_platform", "rafay_white_label"),
    ("jobs", "Jobs and queues", "AI workloads", "ai_workloads", "rafay_white_label"),
    ("workspaces", "Workspaces", "AI workloads", "ai_workloads", "rafay_white_label"),
    ("models", "Models", "LLMOps", "ai_workloads", "sharon_built"),
    ("inference", "Inference endpoints", "Inference", "ai_inference", "sharon_built"),
    ("serverless", "Serverless tokens", "Inference", "ai_inference", "sharon_built"),
    ("observability", "Observability", "Operate", "included", "sharon_built"),
    ("security", "Security and audit", "Operate", "included", "sharon_built"),
]


def seed_services(db: Session) -> None:
    from . import products
    for key, name, layer, package, screens in SERVICES + products.services():
        if db.get(models.Service, key) is None:
            db.add(models.Service(key=key, name=name, layer=layer, package=package, screens=screens))
    db.commit()


def seed_sample(db: Session) -> None:
    """Sample organisations and users for local development. Names are invented."""
    if db.scalar(select(models.Organisation).limit(1)) is not None:
        return
    harbour = models.Organisation(name="Harbour Bank", gpu_quota_total=32)
    other = models.Organisation(name="Other Co", gpu_quota_total=8)
    db.add_all([harbour, other])
    db.flush()
    for key in HARBOUR_SERVICES:
        db.add(models.Entitlement(organisation_id=harbour.id, service_key=key))
    for key in ["inference", "serverless", "observability", "security"]:
        db.add(models.Entitlement(organisation_id=other.id, service_key=key))
    admin = models.User(organisation_id=harbour.id, email="admin@harbourbank.test", is_org_admin=True)
    dev = models.User(organisation_id=harbour.id, email="dev@harbourbank.test")
    app_user = models.User(organisation_id=harbour.id, email="app@harbourbank.test")
    other_admin = models.User(organisation_id=other.id, email="admin@other.test", is_org_admin=True)
    ml = models.Group(organisation_id=harbour.id, name="ML engineering")
    apps = models.Group(organisation_id=harbour.id, name="Applications")
    db.add_all([admin, dev, app_user, other_admin, ml, apps])
    db.flush()
    db.add_all([models.GroupMember(group_id=ml.id, user_id=dev.id), models.GroupMember(group_id=apps.id, user_id=app_user.id)])
    db.add(models.Cluster(organisation_id=harbour.id, name="shared-serve", type="kubernetes", gpu_type="H200", gpu_count=4, status="ready"))
    seed_tenant_order(db, harbour, HARBOUR_SERVICES)
    db.commit()


# The sample tenant's order (E1), as the operator would have placed it: shared tenancy, connected, usage billing, the
# services it is entitled to. The reference is invented. It starts unsigned: the organisation admin signs it off in
# Capacity, Contract and capacity (products/platform/contract.py).
SAMPLE_ORDER_REF = "ORD-2026-0117"
SAMPLE_ORDER_SKUS = ["k8s-h200-node", "inst-h200-1x"]
HARBOUR_SERVICES = ["k8s", "slurm", "gpu_instances", "jobs", "models", "inference", "serverless", "observability", "security"]


def seed_tenant_order(db: Session, org: models.Organisation, services: list[str]) -> None:
    from .products.platform import models as pm
    if db.scalar(select(pm.Order).where(pm.Order.organisation_id == org.id, pm.Order.kind == "tenant")) is not None:
        return
    db.add(pm.Order(organisation_id=org.id, order_ref=SAMPLE_ORDER_REF, kind="tenant", status="completed", created_by="operator",
                    detail={"skus": SAMPLE_ORDER_SKUS, "services": sorted(services), "tenancy": "shared", "connectivity": "connected",
                            "sovereign": False, "deployment_profile": "shared", "tenant_id": org.id}))
