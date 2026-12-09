"""Adapters for Project C, platform. Each has a mock (the default) and a NotBuilt class for the partner system.

- ClusterAdapter (C.2, C.7, C.12, E4, E10): Rafay cluster lifecycle. The mock keeps a resource inventory (control
  plane, nodes, load balancer, volumes) so tests can prove that delete leaves nothing behind, and it can fail a node
  or a region so the failure drill can measure recovery on the mock clock.
- InstanceAdapter (C.4, C.8): Rafay GPU instances and KubeVirt virtual machines, whole or fractional GPUs.
- EnclaveAdapter (C.13): VAST DataEnclave confidential workloads with attestation evidence.
- PlatformMockBilling: the mock billing platform (app.adapters.billing.MockBilling) plus billing accounts (E1),
  catalogue list prices for platform SKUs, subscriptions and issued invoices (E9). Installed in place of MockBilling
  when BILLING_ADAPTER=mock; behaviour for existing SKUs is unchanged.

The mocks record the times of every change on their clock; the metering sources (`usage_lines`) report usage from
them the way Rafay Usage Metering would. Routers never count usage.
"""
import hashlib
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Protocol

from ... import config
from ...adapters import billing as base_billing
from ...adapters.metering import UsageLine, split_by_day

# ---------------------------------------------------------------- clusters


class ClusterAdapter(Protocol):
    def create(self, org_id: str, cluster_id: str, spec: dict) -> str: ...
    def scale(self, external_id: str, nodes: int) -> None: ...
    def upgrade(self, external_id: str, version: str) -> None: ...
    def rollback(self, external_id: str) -> None: ...
    def failover(self, external_id: str, region: str) -> None: ...
    def delete(self, external_id: str) -> None: ...
    def status(self, external_id: str) -> dict: ...


class MockClusters:
    """Plays Rafay's cluster lifecycle. Operations take `op_seconds` on the clock; failed nodes are replaced after
    `repair_seconds`. `fail_next_upgrade` makes the next upgrade fail so rollback can be tested (C.7)."""

    def __init__(self, clock=time.time, op_seconds: float | None = None, repair_seconds: float | None = None) -> None:
        self.clock = clock
        self.op_seconds = config.MOCK_CLUSTER_OP_SECONDS if op_seconds is None else op_seconds
        self.repair_seconds = config.MOCK_NODE_REPAIR_SECONDS if repair_seconds is None else repair_seconds
        self.clusters: dict[str, dict] = {}
        self.inventory: dict[str, dict] = {}      # resource id -> {kind, cluster, region}
        self.down_regions: set[str] = set()
        self.fail_next_upgrade = False
        self.calls: list[tuple] = []

    # resources
    def _add(self, ext: str, kind: str) -> str:
        rid = f"{kind}-{uuid.uuid4().hex[:8]}"
        self.inventory[rid] = {"kind": kind, "cluster": ext, "region": self.clusters[ext]["region"]}
        return rid

    def _remove_all(self, ext: str) -> None:
        for rid in [r for r, v in self.inventory.items() if v["cluster"] == ext]:
            del self.inventory[rid]

    def _build(self, ext: str) -> None:
        c = self.clusters[ext]
        c["control_plane"] = self._add(ext, "control-plane")
        c["lb"] = self._add(ext, "load-balancer")
        c["volume"] = self._add(ext, "volume")
        c["nodes"] = {self._add(ext, "node"): None for _ in range(c["node_count"])}   # node id -> failed_at

    def _segment(self, c: dict, now: float) -> None:
        """Close the open usage segment and start one with the current node count (if the cluster still exists)."""
        if c["segments"] and c["segments"][-1][1] is None:
            c["segments"][-1][1] = now
        if c["status"] != "deleted":
            c["segments"].append([now, None, c["node_count"]])

    def _begin(self, c: dict, status: str, **after) -> None:
        if c["status"] not in ("ready", "upgrade_failed", "degraded", "unavailable") or c["op"]:
            raise RuntimeError(f"cluster is {c['status']}")
        c["status"], c["op"] = status, {"until": self.clock() + self.op_seconds, "after": after}

    def create(self, org_id, cluster_id, spec):
        self.calls.append(("create", org_id, cluster_id, spec["region"]))
        ext = "rafay-cl-" + cluster_id[:8]
        if ext in self.clusters:                       # idempotent retry
            return ext
        now = self.clock()
        self.clusters[ext] = {"org": org_id, "cluster_id": cluster_id, "project_id": spec["project_id"],
                              "service_key": spec["service_key"], "billing_sku": spec["billing_sku"],
                              "gpu_type": spec["gpu_type"], "gpus_per_node": spec["gpus_per_node"],
                              "node_count": spec["nodes"], "region": spec["region"],
                              "control_plane_region": spec["control_plane_region"], "version": spec["version"],
                              "previous_version": None, "status": "provisioning",
                              "op": {"until": now + self.op_seconds, "after": {}}, "incidents": [], "segments": []}
        self._build(ext)
        self._segment(self.clusters[ext], now)
        return ext

    def scale(self, ext, nodes):
        self.calls.append(("scale", ext, nodes))
        c = self._get(ext)
        self._begin(c, "scaling")
        now = self.clock()
        while len(c["nodes"]) < nodes:
            c["nodes"][self._add(ext, "node")] = None
        for rid in list(c["nodes"])[nodes:]:
            del c["nodes"][rid]
            del self.inventory[rid]
        c["node_count"] = nodes
        self._segment(c, now)

    def upgrade(self, ext, version):
        self.calls.append(("upgrade", ext, version))
        c = self._get(ext)
        fail, self.fail_next_upgrade = self.fail_next_upgrade, False
        self._begin(c, "upgrading", version=version, fail=fail)

    def rollback(self, ext):
        self.calls.append(("rollback", ext))
        c = self._get(ext)
        if c["status"] == "upgrade_failed":             # a failed upgrade: restore the running version
            self._begin(c, "rolling_back", version=c["version"], rollback=True, keep_previous=True)
            return
        if not c["previous_version"]:
            raise RuntimeError("no previous version to roll back to")
        self._begin(c, "rolling_back", version=c["previous_version"], rollback=True)

    def failover(self, ext, region):
        """Rebuild the cluster in another region and remove what was in the old one (C.12)."""
        self.calls.append(("failover", ext, region))
        c = self._get(ext)
        old = c["region"]
        self._remove_all(ext)
        c["region"] = region
        if c["control_plane_region"] == old:
            c["control_plane_region"] = region
        self._build(ext)
        c["op"] = None
        self._begin(c, "failing_over")
        for i in c["incidents"]:
            if i["kind"] == "region_outage" and i["recovered_at"] is None:
                i["recovered_at"] = c["op"]["until"]

    def delete(self, ext):
        self.calls.append(("delete", ext))
        c = self.clusters.get(ext)
        if c is None or c["status"] == "deleted":
            return
        self._remove_all(ext)
        c["status"], c["op"], c["nodes"] = "deleted", None, {}
        self._segment(c, self.clock())

    def _get(self, ext) -> dict:
        c = self.clusters.get(ext)
        if c is None or c["status"] == "deleted":
            raise KeyError(ext)
        self._tick(c)
        return c

    def _tick(self, c: dict) -> None:
        """Advance the cluster to the mock clock: finish operations, replace failed nodes."""
        now = self.clock()
        op = c["op"]
        if op and now >= op["until"]:
            c["op"] = None
            after = op["after"]
            if "version" in after and after.get("fail"):
                c["status"] = "upgrade_failed"
            else:
                if "version" in after and not after.get("keep_previous"):
                    c["previous_version"] = None if after.get("rollback") else c["version"]
                    c["version"] = after["version"]
                c["status"] = "ready"
        ext = next(k for k, v in self.clusters.items() if v is c)
        for rid, failed_at in list(c["nodes"].items()):
            if failed_at is not None and now >= failed_at + self.repair_seconds:
                del c["nodes"][rid]
                del self.inventory[rid]
                c["nodes"][self._add(ext, "node")] = None
                for i in c["incidents"]:
                    if i["resource"] == rid and i["recovered_at"] is None:
                        i["recovered_at"] = failed_at + self.repair_seconds
        if c["status"] == "degraded" and all(v is None for v in c["nodes"].values()):
            c["status"] = "ready"
        if c["region"] in self.down_regions and c["status"] not in ("deleted", "failing_over"):
            c["status"] = "unavailable"
        elif c["status"] == "unavailable":
            c["status"] = "ready"
            for i in c["incidents"]:
                if i["kind"] == "region_outage" and i["recovered_at"] is None:
                    i["recovered_at"] = now

    def status(self, ext):
        c = self.clusters.get(ext)
        if c is None:
            return {"status": "deleted"}
        if c["status"] != "deleted":
            self._tick(c)
        return {"status": c["status"], "version": c["version"], "previous_version": c["previous_version"],
                "busy_until": c["op"]["until"] if c["op"] else None, "nodes": len(c["nodes"]), "failed_nodes": sum(1 for v in c["nodes"].values() if v is not None),
                "region": c["region"], "control_plane_region": c["control_plane_region"],
                "incidents": [dict(i) for i in c["incidents"]]}

    # failure drills (E10); mock only
    def fail_node(self, ext) -> str:
        c = self._get(ext)
        rid = next(r for r, v in c["nodes"].items() if v is None)
        now = self.clock()
        c["nodes"][rid] = now
        c["status"] = "degraded" if c["status"] == "ready" else c["status"]
        c["incidents"].append({"kind": "node_failure", "resource": rid, "detected_at": now, "recovered_at": None})
        return rid

    def fail_region(self, region: str) -> None:
        self.down_regions.add(region)
        now = self.clock()
        for c in self.clusters.values():
            if c["region"] == region and c["status"] != "deleted":
                c["incidents"].append({"kind": "region_outage", "resource": region, "detected_at": now, "recovered_at": None})
                self._tick(c)

    def restore_region(self, region: str) -> None:
        self.down_regions.discard(region)

    def orphans(self) -> list[str]:
        """Inventory items that belong to no live cluster (E4: must be empty)."""
        live = {k for k, v in self.clusters.items() if v["status"] != "deleted"}
        return [r for r, v in self.inventory.items() if v["cluster"] not in live]

    def usage_lines(self, org_id: str, start: float, end: float) -> list[UsageLine]:
        """Node GPU time per cluster, as Rafay Usage Metering would report it."""
        out = []
        for c in self.clusters.values():
            if c["org"] != org_id:
                continue
            for seg_start, seg_end, nodes in c["segments"]:
                for a, b in split_by_day(seg_start, seg_end if seg_end is not None else self.clock(), start, end):
                    gpus = nodes * c["gpus_per_node"]
                    if gpus:
                        out.append(UsageLine(org_id, c["project_id"], c["service_key"], c["cluster_id"], "gpu_seconds",
                                             (b - a) * gpus, "GPU-seconds", c["billing_sku"], _dt(a), _dt(b)))
        return out


class NotBuiltRafayClusters:
    def __getattr__(self, name):
        raise NotImplementedError("Rafay cluster lifecycle adapter is blocked until Rafay supplies its API reference "
                                  "(SPEC.md 17.7)")


# ---------------------------------------------------------------- instances


class InstanceAdapter(Protocol):
    def launch(self, org_id: str, project_id: str, instance_id: str, spec: dict) -> str: ...
    def release(self, external_id: str) -> None: ...
    def preempt(self, external_id: str) -> None: ...
    def status(self, external_id: str) -> dict: ...


class MockInstances:
    """Plays Rafay GPU instances and KubeVirt VMs (`kind` vm). Fractional SKUs share a GPU (MIG or time slicing)."""

    def __init__(self, clock=time.time) -> None:
        self.clock = clock
        self.instances: dict[str, dict] = {}

    def launch(self, org_id, project_id, instance_id, spec):
        ext = ("kubevirt-vm-" if spec["kind"] == "vm" else "rafay-inst-") + instance_id[:8]
        self.instances.setdefault(ext, {"org": org_id, "project_id": project_id, "instance_id": instance_id, **spec,
                                        "started_at": self.clock(), "ended_at": None, "status": "running"})
        return ext

    def _end(self, ext, status):
        i = self.instances.get(ext)
        if i is not None and i["ended_at"] is None:
            i["ended_at"], i["status"] = self.clock(), status

    def release(self, ext):
        self._end(ext, "released")

    def preempt(self, ext):
        self._end(ext, "preempted")

    def status(self, ext):
        i = self.instances.get(ext)
        return {"status": i["status"] if i else "unknown"}

    def usage_lines(self, org_id, start, end):
        out = []
        for i in self.instances.values():
            if i["org"] != org_id:
                continue
            gpus = i["gpus"] * i["gpu_fraction"]
            for a, b in split_by_day(i["started_at"], i["ended_at"] or self.clock(), start, end):
                out.append(UsageLine(org_id, i["project_id"], "gpu_instances", i["instance_id"], "gpu_seconds",
                                     (b - a) * gpus, "GPU-seconds", i["billing_sku"], _dt(a), _dt(b)))
        return out


class NotBuiltRafayInstances:
    def __getattr__(self, name):
        raise NotImplementedError("Rafay GPU instance and KubeVirt adapter is blocked until Rafay supplies its API "
                                  "reference (SPEC.md 17.7)")


# ---------------------------------------------------------------- confidential AI enclaves


class EnclaveAdapter(Protocol):
    def create(self, org_id: str, project_id: str, enclave_id: str, region: str) -> str: ...
    def attest(self, external_id: str, nonce: str) -> dict: ...
    def delete(self, external_id: str) -> None: ...


class MockEnclaves:
    """Plays VAST DataEnclave. Attestation evidence is a mock report: a measurement of the enclave image and the
    caller's nonce, so a verifier can check freshness. No secrets are produced or stored."""

    def __init__(self, clock=time.time) -> None:
        self.clock = clock
        self.enclaves: dict[str, dict] = {}

    def create(self, org_id, project_id, enclave_id, region):
        ext = "vast-enclave-" + enclave_id[:8]
        self.enclaves.setdefault(ext, {"org": org_id, "project_id": project_id, "region": region, "deleted": False,
                                       "measurement": hashlib.sha256(f"enclave-image/{enclave_id}".encode()).hexdigest()})
        return ext

    def attest(self, ext, nonce):
        e = self.enclaves[ext]
        if e["deleted"]:
            raise KeyError(ext)
        report = f"{e['measurement']}|{nonce}|{e['region']}"
        return {"format": "mock-confidential-computing-report", "verifier": "mock", "measurement": e["measurement"],
                "nonce": nonce, "region": e["region"], "issued_at": _dt(self.clock()).isoformat(),
                "report_digest": hashlib.sha256(report.encode()).hexdigest(), "verified": True}

    def delete(self, ext):
        if ext in self.enclaves:
            self.enclaves[ext]["deleted"] = True


class NotBuiltVastEnclaves:
    def __getattr__(self, name):
        raise NotImplementedError("VAST DataEnclave adapter waits on VAST general availability and its API reference "
                                  "(programme C.13)")


# ---------------------------------------------------------------- billing platform (mock extension)


class PlatformMockBilling(base_billing.MockBilling):
    """MockBilling plus what Project C needs from the billing platform: accounts with the tenant id (E1), list
    prices for platform SKUs taken from the catalogue's price references, subscriptions for marketplace purchases,
    and invoices issued from its own rated lines (E9). Prices of the existing SKUs are not changed."""

    def __init__(self) -> None:
        super().__init__()
        self.accounts: dict[str, dict] = {}       # tenant id -> account
        self.subscriptions: list[dict] = []
        self.issued: dict[str, list[dict]] = {}   # tenant id -> invoices
        self.drop_skus: set[str] = set()          # test hook: rate nothing for these SKUs (a billing-side gap)

    def create_account(self, tenant_id: str, name: str, billing_mode: str, rafay_org_id: str | None) -> dict:
        self.accounts.setdefault(tenant_id, {"account_id": "ba-" + tenant_id, "tenant_id": tenant_id, "name": name,
                                             "billing_mode": billing_mode, "rafay_org_id": rafay_org_id})
        return self.accounts[tenant_id]

    def account(self, tenant_id: str) -> dict | None:
        return self.accounts.get(tenant_id)

    def add_subscription(self, tenant_id: str, sku: str, price: Decimal, order_id: str) -> None:
        self.subscriptions.append({"tenant_id": tenant_id, "sku": sku, "monthly_price": price, "order_id": order_id})

    def _list_price(self, sku):
        from .catalogue import get_catalogue
        s = get_catalogue().by_billing_sku(sku)
        known = sku in base_billing.MOCK_PRICES or sku.endswith((".serving", ".training", ".bare_metal"))
        if s is None or known:
            return super()._list_price(sku)
        if s.unit == "GPU-hour":
            return base_billing.Price(sku, "GPU-hour", Decimal(s.list_price), 3600, base_billing.CURRENCY, None, "gpu_seconds")
        return base_billing.Price(sku, s.unit, Decimal(s.list_price), 1, base_billing.CURRENCY, None, "subscription")

    def prices(self, org_id):
        out = super().prices(org_id)
        if org_id is None:
            from .catalogue import get_catalogue
            have = {p.sku for p in out}
            extra = sorted({s.billing_sku for s in get_catalogue().skus if s.unit == "GPU-hour"} - have)
            out += [self._list_price(sku) for sku in extra]
        return out

    def rated_lines(self, org_id, start, end):
        return [r for r in super().rated_lines(org_id, start, end) if r.line.sku not in self.drop_skus]

    def issue_invoice(self, org_id: str, start: datetime, end: datetime) -> dict:
        """Issue (or re-issue) the invoice for a period from the platform's own rated lines."""
        by_sku: dict[str, dict] = {}
        for r in self.rated_lines(org_id, start, end):
            row = by_sku.setdefault(r.line.sku, {"sku": r.line.sku, "quantity": Decimal("0"), "amount": Decimal("0")})
            row["quantity"] += Decimal(str(r.line.quantity))
            row["amount"] += r.amount
        lines = [{"sku": k, "quantity": str(v["quantity"]), "amount": str(v["amount"])} for k, v in sorted(by_sku.items())]
        total = sum((v["amount"] for v in by_sku.values()), Decimal("0"))
        inv = {"invoice_id": f"inv-{org_id[:8]}-{start.date().isoformat()}-{end.date().isoformat()}", "tenant_id": org_id,
               "period_start": start.isoformat(), "period_end": end.isoformat(), "currency": base_billing.CURRENCY,
               "lines": lines, "total": str(total)}
        issued = [i for i in self.issued.get(org_id, []) if i["invoice_id"] != inv["invoice_id"]]
        self.issued[org_id] = issued + [inv]
        return inv

    def invoices(self, org_id):
        return list(self.issued.get(org_id, []))


# ---------------------------------------------------------------- singletons


def _dt(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, timezone.utc)


_clusters = _instances = _enclaves = None


def get_clusters() -> ClusterAdapter:
    global _clusters
    if _clusters is None:
        _clusters = MockClusters() if config.CLUSTER_ADAPTER == "mock" else NotBuiltRafayClusters()
    return _clusters


def get_instances() -> InstanceAdapter:
    global _instances
    if _instances is None:
        _instances = MockInstances() if config.INSTANCE_ADAPTER == "mock" else NotBuiltRafayInstances()
    return _instances


def get_enclaves() -> EnclaveAdapter:
    global _enclaves
    if _enclaves is None:
        _enclaves = MockEnclaves() if config.ENCLAVE_ADAPTER == "mock" else NotBuiltVastEnclaves()
    return _enclaves


def install_billing() -> None:
    """Use PlatformMockBilling as the mock billing platform. Only replaces an unconfigured mock."""
    if config.BILLING_ADAPTER == "mock" and (base_billing._instance is None or
                                             (type(base_billing._instance) is base_billing.MockBilling
                                              and not base_billing._instance.contract_prices)):
        base_billing._instance = PlatformMockBilling()


def get_platform_billing():
    """The billing platform with the platform extensions (accounts, invoices). NotBuilt for real platforms."""
    install_billing()
    return base_billing.get_billing()


def compute_source(org_id: str, start: float, end: float) -> list[UsageLine]:
    """Registered with the mock metering system: cluster and instance GPU time from the mocks above."""
    out = []
    for adapter in (_clusters, _instances):
        if adapter is not None and hasattr(adapter, "usage_lines"):
            out.extend(adapter.usage_lines(org_id, start, end))
    return out


def reset() -> None:
    global _clusters, _instances, _enclaves
    _clusters = _instances = _enclaves = None
