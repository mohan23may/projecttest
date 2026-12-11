"""ServingAdapter (SPEC.md section 7). The mock stands in for Rafay Token Factory and KServe."""
import hashlib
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


class LoraLimitError(ValueError):
    """The deployment already holds `max_loras` adapters (vLLM --max-loras); unload one first."""


class VllmLoraAdmin:
    """Runtime LoRA updating on a vLLM deployment (served with VLLM_ALLOW_RUNTIME_LORA_UPDATING=True and --enable-lora):
    `POST /v1/load_lora_adapter {"lora_name", "lora_path"}` and `POST /v1/unload_lora_adapter {"lora_name"}`; loaded
    adapters are listed by `GET /v1/models` as models whose `parent` is the base. The console keeps at most
    `max_loras` adapters per deployment so none is evicted from the GPU batch."""

    def __init__(self, client, max_loras: int | None = None) -> None:
        self.client = client          # httpx.Client with base_url at the deployment's OpenAI-compatible server
        self.max_loras = config.VLLM_MAX_LORAS if max_loras is None else max_loras

    def loaded(self) -> list[str]:
        r = self.client.get("/v1/models")
        r.raise_for_status()
        return [m["id"] for m in r.json().get("data", []) if m.get("parent")]

    def load(self, name: str, path: str) -> None:
        names = self.loaded()
        if name not in names and len(names) >= self.max_loras:
            raise LoraLimitError(f"{len(names)} adapters are loaded; the deployment holds at most {self.max_loras}")
        r = self.client.post("/v1/load_lora_adapter", json={"lora_name": name, "lora_path": path})
        if r.status_code != 200:
            raise ValueError(f"vLLM refused to load {name}: {r.status_code} {r.text[:200]}")

    def unload(self, name: str) -> None:
        r = self.client.post("/v1/unload_lora_adapter", json={"lora_name": name})
        if r.status_code not in (200, 404):
            raise ValueError(f"vLLM refused to unload {name}: {r.status_code} {r.text[:200]}")


PREFIX_BLOCK = 4          # tokens per prefix-cache block in the mock engine (vLLM uses 16)
DAY = 86400


class MockServing:
    """Endpoints are ready as soon as they exist. LoRA routes are loaded onto a deployment of their base model.

    It also plays the engine (vLLM) for the gateway's data plane: a prefix cache per deployment (A1.14) holding only
    hashes of token blocks, never text, and token counters labelled with organisation, project and resource, as the
    engine's Prometheus counters would be (SPEC.md 16.4). The reconciliation compares those counters with the ledger
    (A1.5, tests E6 and P10).
    """

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.endpoints: dict[str, dict] = {}
        self.clock = time.time
        self.prefix_cache: dict[str, set[str]] = {}            # deployment -> hashes of cached prefix blocks
        self.counters: dict[tuple, dict[str, int]] = {}         # (org, project, resource, day) -> meter -> tokens
        self.adapters: dict[str, dict[str, str]] = {}           # external id -> adapter name -> artifact uri (A1.21)
        self.max_loras = config.VLLM_MAX_LORAS                  # vLLM --max-loras

    # ---- engine (data plane) ----

    def engine_count(self, labels: tuple, n_in: int, cached: int, n_out: int) -> None:
        day = int(self.clock() // DAY * DAY)
        c = self.counters.setdefault((*labels, day), {"input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0})
        c["input_tokens"] += n_in
        c["cache_read_input_tokens"] += cached
        c["output_tokens"] += n_out

    def engine_run(self, deployment: str, labels: tuple, tokens: list[str], n_out: int, cache: bool = True,
                   salt: str | None = None) -> int:
        """Runs one request through the mock engine and returns the prompt tokens read from the prefix cache. Like
        vLLM's automatic prefix caching, only whole blocks are reused, and at least one token is always computed.
        A `cache_salt` goes into the first block's hash, as vLLM adds it to the first block's extra keys (v0.35.0
        vllm/v1/core/kv_cache_utils.py:699-709), so requests with
        different salts never share blocks."""
        cached = 0
        if cache and tokens:
            store = self.prefix_cache.setdefault(deployment, set())
            hits, h = True, hashlib.sha256()
            if salt:
                h.update(("salt:" + salt + "\x1e").encode())
            for end in range(PREFIX_BLOCK, len(tokens) + 1, PREFIX_BLOCK):
                h.update(("\x1f".join(tokens[end - PREFIX_BLOCK:end]) + "\x1e").encode())
                digest = h.copy().hexdigest()
                if hits and digest in store:
                    cached = end
                else:
                    hits = False
                    store.add(digest)
            cached = min(cached, len(tokens) - 1)
        self.engine_count(labels, len(tokens) - cached, cached, n_out)
        return cached

    def token_counters(self, organisation_id: str, start: float, end: float) -> dict[tuple, dict[str, int]]:
        """(project, resource) -> meter -> tokens over whole UTC days in [start, end), for one organisation."""
        out: dict[tuple, dict[str, int]] = {}
        for (org, project, resource, day), c in self.counters.items():
            if org != organisation_id or not start <= day < end:
                continue
            acc = out.setdefault((project, resource), {"input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0})
            for k, v in c.items():
                acc[k] += v
        return out

    def load_adapter(self, external_id: str, name: str, artifact_uri: str) -> None:
        """Loads a LoRA adapter onto a running deployment (vLLM `/v1/load_lora_adapter`)."""
        if external_id not in self.endpoints or self.endpoints[external_id]["deleted"]:
            raise ValueError("deployment not found")
        held = self.adapters.get(external_id, {})
        if name not in held and len(held) >= self.max_loras:
            raise LoraLimitError(f"{len(held)} adapters are loaded; the deployment holds at most {self.max_loras}")
        self.calls.append(("load_adapter", external_id, name, artifact_uri))
        self.adapters.setdefault(external_id, {})[name] = artifact_uri

    def unload_adapter(self, external_id: str, name: str) -> None:
        self.calls.append(("unload_adapter", external_id, name))
        self.adapters.get(external_id, {}).pop(name, None)

    def loaded_adapters(self, external_id: str) -> dict[str, str]:
        return dict(self.adapters.get(external_id, {}))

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

    def scale(self, external_id, min_replicas: int, max_replicas: int) -> None:
        """Autoscaling bounds for an endpoint (programme A1.16); min 0 means scale to zero when idle."""
        self.calls.append(("scale", external_id, min_replicas, max_replicas))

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
