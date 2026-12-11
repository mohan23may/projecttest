"""Bare metal as a service: the automated path from inventory to tenant and back (programme section 9).

Routers call these functions; these functions call only adapters. Times come from the orchestration adapter's clock so
that acceptance, metering and tests agree on one clock.
"""
import logging
import time
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ... import models as core
from ...adapters.orchestration import get_orchestration
from . import signing
from .adapters.inventory import Device, get_inventory
from .adapters.lifecycle import FIRMWARE_BASELINE, get_lifecycle
from .adapters.network import get_network
from .adapters.validation import get_attestation, get_scanner, get_validation
from .models import (Acceptance, Assignment, BurnInResult, HealthEvent, Host, MigrationWindow, OsImage,
                     SanitisationReport, Ticket, TenantNetwork)
from .statemachine import IllegalTransition, transition

log = logging.getLogger("baremetal")
PLATFORM = "platform"      # audit organisation for fleet-wide operator actions


class BareMetalError(Exception):
    def __init__(self, code: str, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def now_ts() -> float:
    return getattr(get_orchestration(), "clock", time.time)()


def now() -> datetime:
    return datetime.fromtimestamp(now_ts(), timezone.utc)


def utc(t: datetime | None) -> datetime | None:
    return None if t is None else (t if t.tzinfo else t.replace(tzinfo=timezone.utc))


def audit(db: Session, org_id: str | None, actor: str, action: str, target: str, detail: dict | None = None) -> None:
    db.add(core.AuditLog(organisation_id=org_id or PLATFORM, actor=actor, action=action, target=target, detail=detail))


def move(db: Session, host: Host, to: str, reason: str) -> None:
    """A lifecycle transition, written back to the inventory so NetBox shows the same state (B.1, B.2)."""
    transition(db, host, to, reason, now())
    if host.inventory_id and host.source != "legacy":
        try:
            get_inventory().set_lifecycle_state(host.inventory_id, to)
        except Exception:   # the inventory is told again on the next sync; the lifecycle does not wait for it
            log.warning("could not write lifecycle state of %s to the inventory", host.serial)


# ---------------------------------------------------------------- B.1 inventory

def upsert_devices(db: Session, devices: list[Device], source: str) -> dict:
    created = updated = 0
    for d in devices:
        if not d.serial or not d.gpu_type:
            continue
        h = db.scalar(select(Host).where(Host.serial == d.serial))
        if h is None:
            h = Host(serial=d.serial, state="discovered", source=source, state_changed_at=now(), created_at=now())
            db.add(h)
            created += 1
        else:
            updated += 1
        h.name, h.site, h.rack, h.bmc_address = d.name, d.site, d.rack, d.bmc_address
        h.gpu_type, h.gpu_count, h.server_type, h.in_inventory = d.gpu_type, d.gpu_count, d.server_type, True
        if source == "inventory":
            h.inventory_id = d.inventory_id
    db.flush()
    return {"created": created, "updated": updated}


def sync_inventory(db: Session) -> dict:
    """Copy the inventory into the host table. Hosts that the inventory no longer lists are flagged, not deleted."""
    devices = get_inventory().devices()
    out = upsert_devices(db, devices, "inventory")
    serials = {d.serial for d in devices}
    missing = 0
    for h in db.scalars(select(Host).where(Host.source == "inventory")):
        if h.serial not in serials:
            h.in_inventory, missing = False, missing + 1
    out["missing"] = missing
    return out


def inventory_coverage(db: Session) -> dict:
    """B.1 "done when": every host in production is in the inventory."""
    serials = {d.serial for d in get_inventory().devices()}
    absent = [h for h in db.scalars(select(Host).order_by(Host.name)) if h.serial not in serials]
    return {"hosts": db.scalar(select(func.count()).select_from(Host)), "not_in_inventory": [{"id": h.id, "name": h.name, "serial": h.serial} for h in absent],
            "complete": not absent}


# ---------------------------------------------------------------- B.2 lifecycle

def onboard(db: Session, host: Host) -> str:
    """Advance one host as far as it can go with no manual step: discovery, firmware baseline, burn-in, tenant-ready.
    Returns the state it stopped in."""
    for _ in range(5):
        before = host.state
        try:
            _step(db, host)
        except IllegalTransition:
            raise
        except Exception as e:      # a controller or tool error stops this host, not the whole pass
            log.warning("lifecycle step %s failed for %s: %s", before, host.serial, e)
            move(db, host, "failed", f"{before}: {type(e).__name__}: {str(e)[:200]}")
        if host.state == before:
            break
    return host.state


def _step(db: Session, host: Host) -> None:
    """One step of the automated path for the host's current state."""
    lc, val = get_lifecycle(), get_validation()
    if host.state == "discovered":
        d = lc.discover(host.bmc_address)
        host.firmware, host.power_state = d.get("firmware") or {}, d.get("power_state") or host.power_state
        if d.get("serial") and d["serial"] != host.serial:
            move(db, host, "failed", f"controller reports serial {d['serial']}, inventory says {host.serial}")
        else:
            move(db, host, "firmware_baseline", "discovered through the management controller")
    elif host.state == "firmware_baseline":
        host.firmware = lc.apply_firmware(host.bmc_address, FIRMWARE_BASELINE)
        off = {k: v for k, v in FIRMWARE_BASELINE.items() if host.firmware.get(k) != v}
        move(db, host, "failed" if off else "burn_in", f"firmware not at baseline: {sorted(off)}" if off else "firmware at baseline")
    elif host.state == "burn_in":
        checks = val.burn_in(host.serial)
        passed = all(c["passed"] for c in checks)
        db.add(BurnInResult(host_id=host.id, suite="burn_in", passed=passed, checks=checks, at=now()))
        if not passed:
            move(db, host, "failed", "burn-in failed")
        elif host.needs_sanitisation:
            move(db, host, "sanitising", "burn-in passed; host held tenant data")
            sanitise(db, host, None, None)
        else:
            move(db, host, "tenant_ready", "burn-in passed")


def reconcile_fleet(db: Session) -> dict:
    """What the lifecycle reconciler does on each pass: sync the inventory, onboard every new host, then give waiting
    break-fix tickets the capacity that became ready."""
    synced = sync_inventory(db)
    states: dict[str, int] = {}
    for h in db.scalars(select(Host).where(Host.state.in_(["discovered", "firmware_baseline", "burn_in"]), Host.managed.is_(True))):
        s = onboard(db, h)
        states[s] = states.get(s, 0) + 1
    filled = fill_waiting_tickets(db)
    db.flush()
    return {"inventory": synced, "onboarded": states, "tickets_filled": filled}


def tenant_ready(db: Session, gpu_type: str, exclude: set[str] = frozenset()) -> list[Host]:
    q = select(Host).where(Host.state == "tenant_ready", Host.gpu_type == gpu_type, Host.managed.is_(True)).order_by(Host.name)
    return [h for h in db.scalars(q.with_for_update(skip_locked=True)) if h.id not in exclude]


# ---------------------------------------------------------------- B.3 tenant network

def tenant_network(db: Session, org_id: str) -> TenantNetwork:
    """One overlay per organisation, made on first use. VNI 10001+, VLAN 101+, partition key 0x0002+."""
    net = db.scalar(select(TenantNetwork).where(TenantNetwork.organisation_id == org_id))
    if net is None:
        n = (db.scalar(select(func.max(TenantNetwork.vni))) or 10000) - 10000 + 1
        if n > 3900:
            raise BareMetalError("network_exhausted", "No tenant overlay left")
        net = TenantNetwork(organisation_id=org_id, vni=10000 + n, vlan=100 + n, pkey=0x0001 + n, created_at=now())
        db.add(net)
        db.flush()
    return net


def isolation_check(db: Session, org_ids: list[str]) -> dict:
    """E13: probe every pair of allocated hosts. Hosts of different tenants must not reach each other; hosts of one
    tenant must (so a fabric that drops everything does not pass by accident)."""
    fabric = get_network()
    hosts = list(db.scalars(select(Host).where(Host.organisation_id.in_(org_ids), Host.state == "allocated").order_by(Host.name)))
    probes, ok = [], True
    for a in hosts:
        for b in hosts:
            if a.id == b.id:
                continue
            same = a.organisation_id == b.organisation_id
            reach = fabric.reachable(a.id, b.id)
            good = reach == same
            ok &= good
            probes.append({"from": a.name, "to": b.name, "same_tenant": same, "reachable": reach, "as_designed": good})
    cross = [p for p in probes if not p["same_tenant"]]
    return {"passed": ok and bool(cross), "cross_tenant_probes": len(cross), "probes": probes}


# ---------------------------------------------------------------- B.4 images

PLATFORM_IMAGES = [
    ("ubuntu-22.04-gpu-hardened", "Ubuntu 22.04 LTS", "passed"),
    ("ubuntu-24.04-gpu-hardened", "Ubuntu 24.04 LTS", "passed"),
    ("rocky-9-gpu-hardened", "Rocky Linux 9", "passed"),
    ("ubuntu-24.04-gpu-hardened-next", "Ubuntu 24.04 LTS", "pending"),   # built by the pipeline, scan not finished
]
ALL_SERVER_TYPES = ["HGX-H200-8GPU", "HGX-H100-8GPU", "HGX-B200-8GPU"]
DEFAULT_IMAGE = "ubuntu-22.04-gpu-hardened"


def ensure_images(db: Session) -> None:
    """The platform catalogue, written once. Real images come from the build pipeline (CIS-hardened, scanned)."""
    if db.scalar(select(OsImage.id).where(OsImage.kind == "platform").limit(1)) is None:
        for name, os_name, scan in PLATFORM_IMAGES:
            db.add(OsImage(name=name, os=os_name, kind="platform", hardened=True, scan_status=scan,
                           supported_server_types=list(ALL_SERVER_TYPES), url=f"oci://images.internal/baremetal/{name}",
                           checksum_sha256="", created_by="pipeline"))
        db.flush()


def visible_image(db: Session, org_id: str, image_id: str | None) -> OsImage:
    ensure_images(db)
    q = select(OsImage).where((OsImage.organisation_id.is_(None)) | (OsImage.organisation_id == org_id))
    img = db.scalar(q.where(OsImage.id == image_id) if image_id else q.where(OsImage.name == DEFAULT_IMAGE))
    if img is None:
        raise BareMetalError("not_found", "Image not found", 404)
    return img


def check_image(img: OsImage, hosts: list[Host]) -> None:
    if img.scan_status != "passed":
        raise BareMetalError("image_not_scanned", f"Image {img.name} has not passed its security scan ({img.scan_status})")
    bad = sorted({h.server_type for h in hosts if h.server_type not in img.supported_server_types})
    if bad:
        raise BareMetalError("image_not_supported", f"Image {img.name} does not support server types {bad}")


def scan_image(db: Session, img: OsImage) -> OsImage:
    findings = get_scanner().scan(img.url, img.checksum_sha256)
    img.scan_findings, img.scan_status = findings, ("failed" if findings else "passed")
    return img


# ---------------------------------------------------------------- B.7 provision, B.5 acceptance

def _boot(host: Host, img: OsImage) -> None:
    lc = get_lifecycle()
    lc.set_boot(host.bmc_address, "Pxe", True)       # the provisioning service installs the image on the next boot
    lc.power(host.bmc_address, "ForceRestart" if host.power_state == "On" else "On")
    host.power_state, host.image_id = "On", img.id


def _validated(db: Session, host: Host) -> bool:
    checks = get_validation().validate(host.serial)
    passed = all(c["passed"] for c in checks)
    db.add(BurnInResult(host_id=host.id, suite="nvidia_validation", passed=passed, checks=checks, at=now()))
    return passed


def _assign(db: Session, host: Host, alloc: core.BareMetalAllocation, net: TenantNetwork, img: OsImage) -> bool:
    """Give one tenant_ready host to an allocation: overlay, image, validation. False (and the host failed) if the
    NVIDIA validation suite fails on it."""
    move(db, host, "allocated", f"allocation {alloc.id}")
    host.organisation_id, host.project_id, host.allocation_id = alloc.organisation_id, alloc.project_id, alloc.id
    host.needs_sanitisation = True
    get_network().attach(host.id, net.vni, net.pkey)
    _boot(host, img)
    if _validated(db, host):
        db.add(Assignment(organisation_id=alloc.organisation_id, allocation_id=alloc.id, host_id=host.id, started_at=now()))
        return True
    _drain(db, host, "NVIDIA validation failed before handover")
    return False


def _drain(db: Session, host: Host, reason: str) -> None:
    get_network().detach(host.id)
    move(db, host, "failed", reason)
    host.organisation_id = host.project_id = host.allocation_id = None


def provision(db: Session, org: core.Organisation, project: core.Project, name: str, gpu_type: str, nodes: int,
              image_id: str | None, term: str, term_months: int, actor: str) -> core.BareMetalAllocation:
    """B.7: no manual step from order to running hosts. Quota is checked by the router before this."""
    img = visible_image(db, org.id, image_id)
    if len(tenant_ready(db, gpu_type)) < nodes:
        reconcile_fleet(db)                       # new hosts may be waiting in discovery
        db.commit()                               # the fleet pass stands on its own, whatever happens to this order
    candidates = tenant_ready(db, gpu_type)
    if len(candidates) < nodes:
        raise BareMetalError("insufficient_capacity", f"{nodes} {gpu_type} nodes requested, {len(candidates)} tenant-ready")
    check_image(img, candidates[:nodes])
    alloc = core.BareMetalAllocation(organisation_id=org.id, project_id=project.id, name=name, gpu_type=gpu_type, nodes=nodes,
                                     gpus_per_node=8, created_by=actor, image_id=img.id, term=term, term_months=term_months,
                                     created_at=now())
    db.add(alloc)
    db.flush()
    net = tenant_network(db, org.id)
    chosen: list[Host] = []
    tried: list[Host] = []
    for h in candidates:
        if len(chosen) == nodes:
            break
        tried.append(h)
        if _assign(db, h, alloc, net, img):
            chosen.append(h)
    if len(chosen) < nodes:
        for h in tried:              # the caller rolls the database back; take the hosts off the tenant overlay too
            get_network().detach(h.id)
        raise BareMetalError("insufficient_capacity", f"only {len(chosen)} of {nodes} {gpu_type} nodes passed validation")
    alloc.external_id = get_orchestration().allocate_bare_metal(org.id, project.id, alloc.id, gpu_type, nodes,
                                                                [h.id for h in chosen], term)
    report = Acceptance(organisation_id=org.id, project_id=project.id, cluster_id=alloc.id, generated_at=now(),
                        validation=_validation_summary(db, chosen))
    db.add(report)
    db.flush()
    report.document_uri = f"/v1/bare-metal/acceptance-reports/{report.id}"
    if org.billing_mode != "contract":
        accept(db, alloc, "system:automatic")     # self-service: accepted when validation passes
    return alloc


def _validation_summary(db: Session, hosts: list[Host]) -> dict:
    out = {}
    for h in hosts:
        r = db.scalar(select(BurnInResult).where(BurnInResult.host_id == h.id, BurnInResult.suite == "nvidia_validation")
                      .order_by(BurnInResult.at.desc()).limit(1))
        out[h.id] = {"serial": h.serial, "gpu_type": h.gpu_type, "passed": bool(r and r.passed),
                     "checks": [c["check"] for c in (r.checks if r else [])]}
    return out


def acceptance_for(db: Session, alloc: core.BareMetalAllocation) -> Acceptance | None:
    return db.scalar(select(Acceptance).where(Acceptance.cluster_id == alloc.id, Acceptance.organisation_id == alloc.organisation_id)
                     .order_by(Acceptance.generated_at.desc()).limit(1))


def accept(db: Session, alloc: core.BareMetalAllocation, by: str) -> Acceptance:
    """B.5: sign the acceptance report and start billing at exactly its acceptance time (E5)."""
    report = acceptance_for(db, alloc)
    if report is None:
        raise BareMetalError("not_found", "No acceptance report", 404)
    if report.status == "accepted":
        return report
    at = now_ts()
    when = datetime.fromtimestamp(at, timezone.utc)
    payload = {"report_id": report.id, "organisation_id": alloc.organisation_id, "project_id": alloc.project_id,
               "cluster_id": alloc.id, "sku": f"node.{alloc.gpu_type}.bare_metal", "nodes": alloc.nodes,
               "validation": report.validation, "generated_at": utc(report.generated_at).isoformat(),
               "accepted_at": when.isoformat(), "accepted_by": by}
    report.payload, report.signature, report.key_id = signing.sign(payload)
    report.status, report.accepted_at, report.accepted_by = "accepted", when, by
    alloc.accepted_at = when
    get_orchestration().accept_bare_metal(alloc.external_id, at)
    return report


# ---------------------------------------------------------------- B.6 release and sanitisation

def sanitise(db: Session, host: Host, org_id: str | None, allocation_id: str | None) -> SanitisationReport:
    """Wipe, reset and measure one host in `sanitising`; tenant_ready only on a passing, signed report."""
    steps = get_lifecycle().sanitise(host.bmc_address)
    evidence = get_attestation().measure(host.serial)
    passed = all(s["ok"] for s in steps if s.get("required", True)) and evidence["matches_golden"]
    at = now()
    payload = {"host_id": host.id, "serial": host.serial, "previous_organisation_id": org_id, "allocation_id": allocation_id,
               "steps": steps, "measured_boot": evidence, "passed": passed, "at": at.isoformat()}
    text, sig, kid = signing.sign(payload)
    rep = SanitisationReport(host_id=host.id, organisation_id=org_id, allocation_id=allocation_id, passed=passed, steps=steps,
                             measured_boot=evidence, created_at=at, payload=text, signature=sig, key_id=kid)
    db.add(rep)
    db.flush()
    move(db, host, "tenant_ready" if passed else "failed", "sanitisation passed" if passed else "sanitisation failed")
    return rep


def release(db: Session, alloc: core.BareMetalAllocation) -> None:
    get_orchestration().release_bare_metal(alloc.external_id)
    at = now()
    for a in db.scalars(select(Assignment).where(Assignment.allocation_id == alloc.id, Assignment.ended_at.is_(None))):
        a.ended_at, a.end_reason = at, "released"
    for h in db.scalars(select(Host).where(Host.allocation_id == alloc.id, Host.organisation_id == alloc.organisation_id)):
        get_network().detach(h.id)
        move(db, h, "sanitising", f"released from allocation {alloc.id}")
        h.organisation_id = h.project_id = h.allocation_id = h.image_id = None
        sanitise(db, h, alloc.organisation_id, alloc.id)
    alloc.status, alloc.released_at = "released", at
    from ..platform.placement import end_allocation
    end_allocation(db, alloc.organisation_id, alloc.id, at)     # the pool and tenant-quota record (bare_metal kind)


def hosts_of(db: Session, alloc: core.BareMetalAllocation) -> list[Host]:
    return list(db.scalars(select(Host).where(Host.allocation_id == alloc.id, Host.organisation_id == alloc.organisation_id)
                           .order_by(Host.name)))


def reboot(db: Session, alloc: core.BareMetalAllocation, host_id: str | None) -> list[Host]:
    hosts = [h for h in hosts_of(db, alloc) if host_id in (None, h.id)]
    if not hosts:
        raise BareMetalError("not_found", "Host not found in this allocation", 404)
    for h in hosts:
        get_lifecycle().power(h.bmc_address, "ForceRestart")
        h.power_state = "On"
    return hosts


def reimage(db: Session, alloc: core.BareMetalAllocation, image_id: str, host_id: str | None) -> list[Host]:
    hosts = [h for h in hosts_of(db, alloc) if host_id in (None, h.id)]
    if not hosts:
        raise BareMetalError("not_found", "Host not found in this allocation", 404)
    img = visible_image(db, alloc.organisation_id, image_id)
    check_image(img, hosts)
    for h in hosts:
        _boot(h, img)
    if host_id is None:
        alloc.image_id = img.id
    return hosts


# ---------------------------------------------------------------- B.9 break-fix

# DCGM / driver Xid codes that mean the GPU or node cannot keep serving a tenant (NVIDIA Xid catalogue), plus the
# out-of-band events the management controller raises.
FATAL_CODES = {"XID_48", "XID_63", "XID_64", "XID_74", "XID_79", "XID_92", "XID_94", "XID_95", "XID_119", "XID_120",
               "ECC_DBE", "ROW_REMAP_FAILURE", "NVLINK_DOWN", "PCIE_LINK_DOWN", "NODE_DOWN", "THERMAL_SHUTDOWN"}


def _replace(db: Session, alloc: core.BareMetalAllocation, failed: Host) -> Host | None:
    net = tenant_network(db, alloc.organisation_id)
    img = db.get(OsImage, alloc.image_id) if alloc.image_id else visible_image(db, alloc.organisation_id, None)
    for h in tenant_ready(db, failed.gpu_type, {failed.id}):
        if h.server_type not in img.supported_server_types:
            continue
        if _assign(db, h, alloc, net, img):
            get_orchestration().replace_bare_metal_host(alloc.external_id, failed.id, h.id)
            return h
    return None


def ingest_health(db: Session, events: list[dict]) -> list[dict]:
    out = []
    for e in events:
        host = db.get(Host, e["host_id"]) if e.get("host_id") else db.scalar(select(Host).where(Host.serial == e.get("serial")))
        if host is None:
            out.append({"event": e, "action": "unknown_host"})
            continue
        code = e["code"].upper().replace(" ", "_")
        fatal = code in FATAL_CODES
        db.add(HealthEvent(host_id=host.id, organisation_id=host.organisation_id, source=e.get("source", "dcgm"), code=code,
                           gpu_index=e.get("gpu_index"), fatal=fatal, at=now()))
        if not fatal:
            out.append({"host": host.name, "code": code, "action": "recorded"})
            continue
        out.append({"host": host.name, "code": code, **break_fix(db, host, code)})
    return out


def break_fix(db: Session, host: Host, code: str) -> dict:
    """B.9: drain the host, give its allocation a healthy host of the same SKU, and open a ticket."""
    if host.state == "allocated" and host.allocation_id:
        alloc = db.scalar(select(core.BareMetalAllocation).where(core.BareMetalAllocation.id == host.allocation_id,
                                                                core.BareMetalAllocation.organisation_id == host.organisation_id))
        org_id = host.organisation_id
        for a in db.scalars(select(Assignment).where(Assignment.host_id == host.id, Assignment.allocation_id == alloc.id,
                                                     Assignment.ended_at.is_(None))):
            a.ended_at, a.end_reason = now(), "break_fix"
        _drain(db, host, f"health event {code}")
        new = _replace(db, alloc, host)
        if new is None:
            get_orchestration().replace_bare_metal_host(alloc.external_id, host.id, None)
        t = Ticket(host_id=host.id, replacement_host_id=new.id if new else None, organisation_id=org_id, allocation_id=alloc.id,
                   reason=code, status="replaced" if new else "awaiting_capacity", created_at=now())
        db.add(t)
        db.flush()
        audit(db, org_id, "break-fix", "bare_metal.host_replaced", alloc.id, {"failed": host.id, "replacement": t.replacement_host_id})
        return {"action": "drained", "ticket_id": t.id, "replacement": new.name if new else None}
    if host.state in ("tenant_ready", "discovered", "firmware_baseline", "burn_in", "sanitising"):
        move(db, host, "failed", f"health event {code}")
    t = Ticket(host_id=host.id, reason=code, status="open", created_at=now())
    db.add(t)
    db.flush()
    return {"action": "failed", "ticket_id": t.id, "replacement": None}


def fill_waiting_tickets(db: Session) -> int:
    filled = 0
    for t in db.scalars(select(Ticket).where(Ticket.status == "awaiting_capacity").order_by(Ticket.created_at)):
        alloc = db.scalar(select(core.BareMetalAllocation).where(core.BareMetalAllocation.id == t.allocation_id,
                                                                core.BareMetalAllocation.organisation_id == t.organisation_id))
        if alloc is None or alloc.status != "allocated":
            continue
        failed = db.get(Host, t.host_id)
        new = _replace(db, alloc, failed)
        if new is not None:
            t.replacement_host_id, t.status = new.id, "replaced"
            filled += 1
    return filled


# ---------------------------------------------------------------- B.10 migration

def import_legacy(db: Session, org: core.Organisation, project: core.Project, name: str, devices: list[Device]) -> core.BareMetalAllocation:
    """Record a manually provisioned contract allocation as it stands: hosts in use, not managed by the lifecycle."""
    gpu_types = {d.gpu_type for d in devices}
    if len(gpu_types) != 1:
        raise BareMetalError("invalid_request", "A legacy allocation has one GPU type", 422)
    alloc = core.BareMetalAllocation(organisation_id=org.id, project_id=project.id, name=name, gpu_type=gpu_types.pop(),
                                     nodes=len(devices), gpus_per_node=8, created_by="operator:legacy-import",
                                     provisioning="manual", term="committed", created_at=now())
    db.add(alloc)
    db.flush()
    for d in devices:
        if db.scalar(select(Host.id).where(Host.serial == d.serial)) is not None:
            raise BareMetalError("already_exists", f"Host {d.serial} is already known")
        db.add(Host(name=d.name, serial=d.serial, site=d.site, rack=d.rack, bmc_address=d.bmc_address, gpu_type=d.gpu_type,
                    gpu_count=d.gpu_count, server_type=d.server_type, source="legacy", managed=False, in_inventory=False,
                    state="allocated", state_changed_at=now(), needs_sanitisation=True, organisation_id=org.id,
                    project_id=project.id, allocation_id=alloc.id, created_at=now()))
    db.flush()
    return alloc


def run_migration(db: Session, window: MigrationWindow) -> MigrationWindow:
    """Inside its window: check each host through its controller, bring firmware to baseline, put it on the tenant
    overlay, validate it, then hand the allocation to the automated path with a signed acceptance (billing from now)."""
    t = now()
    if window.status != "planned":
        raise BareMetalError("invalid_state", f"Migration window is {window.status}")
    if not utc(window.starts_at) <= t < utc(window.ends_at):
        raise BareMetalError("outside_window", "Migration runs only inside its planned window")
    alloc = db.scalar(select(core.BareMetalAllocation).where(core.BareMetalAllocation.id == window.allocation_id,
                                                            core.BareMetalAllocation.organisation_id == window.organisation_id))
    lc, net = get_lifecycle(), tenant_network(db, alloc.organisation_id)
    hosts, detail = hosts_of(db, alloc), []
    for h in hosts:
        d = lc.discover(h.bmc_address)
        if d.get("serial") and d["serial"] != h.serial:
            detail.append({"host": h.name, "ok": False, "detail": "serial mismatch"})
            continue
        h.firmware = lc.apply_firmware(h.bmc_address, FIRMWARE_BASELINE)
        get_network().attach(h.id, net.vni, net.pkey)
        ok = _validated(db, h)
        detail.append({"host": h.name, "ok": ok, "detail": "migrated" if ok else "validation failed"})
    window.detail = detail
    if not all(x["ok"] for x in detail):
        window.status = "failed"
        return window
    for h in hosts:
        h.managed, h.source = True, "migrated"
        db.add(Assignment(organisation_id=alloc.organisation_id, allocation_id=alloc.id, host_id=h.id, started_at=t))
    alloc.provisioning = "automated"
    alloc.external_id = get_orchestration().allocate_bare_metal(alloc.organisation_id, alloc.project_id, alloc.id, alloc.gpu_type,
                                                                alloc.nodes, [h.id for h in hosts], alloc.term)
    report = Acceptance(organisation_id=alloc.organisation_id, project_id=alloc.project_id, cluster_id=alloc.id, generated_at=t,
                        validation=_validation_summary(db, hosts))
    db.add(report)
    db.flush()
    report.document_uri = f"/v1/bare-metal/acceptance-reports/{report.id}"
    accept(db, alloc, f"migration:{window.id}")
    window.status = "done"
    return window


def migration_report(db: Session) -> dict:
    manual = list(db.scalars(select(Host).where(Host.managed.is_(False)).order_by(Host.name)))
    windows = list(db.scalars(select(MigrationWindow).order_by(MigrationWindow.starts_at)))
    return {"manual_hosts_remaining": [{"id": h.id, "name": h.name, "serial": h.serial, "organisation_id": h.organisation_id}
                                       for h in manual],
            "windows": {s: sum(1 for w in windows if w.status == s) for s in ("planned", "done", "failed")},
            "no_manual_hosts_remain": not manual}


# ---------------------------------------------------------------- B.8 metering

def usage_reconciliation(db: Session, org_id: str, start: datetime, end: datetime) -> list[dict]:
    """B.8 "done when": the node-seconds in the ledger match the allocation records (host assignment intervals from
    the acceptance time). One row per allocation."""
    out = []
    for alloc in db.scalars(select(core.BareMetalAllocation).where(core.BareMetalAllocation.organisation_id == org_id,
                                                                  core.BareMetalAllocation.accepted_at.is_not(None))):
        expected = 0.0
        for a in db.scalars(select(Assignment).where(Assignment.allocation_id == alloc.id, Assignment.organisation_id == org_id)):
            x = max(utc(a.started_at), utc(alloc.accepted_at), start)
            y = min(utc(a.ended_at) or now(), end)
            expected += max(0.0, (y - x).total_seconds())
        ledger = sum(float(e.quantity) for e in db.scalars(select(core.UsageEvent).where(
            core.UsageEvent.organisation_id == org_id, core.UsageEvent.resource_id == alloc.id,
            core.UsageEvent.meter == "node_seconds", core.UsageEvent.ts_start >= start, core.UsageEvent.ts_start < end)))
        out.append({"allocation_id": alloc.id, "name": alloc.name, "term": alloc.term, "allocation_node_seconds": expected,
                    "ledger_node_seconds": ledger, "matches": abs(expected - ledger) < 1e-6})
    return out


__all__ = ["BareMetalError", "IllegalTransition"]
