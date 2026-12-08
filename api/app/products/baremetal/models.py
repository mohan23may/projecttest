"""Tables for bare metal as a service (programme section 9, B.1 to B.10).

Hosts belong to the platform, not to a tenant: `organisation_id` is set only while a host serves an allocation, and
customer routes always filter on it. Fleet-wide reads (inventory, lifecycle, break-fix intake, migration) are
operator-only routes.
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ...db import Base


def _id() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Host(Base):
    """One GPU server (B.1), with its lifecycle state (B.2)."""
    __tablename__ = "bm_hosts"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    name: Mapped[str] = mapped_column(String)
    serial: Mapped[str] = mapped_column(String, unique=True)
    site: Mapped[str] = mapped_column(String, default="")
    rack: Mapped[str] = mapped_column(String, default="")
    bmc_address: Mapped[str] = mapped_column(String, default="")   # Redfish endpoint of the management controller
    gpu_type: Mapped[str] = mapped_column(String, index=True)      # the SKU: node.<gpu_type>.bare_metal
    gpu_count: Mapped[int] = mapped_column(Integer, default=8)
    server_type: Mapped[str] = mapped_column(String, default="")   # hardware model, checked against image support (B.4)
    inventory_id: Mapped[str | None] = mapped_column(String, nullable=True)   # NetBox device id
    in_inventory: Mapped[bool] = mapped_column(Boolean, default=True)         # seen in the last inventory sync
    source: Mapped[str] = mapped_column(String, default="inventory")          # inventory | import | legacy
    managed: Mapped[bool] = mapped_column(Boolean, default=True)              # False: manually provisioned (B.10)
    state: Mapped[str] = mapped_column(String, default="discovered", index=True)
    state_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    needs_sanitisation: Mapped[bool] = mapped_column(Boolean, default=False)  # held tenant data since its last wipe
    firmware: Mapped[dict] = mapped_column(JSON, default=dict)
    power_state: Mapped[str] = mapped_column(String, default="Off")
    organisation_id: Mapped[str | None] = mapped_column(ForeignKey("organisations.id"), nullable=True, index=True)
    project_id: Mapped[str | None] = mapped_column(String, nullable=True)
    allocation_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    image_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class HostEvent(Base):
    """Every lifecycle transition, with its reason (B.2)."""
    __tablename__ = "bm_host_events"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    host_id: Mapped[str] = mapped_column(ForeignKey("bm_hosts.id"), index=True)
    from_state: Mapped[str] = mapped_column(String)
    to_state: Mapped[str] = mapped_column(String)
    reason: Mapped[str] = mapped_column(String, default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    seq: Mapped[int] = mapped_column(Integer, default=0)    # order of events of one host (several can share a time)


class BurnInResult(Base):
    """Result of a burn-in or validation run on one host (B.2, B.5)."""
    __tablename__ = "bm_burn_in_results"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    host_id: Mapped[str] = mapped_column(ForeignKey("bm_hosts.id"), index=True)
    suite: Mapped[str] = mapped_column(String)          # burn_in | nvidia_validation
    passed: Mapped[bool] = mapped_column(Boolean)
    checks: Mapped[list] = mapped_column(JSON, default=list)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Assignment(Base):
    """The interval a host served an allocation: the allocation record that usage is checked against (B.8)."""
    __tablename__ = "bm_assignments"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    allocation_id: Mapped[str] = mapped_column(String, index=True)
    host_id: Mapped[str] = mapped_column(ForeignKey("bm_hosts.id"), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    end_reason: Mapped[str | None] = mapped_column(String, nullable=True)   # released | break_fix


class TenantNetwork(Base):
    """One overlay per organisation (B.3): a VXLAN VNI and VLAN for Ethernet, a partition key for InfiniBand."""
    __tablename__ = "bm_tenant_networks"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), unique=True)
    vni: Mapped[int] = mapped_column(Integer, unique=True)
    vlan: Mapped[int] = mapped_column(Integer, unique=True)
    pkey: Mapped[int] = mapped_column(Integer, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class OsImage(Base):
    """Operating system image (B.4). Platform images have no organisation; customer images belong to one."""
    __tablename__ = "bm_images"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str | None] = mapped_column(ForeignKey("organisations.id"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String)
    os: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)                     # platform | customer
    hardened: Mapped[bool] = mapped_column(Boolean, default=False)
    scan_status: Mapped[str] = mapped_column(String, default="pending")   # pending | passed | failed
    scan_findings: Mapped[list] = mapped_column(JSON, default=list)
    supported_server_types: Mapped[list] = mapped_column(JSON, default=list)
    url: Mapped[str] = mapped_column(String, default="")
    checksum_sha256: Mapped[str] = mapped_column(String, default="")
    created_by: Mapped[str] = mapped_column(String, default="platform")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Acceptance(Base):
    """Signed acceptance report (B.5). Also the `acceptances` record of SPEC.md 17.5: `cluster_id` is the allocation.
    Billing starts at `accepted_at`, which is inside the signed payload."""
    __tablename__ = "bm_acceptances"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(String)
    cluster_id: Mapped[str] = mapped_column(String, index=True)   # bare_metal_allocations.id
    status: Mapped[str] = mapped_column(String, default="pending")   # pending | accepted | failed
    validation: Mapped[dict] = mapped_column(JSON, default=dict)      # per-host suite results
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_by: Mapped[str | None] = mapped_column(String, nullable=True)
    document_uri: Mapped[str] = mapped_column(String, default="")
    payload: Mapped[str | None] = mapped_column(Text, nullable=True)  # canonical JSON that was signed
    signature: Mapped[str | None] = mapped_column(String, nullable=True)
    key_id: Mapped[str | None] = mapped_column(String, nullable=True)


class SanitisationReport(Base):
    """Evidence that a host was wiped and measured before reuse (B.6)."""
    __tablename__ = "bm_sanitisation_reports"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    host_id: Mapped[str] = mapped_column(ForeignKey("bm_hosts.id"), index=True)
    organisation_id: Mapped[str | None] = mapped_column(ForeignKey("organisations.id"), nullable=True, index=True)
    allocation_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    passed: Mapped[bool] = mapped_column(Boolean)
    steps: Mapped[list] = mapped_column(JSON, default=list)
    measured_boot: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    payload: Mapped[str] = mapped_column(Text)
    signature: Mapped[str] = mapped_column(String)
    key_id: Mapped[str] = mapped_column(String)


class HealthEvent(Base):
    """A GPU or node health event from DCGM or the management controller (B.9)."""
    __tablename__ = "bm_health_events"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    host_id: Mapped[str] = mapped_column(ForeignKey("bm_hosts.id"), index=True)
    organisation_id: Mapped[str | None] = mapped_column(String, nullable=True)
    source: Mapped[str] = mapped_column(String)          # dcgm | bmc
    code: Mapped[str] = mapped_column(String)            # XID_79, ECC_DBE, NODE_DOWN, ...
    gpu_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fatal: Mapped[bool] = mapped_column(Boolean)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Ticket(Base):
    """Break-fix ticket (B.9). Visible to the customer whose allocation it concerns."""
    __tablename__ = "bm_tickets"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    host_id: Mapped[str] = mapped_column(ForeignKey("bm_hosts.id"), index=True)
    replacement_host_id: Mapped[str | None] = mapped_column(String, nullable=True)
    organisation_id: Mapped[str | None] = mapped_column(ForeignKey("organisations.id"), nullable=True, index=True)
    allocation_id: Mapped[str | None] = mapped_column(String, nullable=True)
    reason: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String)          # replaced | awaiting_capacity | open
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class MigrationWindow(Base):
    """A planned window in which a legacy (manually provisioned) allocation moves onto the automated path (B.10)."""
    __tablename__ = "bm_migration_windows"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    allocation_id: Mapped[str] = mapped_column(String, index=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String, default="planned")   # planned | done | failed
    detail: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
