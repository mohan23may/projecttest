"""ServingAdapter (SPEC.md section 7). The mock stands in for Rafay Token Factory and KServe."""
import time
import uuid
from dataclasses import dataclass, field
from typing import Protocol

from .. import config


@dataclass(frozen=True)
class EndpointSpec:
    endpoint_id: str     # the console's id, so usage can be attributed
    organisation_id: str
    project_id: str
    name: str
    type: str            # serverless | dedicated | batch
    gpu_type: str | None
    gpus_per_replica: int
    min_replicas: int
    max_replicas: int
    engine: str          # vllm | nim
    routing: str         # direct | dynamo (SPEC.md 16.3)


@dataclass(frozen=True)
class Route:
    model_version_id: str
    artifact_uri: str
    kind: str            # full | lora
    base_model: str | None
    traffic_percent: int


@dataclass
class EndpointStatus:
    state: str           # provisioning | ready | failed
    replicas: int = 0
    detail: dict = field(default_factory=dict)


class ServingAdapter(Protocol):
    def create_endpoint(self, spec: EndpointSpec) -> str: ...
    def set_routes(self, external_id: str, routes: list[Route]) -> None: ...
    def status(self, external_id: str) -> EndpointStatus: ...
    def delete(self, external_id: str) -> None: ...


class MockServing:
    """Endpoints are ready as soon as they exist. LoRA routes are loaded onto a deployment of their base model."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.endpoints: dict[str, dict] = {}
        self.clock = time.time

    def create_endpoint(self, spec):
        external_id = "svc-" + uuid.uuid4().hex[:12]
        self.calls.append(("create_endpoint", spec.name, spec.routing))
        self.endpoints[external_id] = {"spec": spec, "routes": [], "deleted": False, "created": self.clock(), "deleted_at": None}
        return external_id

    def set_routes(self, external_id, routes):
        if sum(r.traffic_percent for r in routes) != 100:
            raise ValueError("Routes must total 100 percent")
        for r in routes:
            if r.kind == "lora":
                self.calls.append(("load_adapter", external_id, r.base_model, r.artifact_uri))
        self.calls.append(("set_routes", external_id, tuple((r.model_version_id, r.traffic_percent) for r in routes)))
        self.endpoints[external_id]["routes"] = list(routes)

    def status(self, external_id):
        ep = self.endpoints.get(external_id)
        if ep is None or ep["deleted"]:
            return EndpointStatus("failed", detail={"reason": "not found"})
        return EndpointStatus("ready", replicas=ep["spec"].min_replicas)

    def delete(self, external_id):
        self.calls.append(("delete", external_id))
        if external_id in self.endpoints:
            self.endpoints[external_id]["deleted"] = True
            self.endpoints[external_id]["deleted_at"] = self.clock()


class NotBuiltServing:
    def __init__(self, reason: str) -> None:
        self.reason = reason

    def __getattr__(self, name):
        raise NotImplementedError(self.reason)


_instance = None


def get_serving() -> ServingAdapter:
    global _instance
    if _instance is None:
        if config.SERVING_ADAPTER == "mock":
            _instance = MockServing()
        elif config.SERVING_ADAPTER == "local":
            from .local_runtime import LocalServing
            _instance = LocalServing()
        elif config.SERVING_ADAPTER == "rafay":
            _instance = NotBuiltServing("Rafay Token Factory adapter is blocked until Rafay supplies its API reference (SPEC.md 4)")
        else:
            _instance = NotBuiltServing("KServe adapter is phase 6 (SPEC.md 11)")
    return _instance
