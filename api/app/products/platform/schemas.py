"""Request bodies for the platform routes."""
from datetime import date, datetime

from pydantic import BaseModel, Field

NAME = "^[a-z0-9][a-z0-9-]*$"


class ClusterIn(BaseModel):
    name: str = Field(min_length=2, max_length=40, pattern=NAME)
    shape: str
    region: str | None = None
    version: str | None = None
    nodes: int | None = Field(default=None, ge=1)


class ScaleIn(BaseModel):
    nodes: int = Field(ge=1)


class UpgradeIn(BaseModel):
    version: str


class FailoverIn(BaseModel):
    region: str


class InstanceIn(BaseModel):
    name: str = Field(min_length=2, max_length=40, pattern=NAME)
    sku_id: str
    region: str | None = None


class ReservationIn(BaseModel):
    region: str | None = None
    gpu_type: str
    gpus: int = Field(gt=0, le=1024)
    months: int = Field(ge=1, le=12)
    # Optional first month (YYYY-MM): the reservation starts on its 1st, UTC (the capacity forecast's "from month X").
    # Absent or this month: it starts now.
    start_month: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


class QuotaIn(BaseModel):
    quotas: dict[str, int]          # gpu_type -> max GPUs


class OrderIn(BaseModel):
    order_ref: str = Field(min_length=3, max_length=80)
    customer_name: str = Field(min_length=2, max_length=120)
    admin_email: str
    billing_mode: str = Field(default="usage", pattern="^(usage|contract)$")
    gpu_quota_total: int = Field(default=0, ge=0)
    skus: list[str] = []
    services: list[str] = []        # extra service keys sold with the order (e.g. inference, models)
    sovereign: bool = False
    # The deployment profile the tenant's platform runs (deploy/environments/profiles, docs/SERVING.md): shared
    # (multi-tenant clusters) or dedicated (a cluster or vCluster of its own); connected or airgapped (Harbor mirror,
    # no internet). Recorded on the order; provisioning reads it through the orchestration adapter like any order.
    tenancy: str = Field(default="shared", pattern="^(shared|dedicated)$")
    connectivity: str = Field(default="connected", pattern="^(connected|airgapped)$")


class PurchaseIn(BaseModel):
    sku_id: str
    region: str | None = None
    order_ref: str | None = None


class SovereigntyIn(BaseModel):
    sovereign: bool = True
    control_plane_region: str | None = None


class EnclaveIn(BaseModel):
    name: str = Field(min_length=2, max_length=40, pattern=NAME)
    sku_id: str = "enclave-h100"
    region: str | None = None


class ReconcileIn(BaseModel):
    day: date | None = None
    start: datetime | None = Field(default=None, alias="from")
    end: datetime | None = Field(default=None, alias="to")
    organisation_ids: list[str] | None = None


class InvoiceIn(BaseModel):
    organisation_id: str
    start: datetime = Field(alias="from")
    end: datetime = Field(alias="to")


class DrillIn(BaseModel):
    cluster_id: str | None = None
    region: str | None = None
