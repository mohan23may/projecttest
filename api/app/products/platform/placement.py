"""Placement, quotas, reservations and the allocation record (C.3, C.9, C.12).

Capacity model. Each region has a pool of sellable GPUs per GPU type (catalogue `regions[].pools`). A tenant holds
`max(reserved, in use)` GPUs of a pool: a reservation holds capacity whether it is used or not, and use beyond the
reservation holds more. Preemptible instances run on what nobody holds and are preempted (newest first) when a
reservation or an on-demand launch needs the room.

Quota. A tenant's quota for a GPU type is its `platform_tenant_quotas` row, or else the organisation's
`gpu_quota_total` across all types. A request that would take the tenant's holding over its quota is refused
(`quota_exceeded`); one that does not fit the pool is refused (`capacity_unavailable`).

Sovereignty (C.9). An organisation or project flagged sovereign may place resources only in regions in Australia
marked `sovereign_eligible`, and its control plane is pinned to the policy's Australian region.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import models as core, permissions as perm
from . import models as pm
from .catalogue import Catalogue, Sku

SOVEREIGN_COUNTRY = "AU"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _utc(t: datetime) -> datetime:
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


# ------------------------------------------------------------ sovereignty and regions

def sovereignty(db: Session, org_id: str, project_id: str | None) -> pm.SovereigntyPolicy | None:
    """The policy that applies: the organisation's, else the project's."""
    rows = list(db.scalars(select(pm.SovereigntyPolicy).where(pm.SovereigntyPolicy.organisation_id == org_id,
                                                              pm.SovereigntyPolicy.sovereign.is_(True))))
    org_wide = next((r for r in rows if r.project_id is None), None)
    if org_wide is not None:
        return org_wide
    return next((r for r in rows if project_id is not None and r.project_id == project_id), None)


def place(db: Session, cat: Catalogue, org_id: str, project_id: str | None, region_id: str | None,
          sku: Sku | None = None) -> tuple[str, str]:
    """Check a placement and return (region, control plane region). Refuses unknown or retired regions, regions the
    SKU is not offered in, and any region outside Australia for a sovereign tenant or project."""
    region_id = region_id or cat.default_region
    region = cat.region(region_id)
    if region is None or region.status == "retired":
        perm.deny("invalid_request", f"Unknown region {region_id}", 422)
    if sku is not None and region_id not in sku.regions:
        perm.deny("not_offered_in_region", f"{sku.id} is not offered in {region_id}", 422)
    policy = sovereignty(db, org_id, project_id)
    if policy is not None:
        if region.country != SOVEREIGN_COUNTRY or not region.sovereign_eligible:
            perm.deny("sovereignty_violation",
                      f"Sovereign workloads must stay in Australian regions; {region_id} is in {region.country}")
        return region_id, policy.control_plane_region
    return region_id, region_id


# ------------------------------------------------------------ allocation record

def allocate(db: Session, org_id: str, project_id: str, kind: str, resource_id: str, region: str, gpu_type: str,
             gpus: float, billing_sku: str, at: datetime, preemptible: bool = False) -> pm.Allocation:
    a = pm.Allocation(organisation_id=org_id, project_id=project_id, resource_kind=kind, resource_id=resource_id,
                      region=region, gpu_type=gpu_type, gpus=gpus, billing_sku=billing_sku, started_at=at,
                      preemptible=preemptible)
    db.add(a)
    return a


def end_allocation(db: Session, org_id: str, resource_id: str, at: datetime) -> None:
    for a in db.scalars(select(pm.Allocation).where(pm.Allocation.organisation_id == org_id,
                                                    pm.Allocation.resource_id == resource_id,
                                                    pm.Allocation.ended_at.is_(None))):
        a.ended_at = at


# ------------------------------------------------------------ capacity

@dataclass
class Holding:
    reserved: float = 0
    in_use: float = 0            # not preemptible
    preemptible: float = 0

    @property
    def held(self) -> float:
        return max(self.reserved, self.in_use)


def active_reservations(db: Session, org_id: str | None = None):
    now = utcnow()
    q = select(pm.Reservation).where(pm.Reservation.status == "active")
    if org_id:
        q = q.where(pm.Reservation.organisation_id == org_id)
    out = []
    for r in db.scalars(q):
        if _utc(r.ends_at) <= now:
            r.status = "expired"
            continue
        if _utc(r.starts_at) <= now:
            out.append(r)
    return out


def holdings(db: Session, region: str, gpu_type: str) -> dict[str, Holding]:
    """Every tenant's holding of one pool. Pool accounting crosses tenants on purpose; nothing here is returned to
    a customer except their own row."""
    h: dict[str, Holding] = defaultdict(Holding)
    for r in active_reservations(db):
        if r.region == region and r.gpu_type == gpu_type:
            h[r.organisation_id].reserved += r.gpus
    for a in db.scalars(select(pm.Allocation).where(pm.Allocation.ended_at.is_(None), pm.Allocation.region == region,
                                                    pm.Allocation.gpu_type == gpu_type)):
        if a.preemptible:
            h[a.organisation_id].preemptible += a.gpus
        else:
            h[a.organisation_id].in_use += a.gpus
    return h


def tenant_quota(db: Session, org: core.Organisation, gpu_type: str) -> tuple[int, str]:
    """(limit, scope): the per-type quota row, or the organisation total across types."""
    row = db.get(pm.TenantQuota, (org.id, gpu_type))
    return (row.max_gpus, gpu_type) if row else (org.gpu_quota_total, "all")


def tenant_held(db: Session, org_id: str, gpu_type: str | None) -> float:
    """What a tenant holds across all regions, for one GPU type or all of them."""
    pools: dict[tuple[str, str], Holding] = defaultdict(Holding)
    for r in active_reservations(db, org_id):
        if gpu_type is None or r.gpu_type == gpu_type:
            pools[(r.region, r.gpu_type)].reserved += r.gpus
    for a in db.scalars(select(pm.Allocation).where(pm.Allocation.organisation_id == org_id, pm.Allocation.ended_at.is_(None))):
        if gpu_type is None or a.gpu_type == gpu_type:
            pools[(a.region, a.gpu_type)].in_use += a.gpus     # preemptible use counts against quota too
    return sum(p.held for p in pools.values())


def check(db: Session, cat: Catalogue, org: core.Organisation, region: str, gpu_type: str, gpus: float,
          kind: str = "on_demand") -> list[pm.Allocation]:
    """Check a request against quota and the pool. `kind` is on_demand, reservation or preemptible.
    Returns the preemptible allocations that must be preempted to make room (the caller preempts them)."""
    limit, scope = tenant_quota(db, org, gpu_type)
    if tenant_held(db, org.id, None if scope == "all" else gpu_type) + _quota_delta(db, org.id, region, gpu_type, gpus, kind) > limit:
        perm.deny("quota_exceeded", f"{gpus:g} {gpu_type} GPUs would exceed the tenant quota of {limit}")
    pool = cat.region(region).pools.get(gpu_type, 0)
    h = holdings(db, region, gpu_type)
    mine = h[org.id]
    held_total = sum(x.held for x in h.values())
    preemptible_total = sum(x.preemptible for x in h.values())
    if kind == "preemptible":
        if held_total + preemptible_total + gpus > pool:
            perm.deny("capacity_unavailable", f"No spare {gpu_type} capacity in {region} for preemptible instances", 409)
        return []
    after = Holding(mine.reserved + (gpus if kind == "reservation" else 0),
                    mine.in_use + (gpus if kind == "on_demand" else 0))
    delta = after.held - mine.held
    if held_total + delta > pool:
        perm.deny("capacity_unavailable", f"{gpu_type} capacity in {region} is fully held", 409)
    overflow = held_total + delta + preemptible_total - pool
    victims = []
    if overflow > 0:
        rows = list(db.scalars(select(pm.Allocation).where(
            pm.Allocation.ended_at.is_(None), pm.Allocation.preemptible.is_(True), pm.Allocation.region == region,
            pm.Allocation.gpu_type == gpu_type).order_by(pm.Allocation.started_at.desc())))
        for a in rows:
            if overflow <= 0:
                break
            victims.append(a)
            overflow -= a.gpus
    return victims


def _quota_delta(db, org_id, region, gpu_type, gpus, kind) -> float:
    """How much the tenant's holding grows. Use inside an existing reservation grows nothing."""
    if kind == "preemptible":
        return gpus
    h = holdings(db, region, gpu_type)[org_id]
    in_use = h.in_use + h.preemptible
    if kind == "reservation":
        return max(h.reserved + gpus, in_use) - max(h.reserved, in_use)
    return max(h.reserved, in_use + gpus) - max(h.reserved, in_use)


def reserved_headroom(db: Session, org_id: str, region: str, gpu_type: str) -> float:
    h = holdings(db, region, gpu_type)[org_id]
    return h.reserved - h.in_use
