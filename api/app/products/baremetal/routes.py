"""Bare-metal routes (programme section 9). Order, list and release are in app/routers/bare_metal.py.

Customer routes are scoped by `project_id` and checked with `perm.require(..., SERVICE)`; every query filters on the
caller's organisation. Operator routes sit under /v1/internal/bare-metal behind the operator key, like
app/routers/internal.py: the fleet (inventory, lifecycle, break-fix intake, migration) belongs to the platform.
"""
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import config, models as core, permissions as perm
from ...auth import current_user, operator
from ...db import get_db
from ...routers.common import MAX_LIMIT, audit, page
from . import service as bm, signing
from .adapters.inventory import SERVER_TYPES, Device
from .models import Acceptance, BurnInResult, Host, HostEvent, MigrationWindow, OsImage, SanitisationReport, TenantNetwork, Ticket
from .statemachine import STATES, IllegalTransition
from .views import (acceptance_out, allocation_out, host_out, image_out, network_out, sanitisation_out, tenant_host_out,
                    ticket_out, _iso)

SERVICE = "bare_metal"
customer = APIRouter(prefix="/v1/bare-metal")
internal = APIRouter(prefix="/v1/internal/bare-metal", dependencies=[Depends(operator)])
SHA256 = "^[a-f0-9]{64}$"


class _Raise:
    """Turn service errors into the API's error shape."""

    def __enter__(self):
        return self

    def __exit__(self, kind, exc, tb):
        if isinstance(exc, bm.BareMetalError):
            perm.deny(exc.code, exc.message, exc.status)
        if isinstance(exc, IllegalTransition):
            perm.deny("illegal_transition", str(exc), 409)
        return False


def _alloc(db: Session, user: core.User, project: core.Project, allocation_id: str) -> core.BareMetalAllocation:
    a = db.scalar(select(core.BareMetalAllocation).where(
        core.BareMetalAllocation.id == allocation_id, core.BareMetalAllocation.organisation_id == user.organisation_id,
        core.BareMetalAllocation.project_id == project.id))
    if a is None:
        perm.deny("not_found", "Allocation not found", 404)
    return a


def _live(a: core.BareMetalAllocation) -> None:
    if a.status != "allocated":
        perm.deny("invalid_state", "Allocation is released", 409)
    if a.provisioning == "manual":
        perm.deny("manual_allocation", "This allocation is provisioned manually until its migration window (B.10)", 409)


# ------------------------------------------------------------------------------------------------ customer routes

class ImageIn(BaseModel):
    name: str = Field(min_length=2, max_length=63, pattern="^[a-z0-9][a-z0-9.-]*$")
    os: str = Field(min_length=2, max_length=63)
    url: str = Field(min_length=8, max_length=500, pattern="^(https|oci)://")
    checksum_sha256: str = Field(pattern=SHA256)
    supported_server_types: list[str] = Field(min_length=1)


class HostActionIn(BaseModel):
    host_id: str | None = None          # one host, or every host of the allocation


class ReimageIn(HostActionIn):
    image_id: str


@customer.get("/signing-key")
def signing_key(user=Depends(current_user)):
    """Public key that signs acceptance and sanitisation reports (B.5, B.6)."""
    return {"algorithm": "Ed25519", "key_id": signing.key_id(), "public_key_pem": signing.public_pem(),
            "key_history": signing.key_history()}


@customer.get("/images")
def list_images(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """Platform images (hardened, scanned in the pipeline) and this organisation's own images (B.4)."""
    perm.require(db, user, project_id, "read", SERVICE)
    bm.ensure_images(db)
    db.commit()
    q = select(OsImage).where((OsImage.organisation_id.is_(None)) | (OsImage.organisation_id == user.organisation_id))
    return {"items": [image_out(i) for i in db.scalars(q.order_by(OsImage.kind.desc(), OsImage.name))]}


@customer.post("/images", status_code=201)
def add_image(project_id: str, body: ImageIn, user=Depends(current_user), db: Session = Depends(get_db)):
    """Customer image option: registered with its checksum, usable once it passes the same scan as platform images."""
    perm.require(db, user, project_id, "create", SERVICE)
    unknown = set(body.supported_server_types) - set(SERVER_TYPES.values())
    if unknown:
        perm.deny("invalid_request", f"Unknown server types: {sorted(unknown)}", 422)
    img = OsImage(organisation_id=user.organisation_id, name=body.name, os=body.os, kind="customer", hardened=False,
                  scan_status="pending", supported_server_types=body.supported_server_types, url=body.url,
                  checksum_sha256=body.checksum_sha256, created_by=user.email)
    db.add(img)
    db.flush()
    audit(db, user, "bare_metal.image.create", img.id, {"after": {"name": img.name, "checksum_sha256": img.checksum_sha256}})
    db.commit()
    return image_out(img)


@customer.post("/images/{image_id}/scan")
def scan_image(image_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    perm.require(db, user, project_id, "create", SERVICE)
    img = db.scalar(select(OsImage).where(OsImage.id == image_id, OsImage.organisation_id == user.organisation_id))
    if img is None:
        perm.deny("not_found", "Image not found", 404)
    bm.scan_image(db, img)
    audit(db, user, "bare_metal.image.scan", img.id, {"after": {"scan_status": img.scan_status}})
    db.commit()
    return image_out(img)


@customer.get("/network")
def tenant_network(project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """This organisation's overlay (B.3). Made at the first order; null before."""
    perm.require(db, user, project_id, "read", SERVICE)
    n = db.scalar(select(TenantNetwork).where(TenantNetwork.organisation_id == user.organisation_id))
    return {"network": network_out(n) if n else None}


@customer.get("/tickets")
def tickets(project_id: str, limit: int = Query(default=50, ge=1, le=MAX_LIMIT), cursor: str | None = None,
            user=Depends(current_user), db: Session = Depends(get_db)):
    """Break-fix tickets for this project's allocations (B.9)."""
    project = perm.require(db, user, project_id, "read", SERVICE)
    ids = select(core.BareMetalAllocation.id).where(core.BareMetalAllocation.organisation_id == user.organisation_id,
                                                   core.BareMetalAllocation.project_id == project.id)
    q = select(Ticket).where(Ticket.organisation_id == user.organisation_id, Ticket.allocation_id.in_(ids))
    return page(db, q.order_by(Ticket.created_at.desc(), Ticket.id), limit, cursor, ticket_out)


def _report(db: Session, user: core.User, project: core.Project, report_id: str) -> Acceptance:
    r = db.scalar(select(Acceptance).where(Acceptance.id == report_id, Acceptance.organisation_id == user.organisation_id,
                                           Acceptance.project_id == project.id))
    if r is None:
        perm.deny("not_found", "Report not found", 404)
    return r


@customer.get("/acceptance-reports/{report_id}")
def acceptance_report(report_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    return acceptance_out(_report(db, user, project, report_id))


@customer.get("/acceptance-reports/{report_id}/verify")
def verify_acceptance(report_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """Checks the stored signature over the stored payload with the platform key (B.5)."""
    project = perm.require(db, user, project_id, "read", SERVICE)
    r = _report(db, user, project, report_id)
    if r.signature is None:
        return {"valid": False, "reason": "not_signed_yet", "status": r.status}
    return {"valid": signing.verify_with(r.key_id, r.payload, r.signature), "key_id": r.key_id,
            "accepted_at": _iso(r.accepted_at), "key_history": signing.key_history()}


def _sanitisation(db: Session, user: core.User, project: core.Project, report_id: str) -> SanitisationReport:
    ids = select(core.BareMetalAllocation.id).where(core.BareMetalAllocation.organisation_id == user.organisation_id,
                                                   core.BareMetalAllocation.project_id == project.id)
    r = db.scalar(select(SanitisationReport).where(SanitisationReport.id == report_id,
                                                   SanitisationReport.organisation_id == user.organisation_id,
                                                   SanitisationReport.allocation_id.in_(ids)))
    if r is None:
        perm.deny("not_found", "Report not found", 404)
    return r


@customer.get("/sanitisation-reports/{report_id}")
def sanitisation_report(report_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    return sanitisation_out(_sanitisation(db, user, project, report_id))


@customer.get("/sanitisation-reports/{report_id}/verify")
def verify_sanitisation(report_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    r = _sanitisation(db, user, project, report_id)
    return {"valid": signing.verify_with(r.key_id, r.payload, r.signature), "key_id": r.key_id,
            "key_history": signing.key_history()}


@customer.get("/{allocation_id}")
def allocation(allocation_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    a = _alloc(db, user, project, allocation_id)
    report = bm.acceptance_for(db, a)
    sans = db.scalars(select(SanitisationReport).where(SanitisationReport.organisation_id == user.organisation_id,
                                                      SanitisationReport.allocation_id == a.id).order_by(SanitisationReport.created_at))
    return {**allocation_out(a), "hosts": [tenant_host_out(h) for h in bm.hosts_of(db, a)],
            "acceptance_report_id": report.id if report else None,
            "sanitisation_report_ids": [r.id for r in sans]}


@customer.post("/{allocation_id}/accept")
def accept(allocation_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    """Contract customers accept each allocation; billing starts at this moment (B.5, SPEC.md 17.5)."""
    project = perm.require(db, user, project_id, "manage", SERVICE)
    a = _alloc(db, user, project, allocation_id)
    _live(a)
    with _Raise():
        r = bm.accept(db, a, user.email)
    audit(db, user, "bare_metal.accept", a.id, {"after": {"accepted_at": r.accepted_at.isoformat(), "report_id": r.id}})
    db.commit()
    return acceptance_out(r)


@customer.post("/{allocation_id}/reboot")
def reboot(allocation_id: str, project_id: str, body: HostActionIn | None = None, user=Depends(current_user),
           db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    a = _alloc(db, user, project, allocation_id)
    _live(a)
    with _Raise():
        hosts = bm.reboot(db, a, (body or HostActionIn()).host_id)
    audit(db, user, "bare_metal.reboot", a.id, {"hosts": [h.id for h in hosts]})
    db.commit()
    return {"hosts": [tenant_host_out(h) for h in hosts]}


@customer.post("/{allocation_id}/reimage")
def reimage(allocation_id: str, project_id: str, body: ReimageIn, user=Depends(current_user), db: Session = Depends(get_db)):
    """Reinstall from a scanned image; unscanned or failed images are refused (B.4)."""
    project = perm.require(db, user, project_id, "create", SERVICE)
    a = _alloc(db, user, project, allocation_id)
    _live(a)
    with _Raise():
        hosts = bm.reimage(db, a, body.image_id, body.host_id)
    audit(db, user, "bare_metal.reimage", a.id, {"image_id": body.image_id, "hosts": [h.id for h in hosts]})
    db.commit()
    return {"hosts": [tenant_host_out(h) for h in hosts]}


# ------------------------------------------------------------------------------------------------ operator routes

def _op(db: Session, org_id: str | None, action: str, target: str, detail: dict | None = None) -> None:
    bm.audit(db, org_id, "operator", action, target, detail)


def _host(db: Session, host_id: str) -> Host:
    h = db.get(Host, host_id)
    if h is None:
        perm.deny("not_found", "Host not found", 404)
    return h


class DeviceIn(BaseModel):
    name: str = Field(min_length=1, max_length=63)
    serial: str = Field(min_length=1, max_length=63)
    site: str = ""
    rack: str = ""
    bmc_address: str = ""
    gpu_type: str = Field(pattern="^(H200|H100|B200)$")
    gpu_count: int = Field(default=8, ge=1, le=16)
    server_type: str = ""

    def device(self) -> Device:
        return Device(inventory_id="", name=self.name, serial=self.serial, site=self.site, rack=self.rack,
                      bmc_address=self.bmc_address, gpu_type=self.gpu_type, gpu_count=self.gpu_count,
                      server_type=self.server_type or SERVER_TYPES[self.gpu_type])


class HostsIn(BaseModel):
    hosts: list[DeviceIn] = Field(min_length=1, max_length=500)


class TransitionIn(BaseModel):
    to: str
    reason: str = Field(min_length=3, max_length=200)


class IsolationIn(BaseModel):
    organisation_ids: list[str] = Field(min_length=2)


class HealthEventIn(BaseModel):
    host_id: str | None = None
    serial: str | None = None
    source: str = Field(default="dcgm", pattern="^(dcgm|bmc)$")
    code: str = Field(min_length=3, max_length=40)        # XID_79, ECC_DBE, NODE_DOWN, ...
    gpu_index: int | None = None


class HealthEventsIn(BaseModel):
    events: list[HealthEventIn] = Field(min_length=1, max_length=1000)


class LegacyIn(BaseModel):
    organisation_id: str
    project_id: str
    name: str = Field(min_length=2, max_length=63, pattern="^[a-z0-9][a-z0-9-]*$")
    hosts: list[DeviceIn] = Field(min_length=1, max_length=500)


class MigrationIn(BaseModel):
    allocation_id: str
    starts_at: datetime
    ends_at: datetime


class PlatformImageIn(ImageIn):
    hardened: bool = True


@internal.get("/hosts")
def list_hosts(state: str | None = None, gpu_type: str | None = None, limit: int = Query(default=100, ge=1, le=MAX_LIMIT),
               cursor: str | None = None, db: Session = Depends(get_db)):
    q = select(Host)
    if state:
        q = q.where(Host.state == state)
    if gpu_type:
        q = q.where(Host.gpu_type == gpu_type)
    return page(db, q.order_by(Host.name, Host.id), limit, cursor, host_out)


@internal.get("/hosts/{host_id}")
def get_host(host_id: str, db: Session = Depends(get_db)):
    h = _host(db, host_id)
    events = db.scalars(select(HostEvent).where(HostEvent.host_id == h.id).order_by(HostEvent.seq))
    runs = db.scalars(select(BurnInResult).where(BurnInResult.host_id == h.id).order_by(BurnInResult.at))
    return {**host_out(h), "location": _location(db, h.id),
            "events": [{"from": e.from_state, "to": e.to_state, "reason": e.reason, "at": _iso(e.at)} for e in events],
            "burn_in": [{"suite": r.suite, "passed": r.passed, "checks": r.checks, "at": _iso(r.at)} for r in runs]}


def _location(db: Session, host_id: str) -> dict | None:
    """Site, room, rack and U position from DCIM (docs/FLEET.md); None until the host is in the DCIM layout."""
    from ..fleet import facility
    loc = facility.host_location(db, host_id)
    if loc is None and config.DCIM_ADAPTER == "mock":
        facility.ensure(db)                     # the mock layout places new inventory hosts on read
        db.commit()
        loc = facility.host_location(db, host_id)
    return loc


@internal.post("/hosts/import", status_code=201)
def import_hosts(body: HostsIn, db: Session = Depends(get_db)):
    """Hosts not (yet) in NetBox: entered as discovered and onboarded like any other."""
    out = bm.upsert_devices(db, [d.device() for d in body.hosts], "import")
    _op(db, None, "bare_metal.hosts.import", "hosts", out)
    db.commit()
    return out


@internal.post("/inventory/sync")
def sync_inventory(db: Session = Depends(get_db)):
    out = bm.sync_inventory(db)
    _op(db, None, "bare_metal.inventory.sync", "inventory", out)
    db.commit()
    return out


@internal.get("/inventory/coverage")
def inventory_coverage(db: Session = Depends(get_db)):
    return bm.inventory_coverage(db)


@internal.post("/reconcile")
def reconcile(db: Session = Depends(get_db)):
    """One lifecycle pass: sync the inventory and move every new host to tenant_ready with no manual step (B.2)."""
    out = bm.reconcile_fleet(db)
    _op(db, None, "bare_metal.reconcile", "fleet", out)
    db.commit()
    return out


@internal.post("/hosts/{host_id}/transition")
def transition(host_id: str, body: TransitionIn, db: Session = Depends(get_db)):
    """Manual moves (maintenance, repair). The state machine refuses anything it does not allow."""
    h = _host(db, host_id)
    if body.to not in STATES:
        perm.deny("invalid_request", f"Unknown state {body.to}", 422)
    if body.to == "allocated" or h.state == "allocated":
        perm.deny("illegal_transition", "Allocation and release go through the customer flow or break-fix", 409)
    before = h.state
    with _Raise():
        bm.move(db, h, body.to, f"operator: {body.reason}")
    _op(db, None, "bare_metal.host.transition", h.id, {"before": before, "after": h.state})
    db.commit()
    return host_out(h)


@internal.post("/hosts/{host_id}/onboard")
def onboard(host_id: str, db: Session = Depends(get_db)):
    h = _host(db, host_id)
    with _Raise():
        bm.onboard(db, h)
    _op(db, None, "bare_metal.host.onboard", h.id, {"after": h.state})
    db.commit()
    return host_out(h)


@internal.post("/isolation-check")
def isolation_check(body: IsolationIn, db: Session = Depends(get_db)):
    """E13: a network test between bare-metal tenants that must fail as designed."""
    return bm.isolation_check(db, body.organisation_ids)


@internal.post("/images", status_code=201)
def add_platform_image(body: PlatformImageIn, db: Session = Depends(get_db)):
    """A platform image published by the build pipeline; usable once scanned."""
    img = OsImage(organisation_id=None, name=body.name, os=body.os, kind="platform", hardened=body.hardened,
                  scan_status="pending", supported_server_types=body.supported_server_types, url=body.url,
                  checksum_sha256=body.checksum_sha256, created_by="pipeline")
    db.add(img)
    db.flush()
    bm.scan_image(db, img)
    _op(db, None, "bare_metal.image.publish", img.id, {"scan_status": img.scan_status})
    db.commit()
    return image_out(img)


@internal.post("/health-events")
def health_events(body: HealthEventsIn, db: Session = Depends(get_db)):
    """DCGM and management-controller health events (B.9). Fatal codes drain and replace the host."""
    with _Raise():
        out = bm.ingest_health(db, [e.model_dump() for e in body.events])
    db.commit()
    return {"results": out}


@internal.get("/tickets")
def all_tickets(status: str | None = None, db: Session = Depends(get_db)):
    q = select(Ticket)
    if status:
        q = q.where(Ticket.status == status)
    return {"items": [{**ticket_out(t), "organisation_id": t.organisation_id} for t in db.scalars(q.order_by(Ticket.created_at))]}


@internal.post("/legacy", status_code=201)
def import_legacy(body: LegacyIn, db: Session = Depends(get_db)):
    """Record a manually provisioned contract allocation (B.10)."""
    org = db.get(core.Organisation, body.organisation_id)
    project = db.get(core.Project, body.project_id)
    if org is None or project is None or project.organisation_id != org.id:
        perm.deny("not_found", "Organisation or project not found", 404)
    with _Raise():
        a = bm.import_legacy(db, org, project, body.name, [d.device() for d in body.hosts])
    _op(db, org.id, "bare_metal.legacy.import", a.id, {"hosts": len(body.hosts)})
    db.commit()
    return allocation_out(a)


@internal.post("/migrations", status_code=201)
def plan_migration(body: MigrationIn, db: Session = Depends(get_db)):
    a = db.get(core.BareMetalAllocation, body.allocation_id)
    if a is None:
        perm.deny("not_found", "Allocation not found", 404)
    if a.provisioning != "manual":
        perm.deny("invalid_state", "Only manually provisioned allocations are migrated", 409)
    if body.ends_at <= body.starts_at:
        perm.deny("invalid_request", "The window must end after it starts", 422)
    w = MigrationWindow(organisation_id=a.organisation_id, allocation_id=a.id, starts_at=body.starts_at, ends_at=body.ends_at)
    db.add(w)
    db.flush()
    _op(db, a.organisation_id, "bare_metal.migration.plan", w.id, {"allocation_id": a.id})
    db.commit()
    return {"id": w.id, "allocation_id": a.id, "status": w.status, "starts_at": _iso(w.starts_at), "ends_at": _iso(w.ends_at)}


@internal.post("/migrations/{window_id}/run")
def run_migration(window_id: str, db: Session = Depends(get_db)):
    w = db.get(MigrationWindow, window_id)
    if w is None:
        perm.deny("not_found", "Migration window not found", 404)
    with _Raise():
        bm.run_migration(db, w)
    _op(db, w.organisation_id, "bare_metal.migration.run", w.id, {"status": w.status})
    db.commit()
    return {"id": w.id, "status": w.status, "detail": w.detail}


@internal.get("/migrations/report")
def migration_report(db: Session = Depends(get_db)):
    """B.10 "done when": no manually provisioned production hosts remain."""
    return bm.migration_report(db)


@internal.get("/usage-reconciliation")
def usage_reconciliation(organisation_id: str, start: datetime = Query(alias="from"), end: datetime = Query(alias="to"),
                         db: Session = Depends(get_db)):
    """B.8: ledger node-seconds against allocation records, per allocation."""
    return {"items": bm.usage_reconciliation(db, organisation_id, bm.utc(start), bm.utc(end))}
