"""Customer routes for Project C, platform (programme document section 10). All under /v1/platform.

Every query filters by the caller's organisation. Project resources (clusters, instances, enclaves) use the
permission check of SPEC.md 15.4 with their service key; tenant-level resources (reservations, marketplace
purchases, sovereignty evidence, billing views) need an organisation admin.
"""
import math
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import config, models as core, permissions as perm
from ...adapters.orchestration import OrchestrationAdapter, get_orchestration
from ...auth import current_user, step_up_org_admin
from ...db import get_db
from ...routers.common import audit
from ...services import capacity
from . import models as pm, placement, reconciliation
from .adapters import get_clusters, get_enclaves, get_instances, get_platform_billing
from .catalogue import get_catalogue
from .schemas import ClusterIn, EnclaveIn, FailoverIn, InstanceIn, PurchaseIn, ReservationIn, ScaleIn, SovereigntyIn, UpgradeIn

router = APIRouter(prefix="/v1/platform")
CLUSTER_SERVICES = ["k8s", "slurm"]
INSTANCE_SERVICE = "gpu_instances"
ENCLAVE_SERVICE = "confidential_ai"


def _iso(t: datetime | None) -> str | None:
    if t is None:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).isoformat()


def _at(adapter) -> datetime:
    """Event time on the orchestration system's clock (mocks run on a test clock)."""
    clock = getattr(adapter, "clock", None)
    return datetime.fromtimestamp(clock(), timezone.utc) if clock else datetime.now(timezone.utc)


def _version(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.split("."))


# ------------------------------------------------------------------ catalogue (F.4) and regions (C.12)

@router.get("/catalogue")
def catalogue(product: str | None = None, region: str | None = None, include_retired: bool = False,
              user=Depends(current_user)):
    cat = get_catalogue()
    skus = [s.model_dump() | {"gpus_held": s.gpus_held} for s in cat.skus
            if (include_retired or s.status != "retired") and (product is None or s.product == product)
            and (region is None or region in s.regions)]
    return {"version": cat.version, "checksum": cat.checksum, "currency": cat.currency,
            "changelog": [c.model_dump() for c in cat.changelog], "skus": skus,
            "cluster_shapes": [c.model_dump() for c in cat.cluster_shapes],
            "kubernetes_versions": cat.kubernetes_versions.model_dump(),
            "sla_documents": [d.model_dump() for d in cat.sla_documents]}


@router.get("/regions")
def regions(user=Depends(current_user)):
    cat = get_catalogue()
    return {"default_region": cat.default_region,
            "regions": [{k: v for k, v in r.model_dump().items() if k != "pools"} | {"gpu_types": sorted(r.pools)}
                        for r in cat.regions]}


# ------------------------------------------------------------------ clusters (C.2, C.7, C.12)

def cluster_out(c: core.Cluster, d: pm.PlatformCluster, live: dict | None = None, incidents: bool = True) -> dict:
    out = {"id": c.id, "name": c.name, "type": c.type, "shape": d.shape, "sku_id": d.sku_id, "gpu_type": c.gpu_type,
           "nodes": d.node_count, "gpus": d.node_count * d.gpus_per_node, "status": c.status, "version": d.version,
           "previous_version": d.previous_version, "region": d.region, "control_plane_region": d.control_plane_region,
           "project_id": d.project_id, "created_by": d.created_by, "created_at": _iso(d.created_at),
           "deleted_at": _iso(d.deleted_at), "ready_in_seconds": None}
    if live is not None and live.get("busy_until") is not None and c.status in BUSY:
        out["ready_in_seconds"] = max(0, int(math.ceil(live["busy_until"] - get_clusters().clock())))
    if live is not None and incidents:
        out["incidents"] = [{**i, "detected_at": _iso(datetime.fromtimestamp(i["detected_at"], timezone.utc)),
                             "recovered_at": _iso(datetime.fromtimestamp(i["recovered_at"], timezone.utc)) if i["recovered_at"] else None,
                             "recovery_seconds": (i["recovered_at"] - i["detected_at"]) if i["recovered_at"] else None}
                            for i in live.get("incidents", [])]
        out["failed_nodes"] = live.get("failed_nodes", 0)
    return out


BUSY = ("provisioning", "scaling", "upgrading", "rolling_back", "failing_over")


def readiness(db: Session, c: core.Cluster) -> tuple[str, int | None]:
    """A cluster's state from the ClusterAdapter (refreshed into the row when it is a managed cluster), and the seconds
    until the operation under way ends (None when nothing is under way or the cluster is not managed here)."""
    d = db.scalar(select(pm.PlatformCluster).where(pm.PlatformCluster.cluster_id == c.id,
                                                   pm.PlatformCluster.organisation_id == c.organisation_id))
    if d is None or c.status == "deleted":
        return c.status, None
    try:
        live = refresh(db, c, d)
    except Exception:                            # the orchestration system is unreachable: the stored state
        return c.status, None
    until = live.get("busy_until")
    if until is None or c.status not in BUSY:
        return c.status, None
    return c.status, max(0, int(math.ceil(until - get_clusters().clock())))


def eta_text(seconds: int | None) -> str:
    """'ready in about 2 min' (at least 1 min), or '' when unknown."""
    return "" if seconds is None else f"ready in about {max(1, math.ceil(seconds / 60))} min"


def refresh(db: Session, c: core.Cluster, d: pm.PlatformCluster) -> dict:
    """Copy the cluster's live state from the ClusterAdapter (Rafay owns the lifecycle)."""
    live = get_clusters().status(d.external_id)
    c.status = live["status"]
    if live["status"] != "deleted":
        d.version, d.previous_version = live["version"], live["previous_version"]
        d.region, d.control_plane_region = live["region"], live["control_plane_region"]
    return live


def _get_cluster(db: Session, user, cluster_id: str, project_id: str) -> tuple[core.Cluster, pm.PlatformCluster]:
    d = db.scalar(select(pm.PlatformCluster).where(pm.PlatformCluster.cluster_id == cluster_id,
                                                   pm.PlatformCluster.organisation_id == user.organisation_id,
                                                   pm.PlatformCluster.project_id == project_id))
    if d is None:
        perm.deny("not_found", "Cluster not found", 404)
    return db.get(core.Cluster, d.cluster_id), d


def _require_ready(c: core.Cluster, allowed=("ready",)) -> None:
    if c.status not in allowed:
        perm.deny("cluster_busy", f"The cluster is {c.status}", 409)


def preempt(db: Session, victims: list[pm.Allocation]) -> None:
    """Preempt preemptible instances to free capacity (C.8). Recorded in each owner's audit log."""
    inst_adapter = get_instances()
    at = _at(inst_adapter)
    for a in victims:
        i = db.scalar(select(pm.GpuInstance).where(pm.GpuInstance.id == a.resource_id,
                                                   pm.GpuInstance.organisation_id == a.organisation_id))
        if i is None:
            continue
        inst_adapter.preempt(i.external_id)
        i.status, i.released_at = "preempted", at
        a.ended_at = at
        db.add(core.AuditLog(organisation_id=i.organisation_id, actor="system:preemption", action="instance.preempt", target=i.id))


def require_project_quota(db: Session, project: core.Project, gpus: float, kind: str) -> None:
    """The project's GPU quota, from the one capacity ledger (app/services/capacity.py, docs/CAPACITY-LEDGER.md)."""
    if gpus > 0 and not capacity.fits(db, project, gpus, kind):
        perm.deny("quota_exceeded", f"{gpus:g} more GPUs would exceed the project quota of {project.gpu_quota}")


@router.post("/clusters", status_code=201)
def create_cluster(project_id: str, body: ClusterIn, user=Depends(current_user), db: Session = Depends(get_db),
                   orch: OrchestrationAdapter = Depends(get_orchestration)):
    cat = get_catalogue()
    shape = cat.shape(body.shape)
    if shape is None:
        perm.deny("invalid_request", f"Unknown cluster shape {body.shape}", 422)
    service = "k8s" if shape.type == "kubernetes" else "slurm"
    project = perm.require(db, user, project_id, "create", service)
    sku = cat.sku(shape.sku)
    nodes = body.nodes or shape.nodes
    if not shape.min_nodes <= nodes <= shape.max_nodes:
        perm.deny("invalid_request", f"{shape.id} takes {shape.min_nodes} to {shape.max_nodes} nodes", 422)
    version = body.version or cat.kubernetes_versions.default
    if version not in cat.kubernetes_versions.supported:
        perm.deny("invalid_request", f"Version {version} is not supported", 422)
    if db.scalar(select(core.Cluster).where(core.Cluster.organisation_id == user.organisation_id, core.Cluster.name == body.name,
                                            core.Cluster.status != "deleted")) is not None:
        perm.deny("already_exists", "A cluster with this name exists", 409)
    region, cp_region = placement.place(db, cat, user.organisation_id, project.id, body.region, sku)
    require_project_quota(db, project, nodes * shape.gpus_per_node, "cluster")
    org = db.get(core.Organisation, user.organisation_id)
    preempt(db, placement.check(db, cat, org, region, shape.gpu_type, nodes * shape.gpus_per_node))
    c = core.Cluster(organisation_id=org.id, name=body.name, type=shape.type, gpu_type=shape.gpu_type,
                     gpu_count=nodes * shape.gpus_per_node, status="provisioning")
    db.add(c)
    db.flush()
    adapter = get_clusters()
    ext = adapter.create(org.id, c.id, {"project_id": project.id, "service_key": service, "billing_sku": sku.billing_sku,
                                        "gpu_type": shape.gpu_type, "gpus_per_node": shape.gpus_per_node, "nodes": nodes,
                                        "region": region, "control_plane_region": cp_region, "version": version})
    c.rafay_cluster_id = ext
    d = pm.PlatformCluster(cluster_id=c.id, organisation_id=org.id, project_id=project.id, shape=shape.id, sku_id=sku.id,
                           region=region, control_plane_region=cp_region, version=version, node_count=nodes,
                           gpus_per_node=shape.gpus_per_node, external_id=ext, created_by=user.email)
    db.add(d)
    placement.allocate(db, org.id, project.id, "cluster", c.id, region, shape.gpu_type, nodes * shape.gpus_per_node,
                       sku.billing_sku, _at(adapter))
    orch.attach_cluster(project.rafay_project_id or project.id, ext, project.name)
    db.add(core.ProjectCluster(project_id=project.id, cluster_id=c.id, namespace=project.name))
    audit(db, user, "cluster.create", c.id, {"after": {"shape": shape.id, "nodes": nodes, "region": region, "version": version}})
    db.commit()
    return cluster_out(c, d)


@router.get("/clusters")
def list_clusters(project_id: str, include_deleted: bool = False, user=Depends(current_user), db: Session = Depends(get_db)):
    project, _ = perm.require_any(db, user, project_id, "read", CLUSTER_SERVICES)
    rows = db.scalars(select(pm.PlatformCluster).where(pm.PlatformCluster.organisation_id == user.organisation_id,
                                                       pm.PlatformCluster.project_id == project.id)
                      .order_by(pm.PlatformCluster.created_at))
    out = []
    for d in rows:
        c = db.get(core.Cluster, d.cluster_id)
        live = refresh(db, c, d) if c.status != "deleted" else None
        if include_deleted or c.status != "deleted":
            out.append(cluster_out(c, d, live, incidents=False))
    db.commit()
    return {"items": out}


@router.get("/clusters/{cluster_id}")
def get_cluster(cluster_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    perm.require_any(db, user, project_id, "read", CLUSTER_SERVICES)
    c, d = _get_cluster(db, user, cluster_id, project_id)
    live = refresh(db, c, d) if c.status != "deleted" else {"incidents": []}
    db.commit()
    return cluster_out(c, d, live)


def _cluster_for_change(db, user, cluster_id, project_id):
    c, d = _get_cluster(db, user, cluster_id, project_id)
    project = perm.require(db, user, project_id, "create", "k8s" if c.type == "kubernetes" else "slurm")
    if c.status == "deleted":
        perm.deny("not_found", "Cluster not found", 404)
    refresh(db, c, d)
    return project, c, d


@router.post("/clusters/{cluster_id}/scale")
def scale_cluster(cluster_id: str, project_id: str, body: ScaleIn, user=Depends(current_user), db: Session = Depends(get_db)):
    project, c, d = _cluster_for_change(db, user, cluster_id, project_id)
    _require_ready(c)
    cat = get_catalogue()
    shape = cat.shape(d.shape)
    if not shape.min_nodes <= body.nodes <= shape.max_nodes:
        perm.deny("invalid_request", f"{shape.id} takes {shape.min_nodes} to {shape.max_nodes} nodes", 422)
    if body.nodes == d.node_count:
        return cluster_out(c, d)
    org = db.get(core.Organisation, user.organisation_id)
    if body.nodes > d.node_count:
        require_project_quota(db, project, (body.nodes - d.node_count) * d.gpus_per_node, "cluster")
        preempt(db, placement.check(db, cat, org, d.region, c.gpu_type, (body.nodes - d.node_count) * d.gpus_per_node))
    adapter = get_clusters()
    adapter.scale(d.external_id, body.nodes)
    at = _at(adapter)
    placement.end_allocation(db, org.id, c.id, at)
    placement.allocate(db, org.id, project.id, "cluster", c.id, d.region, c.gpu_type, body.nodes * d.gpus_per_node,
                       cat.sku(d.sku_id).billing_sku, at)
    before = d.node_count
    d.node_count, c.gpu_count = body.nodes, body.nodes * d.gpus_per_node
    refresh(db, c, d)
    audit(db, user, "cluster.scale", c.id, {"before": {"nodes": before}, "after": {"nodes": body.nodes}})
    db.commit()
    return cluster_out(c, d)


@router.post("/clusters/{cluster_id}/upgrade")
def upgrade_cluster(cluster_id: str, project_id: str, body: UpgradeIn, user=Depends(current_user), db: Session = Depends(get_db)):
    """C.7: upgrade to a newer supported version. The previous version is kept for rollback."""
    _, c, d = _cluster_for_change(db, user, cluster_id, project_id)
    _require_ready(c, ("ready", "upgrade_failed"))
    supported = get_catalogue().kubernetes_versions.supported
    if body.version not in supported:
        perm.deny("invalid_request", f"Version {body.version} is not supported", 422)
    if _version(body.version) <= _version(d.version):
        perm.deny("invalid_request", "Upgrades go to a newer version; use rollback to go back", 422)
    get_clusters().upgrade(d.external_id, body.version)
    before = d.version
    refresh(db, c, d)
    audit(db, user, "cluster.upgrade", c.id, {"before": {"version": before}, "after": {"version": body.version}})
    db.commit()
    return cluster_out(c, d)


@router.post("/clusters/{cluster_id}/rollback")
def rollback_cluster(cluster_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """C.7: return to the version before the last upgrade, or recover a failed upgrade."""
    _, c, d = _cluster_for_change(db, user, cluster_id, project_id)
    _require_ready(c, ("ready", "upgrade_failed"))
    if c.status == "ready" and not d.previous_version:
        perm.deny("invalid_request", "There is no previous version to roll back to", 409)
    get_clusters().rollback(d.external_id)
    before = d.version
    refresh(db, c, d)
    audit(db, user, "cluster.rollback", c.id, {"before": {"version": before}})
    db.commit()
    return cluster_out(c, d)


@router.post("/clusters/{cluster_id}/failover")
def failover_cluster(cluster_id: str, project_id: str, body: FailoverIn, user=Depends(current_user), db: Session = Depends(get_db)):
    """C.12: move the cluster to another region (the old region's resources are removed)."""
    project, c, d = _cluster_for_change(db, user, cluster_id, project_id)
    _require_ready(c, ("ready", "degraded", "unavailable", "upgrade_failed"))
    if body.region == d.region:
        perm.deny("invalid_request", "The cluster is already in that region", 422)
    cat = get_catalogue()
    sku = cat.sku(d.sku_id)
    region, _ = placement.place(db, cat, user.organisation_id, project.id, body.region, sku)
    org = db.get(core.Organisation, user.organisation_id)
    preempt(db, placement.check(db, cat, org, region, c.gpu_type, d.node_count * d.gpus_per_node))
    adapter = get_clusters()
    before = d.region
    adapter.failover(d.external_id, region)
    at = _at(adapter)
    placement.end_allocation(db, org.id, c.id, at)
    placement.allocate(db, org.id, project.id, "cluster", c.id, region, c.gpu_type, d.node_count * d.gpus_per_node,
                       sku.billing_sku, at)
    refresh(db, c, d)
    audit(db, user, "cluster.failover", c.id, {"before": {"region": before}, "after": {"region": region}})
    db.commit()
    return cluster_out(c, d)


@router.delete("/clusters/{cluster_id}")
def delete_cluster(cluster_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    c, d = _get_cluster(db, user, cluster_id, project_id)
    perm.require(db, user, project_id, "create", "k8s" if c.type == "kubernetes" else "slurm")
    if c.status != "deleted":
        adapter = get_clusters()
        adapter.delete(d.external_id)
        placement.end_allocation(db, user.organisation_id, c.id, _at(adapter))
        link = db.get(core.ProjectCluster, (project_id, c.id))
        if link is not None:
            db.delete(link)
        c.status, d.deleted_at = "deleted", datetime.now(timezone.utc)
        audit(db, user, "cluster.delete", c.id)
        db.commit()
    return cluster_out(c, d)


# ------------------------------------------------------------------ GPU instances (C.4, C.8)

def instance_out(i: pm.GpuInstance) -> dict:
    return {"id": i.id, "name": i.name, "sku_id": i.sku_id, "kind": i.kind, "pricing": i.pricing, "gpu_type": i.gpu_type,
            "gpus": i.gpus, "region": i.region, "status": i.status, "created_by": i.created_by,
            "launched_at": _iso(i.launched_at), "released_at": _iso(i.released_at)}


@router.post("/instances", status_code=201)
def launch_instance(project_id: str, body: InstanceIn, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "create", INSTANCE_SERVICE)
    cat = get_catalogue()
    sku = cat.sku(body.sku_id)
    if sku is None or sku.product not in ("gpu_instance", "vm_instance") or sku.status == "retired":
        perm.deny("invalid_request", f"Unknown instance SKU {body.sku_id}", 422)
    region, _ = placement.place(db, cat, user.organisation_id, project.id, body.region, sku)
    org = db.get(core.Organisation, user.organisation_id)
    gpus = sku.gpus_held
    require_project_quota(db, project, gpus, "direct")
    if sku.pricing == "reserved" and placement.reserved_headroom(db, org.id, region, sku.gpu_type) < gpus:
        perm.deny("no_reservation", f"Reserved SKUs need a reservation with free {sku.gpu_type} GPUs in {region}", 409)
    preempt(db, placement.check(db, cat, org, region, sku.gpu_type, gpus,
                                "preemptible" if sku.pricing == "preemptible" else "on_demand"))
    i = pm.GpuInstance(organisation_id=org.id, project_id=project.id, name=body.name, sku_id=sku.id, kind=sku.kind,
                       pricing=sku.pricing, gpu_type=sku.gpu_type, gpus=gpus, region=region, created_by=user.email)
    db.add(i)
    db.flush()
    adapter = get_instances()
    i.external_id = adapter.launch(org.id, project.id, i.id, {"sku": sku.id, "kind": sku.kind, "gpu_type": sku.gpu_type,
                                                              "gpus": sku.gpus, "gpu_fraction": sku.gpu_fraction,
                                                              "region": region, "billing_sku": sku.billing_sku,
                                                              "pricing": sku.pricing})
    i.launched_at = _at(adapter)
    placement.allocate(db, org.id, project.id, "instance", i.id, region, sku.gpu_type, gpus, sku.billing_sku,
                       i.launched_at, preemptible=sku.pricing == "preemptible")
    audit(db, user, "instance.launch", i.id, {"after": {"sku": sku.id, "region": region}})
    db.commit()
    return instance_out(i)


@router.get("/instances")
def list_instances(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", INSTANCE_SERVICE)
    rows = db.scalars(select(pm.GpuInstance).where(pm.GpuInstance.organisation_id == user.organisation_id,
                                                   pm.GpuInstance.project_id == project.id).order_by(pm.GpuInstance.launched_at))
    return {"items": [instance_out(i) for i in rows]}


def _get_instance(db, user, project_id, instance_id) -> pm.GpuInstance:
    i = db.scalar(select(pm.GpuInstance).where(pm.GpuInstance.id == instance_id,
                                               pm.GpuInstance.organisation_id == user.organisation_id,
                                               pm.GpuInstance.project_id == project_id))
    if i is None:
        perm.deny("not_found", "Instance not found", 404)
    return i


@router.get("/instances/{instance_id}")
def get_instance(instance_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    perm.require(db, user, project_id, "read", INSTANCE_SERVICE)
    return instance_out(_get_instance(db, user, project_id, instance_id))


@router.delete("/instances/{instance_id}")
def release_instance(instance_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    perm.require(db, user, project_id, "create", INSTANCE_SERVICE)
    i = _get_instance(db, user, project_id, instance_id)
    if i.status == "running":
        adapter = get_instances()
        adapter.release(i.external_id)
        i.status, i.released_at = "released", _at(adapter)
        placement.end_allocation(db, user.organisation_id, i.id, i.released_at)
        audit(db, user, "instance.release", i.id)
        db.commit()
    return instance_out(i)


# ------------------------------------------------------------------ reservations and quotas (C.3)

def reservation_out(r: pm.Reservation) -> dict:
    return {"id": r.id, "region": r.region, "gpu_type": r.gpu_type, "gpus": r.gpus, "months": r.months,
            "starts_at": _iso(r.starts_at), "ends_at": _iso(r.ends_at), "status": r.status, "created_by": r.created_by}


@router.post("/reservations", status_code=201)
def create_reservation(body: ReservationIn, user=Depends(step_up_org_admin), db: Session = Depends(get_db)):
    """Org admins, with step-up authentication under single sign-on (a reservation commits spend)."""
    cat = get_catalogue()
    region, _ = placement.place(db, cat, user.organisation_id, None, body.region)
    if body.gpu_type not in cat.region(region).pools:
        perm.deny("not_offered_in_region", f"No {body.gpu_type} pool in {region}", 422)
    org = db.get(core.Organisation, user.organisation_id)
    preempt(db, placement.check(db, cat, org, region, body.gpu_type, body.gpus, "reservation"))
    start = datetime.now(timezone.utc)
    if body.start_month:
        y, m = (int(x) for x in body.start_month.split("-"))
        ahead = (y * 12 + m - 1) - (start.year * 12 + start.month - 1)
        if ahead < 0 or ahead > 12:
            perm.deny("invalid_request", "start_month must be this month or one of the next 12", 422)
        if ahead > 0:
            start = datetime(y, m, 1, tzinfo=timezone.utc)
    r = pm.Reservation(organisation_id=org.id, region=region, gpu_type=body.gpu_type, gpus=body.gpus, months=body.months,
                       starts_at=start, ends_at=start + timedelta(days=30 * body.months), created_by=user.email)
    db.add(r)
    db.flush()
    audit(db, user, "reservation.create", r.id, {"after": {"region": region, "gpu_type": body.gpu_type, "gpus": body.gpus,
                                                          "months": body.months, "starts_at": _iso(start)}})
    db.commit()
    return reservation_out(r)


@router.get("/reservations")
def list_reservations(user=Depends(current_user), db: Session = Depends(get_db)):
    perm.require_org_admin(user)
    placement.active_reservations(db, user.organisation_id)      # marks expired ones
    db.commit()
    rows = db.scalars(select(pm.Reservation).where(pm.Reservation.organisation_id == user.organisation_id)
                      .order_by(pm.Reservation.created_at))
    return {"items": [reservation_out(r) for r in rows]}


@router.get("/capacity")
def my_capacity(user=Depends(current_user), db: Session = Depends(get_db)):
    """The tenant's quota and what it holds per region and GPU type. Other tenants' holdings are never shown."""
    perm.require_org_admin(user)
    cat = get_catalogue()
    org = db.get(core.Organisation, user.organisation_id)
    pools = []
    for r in cat.regions:
        for gpu_type in sorted(r.pools):
            h = placement.holdings(db, r.id, gpu_type)[org.id]
            if h.reserved or h.in_use or h.preemptible:
                pools.append({"region": r.id, "gpu_type": gpu_type, "reserved": h.reserved, "in_use": h.in_use,
                              "preemptible": h.preemptible, "held": h.held})
    quotas = {q.gpu_type: q.max_gpus for q in db.scalars(select(pm.TenantQuota).where(pm.TenantQuota.organisation_id == org.id))}
    db.commit()
    return {"gpu_quota_total": org.gpu_quota_total, "quotas_by_gpu_type": quotas,
            "held_total": placement.tenant_held(db, org.id, None), "pools": pools}


# ------------------------------------------------------------------ marketplace (C.11)

@router.get("/marketplace")
def marketplace(user=Depends(current_user)):
    cat = get_catalogue()
    return {"catalogue_version": cat.version,
            "items": [s.model_dump() for s in cat.skus if s.product == "marketplace" and s.status == "active"]}


@router.post("/marketplace/purchases", status_code=201)
def purchase(body: PurchaseIn, user=Depends(current_user), db: Session = Depends(get_db)):
    """Buy a partner blueprint: creates an order and an entitlement, and the subscription in the billing platform."""
    perm.require_org_admin(user)
    cat = get_catalogue()
    sku = cat.sku(body.sku_id)
    if sku is None or sku.product != "marketplace" or sku.status != "active":
        perm.deny("invalid_request", f"Unknown marketplace SKU {body.sku_id}", 422)
    region, _ = placement.place(db, cat, user.organisation_id, None, body.region or sku.regions[0], sku)
    ref = body.order_ref or f"mkt-{secrets.token_hex(6)}"
    existing = db.scalar(select(pm.Order).where(pm.Order.order_ref == ref))
    if existing is not None:
        if existing.organisation_id != user.organisation_id:
            perm.deny("already_exists", "Order reference in use", 409)
        ent = db.scalar(select(pm.MarketplaceEntitlement).where(pm.MarketplaceEntitlement.order_id == existing.id))
        return {"order": order_out(existing), "entitlement": entitlement_out(ent)}
    order = pm.Order(organisation_id=user.organisation_id, order_ref=ref, kind="marketplace", created_by=user.email,
                     detail={"sku_id": sku.id, "partner": sku.partner, "region": region, "list_price": sku.list_price,
                             "catalogue_version": cat.version})
    db.add(order)
    db.flush()
    ent = pm.MarketplaceEntitlement(organisation_id=user.organisation_id, sku_id=sku.id, region=region, order_id=order.id,
                                    created_by=user.email)
    db.add(ent)
    db.flush()
    billing = get_platform_billing()
    from decimal import Decimal
    billing.add_subscription(user.organisation_id, sku.billing_sku, Decimal(sku.list_price), order.id)
    audit(db, user, "marketplace.purchase", order.id, {"after": {"sku": sku.id, "region": region}})
    db.commit()
    return {"order": order_out(order), "entitlement": entitlement_out(ent)}


def order_out(o: pm.Order) -> dict:
    return {"id": o.id, "order_ref": o.order_ref, "kind": o.kind, "status": o.status, "organisation_id": o.organisation_id,
            "detail": o.detail, "created_by": o.created_by, "created_at": _iso(o.created_at)}


def entitlement_out(e: pm.MarketplaceEntitlement) -> dict:
    return {"id": e.id, "sku_id": e.sku_id, "region": e.region, "order_id": e.order_id, "status": e.status,
            "created_at": _iso(e.created_at)}


@router.get("/marketplace/entitlements")
def marketplace_entitlements(user=Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(pm.MarketplaceEntitlement).where(pm.MarketplaceEntitlement.organisation_id == user.organisation_id))
    return {"items": [entitlement_out(e) for e in rows]}


@router.get("/orders")
def my_orders(user=Depends(current_user), db: Session = Depends(get_db)):
    perm.require_org_admin(user)
    rows = db.scalars(select(pm.Order).where(pm.Order.organisation_id == user.organisation_id).order_by(pm.Order.created_at))
    return {"items": [order_out(o) for o in rows]}


# ------------------------------------------------------------------ sovereignty (C.9)

def policy_out(p: pm.SovereigntyPolicy | None) -> dict | None:
    if p is None:
        return None
    return {"scope": "organisation" if p.project_id is None else "project", "project_id": p.project_id,
            "sovereign": p.sovereign, "country": p.country, "control_plane_region": p.control_plane_region,
            "set_by": p.set_by, "set_at": _iso(p.set_at)}


def set_policy(db: Session, org_id: str, project_id: str | None, body: SovereigntyIn, actor: str) -> pm.SovereigntyPolicy:
    cat = get_catalogue()
    cp = body.control_plane_region or next(r.id for r in cat.regions if r.country == placement.SOVEREIGN_COUNTRY
                                           and r.sovereign_eligible and r.status == "active")
    region = cat.region(cp)
    if region is None or region.country != placement.SOVEREIGN_COUNTRY or not region.sovereign_eligible:
        perm.deny("sovereignty_violation", "The control plane of a sovereign tenant must be in an Australian region", 422)
    p = db.scalar(select(pm.SovereigntyPolicy).where(pm.SovereigntyPolicy.organisation_id == org_id,
                                                     pm.SovereigntyPolicy.project_id.is_(None) if project_id is None
                                                     else pm.SovereigntyPolicy.project_id == project_id))
    if p is None:
        p = pm.SovereigntyPolicy(organisation_id=org_id, project_id=project_id, control_plane_region=cp, set_by=actor)
        db.add(p)
    p.sovereign, p.control_plane_region, p.set_by, p.set_at = body.sovereign, cp, actor, datetime.now(timezone.utc)
    return p


@router.get("/sovereignty")
def get_sovereignty(user=Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(pm.SovereigntyPolicy).where(pm.SovereigntyPolicy.organisation_id == user.organisation_id))
    return {"items": [policy_out(p) for p in rows]}


@router.put("/projects/{project_id}/sovereignty")
def set_project_sovereignty(project_id: str, body: SovereigntyIn, user=Depends(current_user), db: Session = Depends(get_db)):
    perm.require_org_admin(user)
    project = perm.get_project(db, user, project_id)
    p = set_policy(db, user.organisation_id, project.id, body, user.email)
    audit(db, user, "sovereignty.set", project.id, {"after": {"sovereign": body.sovereign, "control_plane_region": p.control_plane_region}})
    db.commit()
    return policy_out(p)


def _resources(db: Session, org_id: str) -> list[dict]:
    out = []
    for d in db.scalars(select(pm.PlatformCluster).where(pm.PlatformCluster.organisation_id == org_id,
                                                         pm.PlatformCluster.deleted_at.is_(None))):
        out.append({"kind": "cluster", "id": d.cluster_id, "project_id": d.project_id, "region": d.region,
                    "control_plane_region": d.control_plane_region})
    for i in db.scalars(select(pm.GpuInstance).where(pm.GpuInstance.organisation_id == org_id, pm.GpuInstance.status == "running")):
        out.append({"kind": "instance", "id": i.id, "project_id": i.project_id, "region": i.region, "control_plane_region": i.region})
    for e in db.scalars(select(pm.Enclave).where(pm.Enclave.organisation_id == org_id, pm.Enclave.status == "running")):
        out.append({"kind": "enclave", "id": e.id, "project_id": e.project_id, "region": e.region, "control_plane_region": e.region})
    return out


@router.post("/sovereignty/evidence", status_code=201)
def record_evidence(user=Depends(current_user), db: Session = Depends(get_db)):
    """C.9 assurance evidence: where every running resource's data and control plane are, checked against policy."""
    perm.require_org_admin(user)
    cat = get_catalogue()
    findings = []
    for r in _resources(db, user.organisation_id):
        policy = placement.sovereignty(db, user.organisation_id, r["project_id"])
        countries = {cat.region(r["region"]).country, cat.region(r["control_plane_region"]).country}
        ok = policy is None or countries == {placement.SOVEREIGN_COUNTRY}
        findings.append({**r, "sovereign": policy is not None, "countries": sorted(countries), "compliant": ok})
    org_policy = placement.sovereignty(db, user.organisation_id, None)
    detail = {"catalogue_version": cat.version, "policy": policy_out(org_policy),
              "project_policies": [policy_out(p) for p in db.scalars(select(pm.SovereigntyPolicy).where(
                  pm.SovereigntyPolicy.organisation_id == user.organisation_id, pm.SovereigntyPolicy.project_id.is_not(None)))],
              "resources": findings, "generated_at": datetime.now(timezone.utc).isoformat()}
    ev = pm.AssuranceEvidence(organisation_id=user.organisation_id, status="compliant" if all(f["compliant"] for f in findings)
                              else "non_compliant", detail=detail, created_by=user.email)
    db.add(ev)
    db.flush()
    audit(db, user, "sovereignty.evidence", ev.id, {"status": ev.status})
    db.commit()
    return evidence_out(ev)


def evidence_out(e: pm.AssuranceEvidence) -> dict:
    return {"id": e.id, "kind": e.kind, "status": e.status, "detail": e.detail, "created_by": e.created_by,
            "created_at": _iso(e.created_at)}


@router.get("/sovereignty/evidence")
def list_evidence(user=Depends(current_user), db: Session = Depends(get_db)):
    perm.require_org_admin(user)
    rows = db.scalars(select(pm.AssuranceEvidence).where(pm.AssuranceEvidence.organisation_id == user.organisation_id)
                      .order_by(pm.AssuranceEvidence.created_at))
    return {"items": [evidence_out(e) for e in rows]}


# ------------------------------------------------------------------ confidential AI (C.13)

def _confidential_available() -> None:
    if not config.CONFIDENTIAL_AI_AVAILABLE:
        perm.deny("not_available", "Confidential AI is not available yet: it waits on the partner's general availability", 503)


def enclave_out(e: pm.Enclave) -> dict:
    return {"id": e.id, "name": e.name, "sku_id": e.sku_id, "region": e.region, "status": e.status,
            "created_by": e.created_by, "created_at": _iso(e.created_at), "deleted_at": _iso(e.deleted_at)}


def _get_enclave(db, user, project_id, enclave_id) -> pm.Enclave:
    e = db.scalar(select(pm.Enclave).where(pm.Enclave.id == enclave_id, pm.Enclave.organisation_id == user.organisation_id,
                                           pm.Enclave.project_id == project_id))
    if e is None:
        perm.deny("not_found", "Enclave not found", 404)
    return e


@router.post("/enclaves", status_code=201)
def create_enclave(project_id: str, body: EnclaveIn, user=Depends(current_user), db: Session = Depends(get_db)):
    _confidential_available()
    project = perm.require(db, user, project_id, "create", ENCLAVE_SERVICE)
    cat = get_catalogue()
    sku = cat.sku(body.sku_id)
    if sku is None or sku.product != "confidential_ai":
        perm.deny("invalid_request", f"Unknown enclave SKU {body.sku_id}", 422)
    region, _ = placement.place(db, cat, user.organisation_id, project.id, body.region, sku)
    require_project_quota(db, project, 1, "direct")
    org = db.get(core.Organisation, user.organisation_id)
    preempt(db, placement.check(db, cat, org, region, sku.gpu_type, 1))
    e = pm.Enclave(organisation_id=org.id, project_id=project.id, name=body.name, sku_id=sku.id, region=region,
                   created_by=user.email)
    db.add(e)
    db.flush()
    adapter = get_enclaves()
    e.external_id = adapter.create(org.id, project.id, e.id, region)
    placement.allocate(db, org.id, project.id, "enclave", e.id, region, sku.gpu_type, 1, sku.billing_sku, _at(adapter))
    audit(db, user, "enclave.create", e.id, {"after": {"region": region}})
    db.commit()
    return enclave_out(e)


@router.get("/enclaves")
def list_enclaves(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    _confidential_available()
    project = perm.require(db, user, project_id, "read", ENCLAVE_SERVICE)
    rows = db.scalars(select(pm.Enclave).where(pm.Enclave.organisation_id == user.organisation_id, pm.Enclave.project_id == project.id))
    return {"items": [enclave_out(e) for e in rows]}


@router.get("/enclaves/{enclave_id}/attestation")
def attestation(enclave_id: str, project_id: str, nonce: str = Query(min_length=8, max_length=128),
                user=Depends(current_user), db: Session = Depends(get_db)):
    """Attestation evidence for the enclave, bound to the caller's nonce. Not stored."""
    _confidential_available()
    perm.require(db, user, project_id, "read", ENCLAVE_SERVICE)
    e = _get_enclave(db, user, project_id, enclave_id)
    if e.status != "running":
        perm.deny("not_found", "Enclave not found", 404)
    return {"enclave_id": e.id, "evidence": get_enclaves().attest(e.external_id, nonce)}


@router.delete("/enclaves/{enclave_id}")
def delete_enclave(enclave_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    _confidential_available()
    perm.require(db, user, project_id, "create", ENCLAVE_SERVICE)
    e = _get_enclave(db, user, project_id, enclave_id)
    if e.status == "running":
        adapter = get_enclaves()
        adapter.delete(e.external_id)
        placement.end_allocation(db, user.organisation_id, e.id, _at(adapter))
        e.status, e.deleted_at = "deleted", datetime.now(timezone.utc)
        audit(db, user, "enclave.delete", e.id)
        db.commit()
    return enclave_out(e)


# ------------------------------------------------------------------ billing views (C.6, E8, E9)

def _period(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    start = start if start.tzinfo else start.replace(tzinfo=timezone.utc)
    end = end if end.tzinfo else end.replace(tzinfo=timezone.utc)
    if start >= end or end - start > timedelta(days=62):
        perm.deny("invalid_request", "The period must be positive and at most 62 days", 422)
    return start, end


@router.get("/billing/shadow-invoice")
def shadow_invoice(start: datetime = Query(alias="from"), end: datetime = Query(alias="to"),
                   user=Depends(step_up_org_admin), db: Session = Depends(get_db)):
    start, end = _period(start, end)
    return reconciliation.shadow_invoice(db, user.organisation_id, start, end)


@router.get("/billing/invoice-check")
def invoice_check(start: datetime = Query(alias="from"), end: datetime = Query(alias="to"),
                  user=Depends(step_up_org_admin), db: Session = Depends(get_db)):
    """E9: the usage view against the billing platform's invoice for the same period."""
    start, end = _period(start, end)
    org = db.get(core.Organisation, user.organisation_id)
    return reconciliation.invoice_check(db, get_platform_billing(), org, start, end)


@router.get("/billing/reconciliation")
def my_reconciliation(user=Depends(current_user), db: Session = Depends(get_db)):
    perm.require_org_admin(user)
    rows = db.scalars(select(pm.ReconciliationRun).where(pm.ReconciliationRun.organisation_id == user.organisation_id)
                      .order_by(pm.ReconciliationRun.period_start))
    return {"items": [reconciliation.run_out(r) for r in rows]}


@router.get("/billing/invoices")
def my_invoices(user=Depends(step_up_org_admin)):
    """Invoices from the billing platform. Step-up authentication under single sign-on."""
    return {"items": get_platform_billing().invoices(user.organisation_id)}
