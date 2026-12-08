"""OrchestrationAdapter (SPEC.md 15.7). The mock stands in for Rafay."""
import time
import uuid
from typing import Protocol

from .. import config


class OrchestrationAdapter(Protocol):
    def create_org(self, name: str) -> str: ...
    def create_project(self, org_id: str, name: str) -> str: ...
    def create_cluster(self, org_id: str, name: str, type: str, gpu_type: str, gpu_count: int) -> str: ...
    def attach_cluster(self, project_id: str, cluster_id: str, namespace: str) -> None: ...
    def publish_skus(self, project_id: str, service_keys: list[str]) -> None: ...
    def set_quota(self, project_id: str, gpus: int) -> None: ...
    def bind_group(self, project_id: str, principal: str, role: str) -> None: ...
    def unbind_group(self, project_id: str, principal: str, role: str) -> None: ...
    def allocate_bare_metal(self, org_id: str, project_id: str, allocation_id: str, gpu_type: str, nodes: int,
                            host_ids: list[str] | None = None, term: str = "on_demand") -> str: ...
    def accept_bare_metal(self, external_id: str, accepted_at: float) -> None: ...
    def replace_bare_metal_host(self, external_id: str, old_host_id: str, new_host_id: str | None) -> None: ...
    def release_bare_metal(self, external_id: str) -> None: ...


class MockOrchestration:
    """Records calls so tests can assert on them. Every method is idempotent.

    Bare-metal allocations keep, per host, the interval each host served the allocation (`bare_metal`). Metering starts
    at the acceptance time (programme B.5, E5) and stops at release or when break-fix swaps a host out (B.9). The bare
    metal product reports these intervals as node-seconds (app/products/baremetal/metering.py), the way Rafay Usage
    Metering would, with no GPU metrics involved (SPEC.md 16.4)."""

    def __init__(self, clock=time.time) -> None:
        self.calls: list[tuple] = []
        self.clock = clock
        self.bare_metal: dict[str, dict] = {}

    def _rec(self, *call) -> None:
        self.calls.append(call)

    def create_org(self, name):
        self._rec("create_org", name)
        return "rafay-org-" + uuid.uuid5(uuid.NAMESPACE_DNS, name).hex[:8]

    def create_project(self, org_id, name):
        self._rec("create_project", org_id, name)
        return "rafay-proj-" + uuid.uuid5(uuid.NAMESPACE_DNS, f"{org_id}/{name}").hex[:8]

    def create_cluster(self, org_id, name, type, gpu_type, gpu_count):
        self._rec("create_cluster", org_id, name, type, gpu_type, gpu_count)
        return "rafay-cluster-" + uuid.uuid5(uuid.NAMESPACE_DNS, f"{org_id}/{name}").hex[:8]

    def attach_cluster(self, project_id, cluster_id, namespace):
        self._rec("attach_cluster", project_id, cluster_id, namespace)

    def publish_skus(self, project_id, service_keys):
        self._rec("publish_skus", project_id, tuple(sorted(service_keys)))

    def set_quota(self, project_id, gpus):
        self._rec("set_quota", project_id, gpus)

    def bind_group(self, project_id, principal, role):
        self._rec("bind_group", project_id, principal, role)

    def unbind_group(self, project_id, principal, role):
        self._rec("unbind_group", project_id, principal, role)

    def allocate_bare_metal(self, org_id, project_id, allocation_id, gpu_type, nodes, host_ids=None, term="on_demand"):
        self._rec("allocate_bare_metal", org_id, project_id, allocation_id, gpu_type, nodes)
        external_id = "rafay-bm-" + allocation_id[:8]
        hosts = host_ids or [f"{allocation_id[:8]}-node-{i}" for i in range(nodes)]
        now = self.clock()
        self.bare_metal.setdefault(external_id, {
            "organisation_id": org_id, "project_id": project_id, "allocation_id": allocation_id, "gpu_type": gpu_type,
            "term": term, "accepted_at": None, "released_at": None,
            "hosts": [{"host_id": h, "start": now, "end": None} for h in hosts]})
        return external_id

    def accept_bare_metal(self, external_id, accepted_at):
        """Billing starts here: no node-second before the acceptance time is reported (B.5)."""
        self._rec("accept_bare_metal", external_id)
        a = self.bare_metal.get(external_id)
        if a is not None and a["accepted_at"] is None:
            a["accepted_at"] = accepted_at

    def replace_bare_metal_host(self, external_id, old_host_id, new_host_id):
        self._rec("replace_bare_metal_host", external_id, old_host_id, new_host_id)
        a = self.bare_metal.get(external_id)
        if a is None:
            return
        now = self.clock()
        for h in a["hosts"]:
            if h["host_id"] == old_host_id and h["end"] is None:
                h["end"] = now
        if new_host_id and not any(h["host_id"] == new_host_id and h["end"] is None for h in a["hosts"]):
            a["hosts"].append({"host_id": new_host_id, "start": now, "end": None})

    def release_bare_metal(self, external_id):
        self._rec("release_bare_metal", external_id)
        a = self.bare_metal.get(external_id)
        if a is not None and a["released_at"] is None:
            a["released_at"] = now = self.clock()
            for h in a["hosts"]:
                if h["end"] is None:
                    h["end"] = now


class RafayOrchestration:
    def __getattr__(self, name):
        raise NotImplementedError("Rafay adapter is blocked until Rafay supplies its API reference (SPEC.md 17.7)")


_instance = None


def get_orchestration() -> OrchestrationAdapter:
    global _instance
    if _instance is None:
        _instance = MockOrchestration() if config.ORCHESTRATION_ADAPTER == "mock" else RafayOrchestration()
    return _instance
