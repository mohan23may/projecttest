"""Product and SKU catalogue in Git (programme work package F.4).

`catalogue/skus.yaml` is the versioned source of what is sold. It is loaded and validated at start-up; an invalid
file, or one whose SHA-256 does not match `catalogue/skus.lock`, refuses to load (change control: every change raises
the version and updates the lock, and is reviewed in Git). The version and checksum are served by the API.

Rafay SKU Studio receives a published copy through the SkuAdapter (SPEC.md 17.2: Rafay is the system of record for
SKUs once published). `SKU_ADAPTER=mock` records what was published; `rafay` waits on Rafay's API reference.

Run `python -m app.products.platform.catalogue lock` to rewrite the lock after a reviewed change.
"""
import hashlib
import re
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal, Protocol

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from ... import config

HERE = Path(__file__).parent / "catalogue"
DEFAULT_PATH = HERE / "skus.yaml"


class CatalogueError(RuntimeError):
    pass


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Region(_Strict):
    id: str = Field(pattern=r"^[a-z]{2}-[a-z]{3}-\d$")
    name: str
    country: str = Field(pattern=r"^[A-Z]{2}$")
    status: Literal["active", "preview", "retired"]
    sovereign_eligible: bool
    pools: dict[str, int]          # gpu_type -> sellable GPUs in the region (capacity for C.3)


class ClusterShape(_Strict):
    id: str
    type: Literal["kubernetes", "slurm"]
    gpu_type: str
    gpus_per_node: int = Field(gt=0)
    nodes: int = Field(gt=0)
    min_nodes: int = Field(gt=0)
    max_nodes: int = Field(gt=0)
    sku: str

    @model_validator(mode="after")
    def _bounds(self):
        if not self.min_nodes <= self.nodes <= self.max_nodes:
            raise ValueError(f"shape {self.id}: nodes must be within min_nodes..max_nodes")
        return self


class SlaDocument(_Strict):
    id: str
    title: str
    status: Literal["draft", "published"]
    availability_percent: float
    node_recovery_minutes: int
    region_failover_minutes: int
    upgrade_policy: str
    support_hours: str


class Sku(_Strict):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    product: Literal["managed_kubernetes", "managed_slurm", "gpu_instance", "vm_instance", "marketplace", "confidential_ai"]
    service_key: str | None = None
    kind: Literal["container", "vm"] | None = None
    gpu_type: str | None = None
    gpus: int | None = Field(default=None, gt=0)
    gpu_fraction: float | None = None
    unit: str
    pricing: Literal["on_demand", "reserved", "preemptible", "subscription"]
    billing_sku: str
    regions: list[str] = Field(min_length=1)
    list_price: str
    status: Literal["active", "preview", "retired"]
    sla: str | None = None
    partner: str | None = None
    blueprint: str | None = None

    @field_validator("list_price")
    @classmethod
    def _price(cls, v):
        try:
            if Decimal(v) < 0:
                raise ValueError
        except (InvalidOperation, ValueError):
            raise ValueError("list_price must be a non-negative decimal string")
        return v

    @field_validator("gpu_fraction")
    @classmethod
    def _fraction(cls, v):
        if v is not None and v not in (0.125, 0.25, 0.5, 1, 1.0):
            raise ValueError("gpu_fraction must be 1, 0.5, 0.25 or 0.125")
        return v

    @model_validator(mode="after")
    def _shape(self):
        if self.product in ("gpu_instance", "vm_instance"):
            if not (self.kind and self.gpu_type and self.gpus and self.gpu_fraction):
                raise ValueError(f"sku {self.id}: instances need kind, gpu_type, gpus and gpu_fraction")
            if self.kind == "container" and self.product == "vm_instance" or self.kind == "vm" and self.product == "gpu_instance":
                raise ValueError(f"sku {self.id}: kind does not match product")
        if self.product == "marketplace" and not (self.partner and self.blueprint):
            raise ValueError(f"sku {self.id}: marketplace SKUs need partner and blueprint")
        if self.product != "marketplace" and not self.service_key:
            raise ValueError(f"sku {self.id}: service_key is required")
        return self

    @property
    def gpus_held(self) -> float:
        """GPUs one unit of this SKU holds from the capacity pool (fractional SKUs hold part of a GPU)."""
        return (self.gpus or 0) * (self.gpu_fraction or 0)


class ChangeEntry(_Strict):
    version: str
    date: str
    summary: str


class K8sVersions(_Strict):
    supported: list[str] = Field(min_length=1)
    default: str


class Catalogue(_Strict):
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    changelog: list[ChangeEntry] = Field(min_length=1)
    regions: list[Region] = Field(min_length=1)
    default_region: str
    kubernetes_versions: K8sVersions
    cluster_shapes: list[ClusterShape]
    sla_documents: list[SlaDocument]
    skus: list[Sku] = Field(min_length=1)
    checksum: str = ""             # set by the loader, never in the file

    @model_validator(mode="after")
    def _references(self):
        if self.changelog[0].version != self.version:
            raise ValueError("the first changelog entry must describe the current version")
        region_ids = [r.id for r in self.regions]
        sku_ids = [s.id for s in self.skus]
        for name, ids in (("region", region_ids), ("sku", sku_ids), ("shape", [c.id for c in self.cluster_shapes])):
            if len(ids) != len(set(ids)):
                raise ValueError(f"duplicate {name} ids")
        if self.default_region not in region_ids:
            raise ValueError("default_region is not a region")
        if self.kubernetes_versions.default not in self.kubernetes_versions.supported:
            raise ValueError("default Kubernetes version is not supported")
        slas = {d.id for d in self.sla_documents}
        for s in self.skus:
            if set(s.regions) - set(region_ids):
                raise ValueError(f"sku {s.id}: unknown regions {sorted(set(s.regions) - set(region_ids))}")
            if s.sla and s.sla not in slas:
                raise ValueError(f"sku {s.id}: unknown SLA document {s.sla}")
        for c in self.cluster_shapes:
            if c.sku not in sku_ids:
                raise ValueError(f"shape {c.id}: unknown sku {c.sku}")
        return self

    # Lookups used by the services.
    def sku(self, sku_id: str) -> Sku | None:
        return next((s for s in self.skus if s.id == sku_id), None)

    def region(self, region_id: str) -> Region | None:
        return next((r for r in self.regions if r.id == region_id), None)

    def shape(self, shape_id: str) -> ClusterShape | None:
        return next((c for c in self.cluster_shapes if c.id == shape_id), None)

    def sla(self, sla_id: str) -> SlaDocument | None:
        return next((d for d in self.sla_documents if d.id == sla_id), None)

    def by_billing_sku(self, billing_sku: str) -> Sku | None:
        return next((s for s in self.skus if s.billing_sku == billing_sku), None)


def checksum(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def lock_path(path: Path) -> Path:
    return path.with_suffix(".lock")


def parse(raw: bytes, expected_checksum: str | None = None) -> Catalogue:
    """Validate a catalogue file's bytes. Raises CatalogueError on any problem: the catalogue then refuses to load."""
    digest = checksum(raw)
    if expected_checksum is not None and expected_checksum != digest:
        raise CatalogueError(f"catalogue checksum {digest[:12]} does not match the lock {expected_checksum[:12]}: "
                             "raise the version, update the lock and have the change reviewed")
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as e:
        raise CatalogueError(f"catalogue is not valid YAML: {e}") from e
    if not isinstance(data, dict):
        raise CatalogueError("catalogue must be a mapping")
    if "checksum" in data:
        raise CatalogueError("checksum is computed by the loader and must not be in the file")
    try:
        return Catalogue(**data, checksum=digest)
    except ValidationError as e:
        raise CatalogueError(f"catalogue is invalid: {e}") from e


def load(path: Path | str | None = None) -> Catalogue:
    path = Path(path or config.SKU_CATALOGUE_PATH or DEFAULT_PATH)
    try:
        raw = path.read_bytes()
    except OSError as e:
        raise CatalogueError(f"catalogue not readable: {e}") from e
    lock = lock_path(path)
    expected = lock.read_text().split()[0] if lock.exists() else None
    if expected is None and path == DEFAULT_PATH:
        raise CatalogueError("the catalogue in the repository must have a lock file")
    return parse(raw, expected)


_catalogue: Catalogue | None = None


def get_catalogue() -> Catalogue:
    global _catalogue
    if _catalogue is None:
        _catalogue = load()
    return _catalogue


def set_catalogue(cat: Catalogue | None) -> None:
    """Tests swap the catalogue; None reloads it from the file on next use."""
    global _catalogue
    _catalogue = cat


# SkuAdapter: publishes the catalogue to Rafay SKU Studio (F.4).

class SkuAdapter(Protocol):
    def publish(self, catalogue: Catalogue) -> dict: ...
    def published(self) -> dict | None: ...


class MockSkuStudio:
    """Records the published catalogue version, as SKU Studio would hold it."""

    def __init__(self) -> None:
        self.history: list[dict] = []

    def publish(self, catalogue):
        record = {"version": catalogue.version, "checksum": catalogue.checksum,
                  "skus": sorted(s.id for s in catalogue.skus if s.status != "retired")}
        if not self.history or self.history[-1]["checksum"] != catalogue.checksum:   # idempotent
            self.history.append(record)
        return self.history[-1]

    def published(self):
        return self.history[-1] if self.history else None


class NotBuiltRafaySkuStudio:
    def __getattr__(self, name):
        raise NotImplementedError("Rafay SKU Studio adapter is blocked until Rafay supplies its SKU Studio (PaaS Studio) "
                                  "API reference (SPEC.md 17.7)")


_sku_adapter = None


def get_sku_adapter() -> SkuAdapter:
    global _sku_adapter
    if _sku_adapter is None:
        _sku_adapter = MockSkuStudio() if config.SKU_ADAPTER == "mock" else NotBuiltRafaySkuStudio()
    return _sku_adapter


def reset() -> None:
    global _sku_adapter
    _sku_adapter = None
    set_catalogue(None)


if __name__ == "__main__":
    if sys.argv[1:] == ["lock"]:
        raw = DEFAULT_PATH.read_bytes()
        cat = parse(raw)
        lock_path(DEFAULT_PATH).write_text(f"{cat.checksum}  skus.yaml  version {cat.version}\n")
        print(f"locked version {cat.version}: {cat.checksum}")
    else:
        print("usage: python -m app.products.platform.catalogue lock")
