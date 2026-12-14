"""Tables for Project C, platform (programme document section 10). Every row carries `organisation_id`.

Clusters keep their core row in `app.models.Cluster` (SPEC.md 15.5); the platform adds its lifecycle details in
`platform_clusters`, one row per cluster it manages, so the shared table and other workstreams stay unchanged.
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ...db import Base


def _id() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class PlatformCluster(Base):
    """Lifecycle details of a cluster created through the platform API (C.2, C.7, C.12)."""
    __tablename__ = "platform_clusters"
    cluster_id: Mapped[str] = mapped_column(ForeignKey("clusters.id"), primary_key=True)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    shape: Mapped[str] = mapped_column(String)
    sku_id: Mapped[str] = mapped_column(String)
    region: Mapped[str] = mapped_column(String)
    control_plane_region: Mapped[str] = mapped_column(String)
    version: Mapped[str] = mapped_column(String)
    previous_version: Mapped[str | None] = mapped_column(String, nullable=True)
    node_count: Mapped[int] = mapped_column(Integer)
    gpus_per_node: Mapped[int] = mapped_column(Integer)
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_by: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Allocation(Base):
    """The platform's own inventory record of GPU capacity held by a resource over time (C.3, C.6). Reconciliation
    compares it with the ledger. Times come from the orchestration system's clock."""
    __tablename__ = "platform_allocations"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(String, index=True)
    resource_kind: Mapped[str] = mapped_column(String)        # cluster | instance | enclave | bare_metal
    resource_id: Mapped[str] = mapped_column(String, index=True)
    region: Mapped[str] = mapped_column(String)
    gpu_type: Mapped[str] = mapped_column(String)
    gpus: Mapped[float] = mapped_column(Float)                 # fractional GPUs count as their fraction
    preemptible: Mapped[bool] = mapped_column(default=False)
    billing_sku: Mapped[str] = mapped_column(String)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TenantQuota(Base):
    """Per-tenant GPU quota by GPU type (C.3). Without a row the organisation's `gpu_quota_total` applies to all types."""
    __tablename__ = "platform_tenant_quotas"
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), primary_key=True)
    gpu_type: Mapped[str] = mapped_column(String, primary_key=True)
    max_gpus: Mapped[int] = mapped_column(Integer)


class Reservation(Base):
    """Reserved capacity for 1 to 12 months (C.3). An active reservation holds pool capacity whether used or not."""
    __tablename__ = "platform_reservations"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    region: Mapped[str] = mapped_column(String)
    gpu_type: Mapped[str] = mapped_column(String)
    gpus: Mapped[int] = mapped_column(Integer)
    months: Mapped[int] = mapped_column(Integer)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String, default="active")    # active | expired
    created_by: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class GpuInstance(Base):
    """Self-service GPU instance: container or KubeVirt VM, whole or fractional GPU (C.4, C.8)."""
    __tablename__ = "platform_instances"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String)
    sku_id: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)                  # container | vm
    pricing: Mapped[str] = mapped_column(String)               # on_demand | reserved | preemptible
    gpu_type: Mapped[str] = mapped_column(String)
    gpus: Mapped[float] = mapped_column(Float)
    region: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, default="running")   # running | released | preempted
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_by: Mapped[str] = mapped_column(String)
    launched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Order(Base):
    """An order: a new tenant (E1) or a marketplace purchase (C.11). `order_ref` makes a retried order idempotent."""
    __tablename__ = "platform_orders"
    __table_args__ = (UniqueConstraint("order_ref"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    order_ref: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)                  # tenant | marketplace
    status: Mapped[str] = mapped_column(String, default="completed")
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ContractSignOff(Base):
    """An organisation admin's sign-off of the tenant order's terms: a SHA-256 over their canonical JSON, signed with
    the platform's Ed25519 key (the one that signs bare-metal acceptance reports). One per tenant order."""
    __tablename__ = "platform_contract_signoffs"
    __table_args__ = (UniqueConstraint("organisation_id", "order_id"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("platform_orders.id"))
    signed_by: Mapped[str] = mapped_column(String)
    signed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    terms_sha256: Mapped[str] = mapped_column(String)
    payload: Mapped[str] = mapped_column(String)               # canonical JSON that was signed (ids, hash, who, when)
    signature: Mapped[str] = mapped_column(String)
    key_id: Mapped[str] = mapped_column(String)


class MarketplaceEntitlement(Base):
    """A partner blueprint bought from the marketplace (C.11)."""
    __tablename__ = "platform_marketplace_entitlements"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    sku_id: Mapped[str] = mapped_column(String)
    region: Mapped[str] = mapped_column(String)
    order_id: Mapped[str] = mapped_column(ForeignKey("platform_orders.id"))
    status: Mapped[str] = mapped_column(String, default="active")
    created_by: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class SovereigntyPolicy(Base):
    """Sovereign flag for an organisation (project_id NULL) or one project (C.9)."""
    __tablename__ = "platform_sovereignty"
    __table_args__ = (UniqueConstraint("organisation_id", "project_id"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id"), nullable=True)
    sovereign: Mapped[bool] = mapped_column(default=True)
    country: Mapped[str] = mapped_column(String, default="AU")
    control_plane_region: Mapped[str] = mapped_column(String)
    set_by: Mapped[str] = mapped_column(String)
    set_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AssuranceEvidence(Base):
    """A point-in-time record of where an organisation's data and control planes run (C.9)."""
    __tablename__ = "platform_assurance_evidence"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    kind: Mapped[str] = mapped_column(String, default="data_residency")
    status: Mapped[str] = mapped_column(String)               # compliant | non_compliant
    detail: Mapped[dict] = mapped_column(JSON)
    created_by: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Enclave(Base):
    """A confidential AI workload in an attested enclave (C.13). Attestation evidence holds no secrets."""
    __tablename__ = "platform_enclaves"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String)
    sku_id: Mapped[str] = mapped_column(String)
    region: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, default="running")    # running | deleted
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_by: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ReconciliationRun(Base):
    """One billing reconciliation of a period for one organisation (C.6, E8). Running it again replaces it."""
    __tablename__ = "platform_reconciliation_runs"
    __table_args__ = (UniqueConstraint("organisation_id", "period_start", "period_end"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String)               # reconciled | mismatch
    tolerance_pct: Mapped[float] = mapped_column(Float)
    checks: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class CommercialProfile(Base):
    """A customer's commercial profile: the offer, the usage tiers it may call and its monthly token commitment.
    The commercial team proposes a change (`pending`) and a different person approves it (`approved`); the gateway
    enforces only the approved version. Prices are not held here: they come from the billing platform."""
    __tablename__ = "platform_commercial_profiles"
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), primary_key=True)
    pending: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    requested_by: Mapped[str | None] = mapped_column(String, nullable=True)
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=0)
    history: Mapped[list] = mapped_column(JSON, default=list)


class ProviderConnection(Base):
    """An external inference cloud the operator connects to (adapters/providers.py). `key_ref` names the environment
    variable that holds the provider's API key; the key itself is never stored. `models` lists what customers may call:
    [{"id": provider's model id, "alias": name customers use after ext/<slug>/}]."""
    __tablename__ = "platform_provider_connections"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    slug: Mapped[str] = mapped_column(String, unique=True)
    kind: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    base_url: Mapped[str | None] = mapped_column(String, nullable=True)
    key_ref: Mapped[str] = mapped_column(String)
    region_note: Mapped[str] = mapped_column(String, default="")
    models: Mapped[list] = mapped_column(JSON, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ProviderGrant(Base):
    """One customer's access to one connection. Requested by one person, approved by a different person; only an
    approved grant lets the customer's keys call the connection's models."""
    __tablename__ = "platform_provider_grants"
    __table_args__ = (UniqueConstraint("organisation_id", "connection_id"),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_id)
    organisation_id: Mapped[str] = mapped_column(ForeignKey("organisations.id"), index=True)
    connection_id: Mapped[str] = mapped_column(ForeignKey("platform_provider_connections.id"))
    status: Mapped[str] = mapped_column(String, default="pending")   # pending | approved | revoked
    requested_by: Mapped[str] = mapped_column(String)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    approved_by: Mapped[str | None] = mapped_column(String, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str] = mapped_column(String, default="")
