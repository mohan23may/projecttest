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
    def allocate_bare_metal(self, org_id: str, project_id: str, allocation_id: str, gpu_type: str, nodes: int) -> str: ...
    def release_bare_metal(self, external_id: str) -> None: ...


class MockOrchestration:
    """Records calls so tests can assert on them. Every method is idempotent.

    Bare-metal allocations keep their lifecycle times, which the mock metering reports as node-seconds the way Rafay
    Usage Metering would (no GPU metrics involved, SPEC.md 16.4)."""

    def __init__(self, clock=time.time) -> None:
        self.calls: list[tuple] = []
        self.clock = clock
        self.allocations: dict[str, dict] = {}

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

    def allocate_bare_metal(self, org_id, project_id, allocation_id, gpu_type, nodes):
        self._rec("allocate_bare_metal", org_id, project_id, allocation_id, gpu_type, nodes)
        external_id = "rafay-bm-" + allocation_id[:8]
        self.allocations.setdefault(external_id, {"organisation_id": org_id, "project_id": project_id,
                                                  "allocation_id": allocation_id, "gpu_type": gpu_type, "nodes": nodes,
                                                  "allocated_at": self.clock(), "released_at": None})
        return external_id

    def release_bare_metal(self, external_id):
        self._rec("release_bare_metal", external_id)
        a = self.allocations.get(external_id)
        if a is not None and a["released_at"] is None:
            a["released_at"] = self.clock()


class RafayOrchestration:
    def __getattr__(self, name):
        raise NotImplementedError("Rafay adapter is blocked until Rafay supplies its API reference (SPEC.md 17.7)")


_instance = None


def get_orchestration() -> OrchestrationAdapter:
    global _instance
    if _instance is None:
        _instance = MockOrchestration() if config.ORCHESTRATION_ADAPTER == "mock" else RafayOrchestration()
    return _instance
