"""Python SDK for the platform's public API, version 1 (programme work package C.10).

    from aicloud import Client
    c = Client("https://api.example.test", token=os.environ["AICLOUD_TOKEN"])
    project = c.projects.create("demo", services=["inference", "models"], gpu_quota=8)
    for ep in c.endpoints.list(project["id"]):          # follows next_cursor for you
        print(ep["name"], ep["status"])

Two credentials, for two planes:
- `token`: a console token (an OIDC access token; `dev:<email>` only on a development API with AUTH_MODE=mock), sent
  as `Authorization: Bearer`. It manages resources.
- `api_key`: a project API key, used only for the inference data plane (`chat`, `batches`), OpenAI-compatible.

Only `httpx` is needed. Pass `http_client=` to reuse a configured `httpx.Client` (proxies, retries, or an in-process
test transport). Every error response becomes an `aicloud.errors.ApiError` subclass.
"""
from __future__ import annotations

import json
import os
from typing import Any, Iterator, Optional, Sequence

import httpx

from . import errors
from .types import (ApiKey, BareMetalAllocation, Batch, Catalogue, ChatCompletion, Cluster, Endpoint, Instance, Model,
                    Project, SlurmCluster, SlurmJob)

API_VERSION = "v1"
__version__ = "0.1.0"


class Client:
    def __init__(self, base_url: Optional[str] = None, token: Optional[str] = None, api_key: Optional[str] = None,
                 *, http_client: Optional[httpx.Client] = None, timeout: float = 30.0) -> None:
        self.base_url = (base_url or os.environ.get("AICLOUD_API_URL") or "http://localhost:8000").rstrip("/")
        self.token = token if token is not None else os.environ.get("AICLOUD_TOKEN")
        self.api_key = api_key if api_key is not None else os.environ.get("AICLOUD_API_KEY")
        self._http = http_client or httpx.Client(timeout=timeout)
        self._owns_http = http_client is None
        self.projects = Projects(self)
        self.models = Models(self)
        self.endpoints = Endpoints(self)
        self.api_keys = ApiKeys(self)
        self.bare_metal = BareMetal(self)
        self.catalogue = CatalogueApi(self)
        self.clusters = Clusters(self)
        self.instances = Instances(self)
        self.slurm = Slurm(self)
        self.serverless = Serverless(self)
        self.batches = Batches(self)
        self.chat = Chat(self)

    # -- plumbing

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> "Client":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _headers(self, data_plane: bool) -> dict[str, str]:
        h = {"User-Agent": f"aicloud-python/{__version__}", "Accept": "application/json"}
        secret = self.api_key if data_plane else self.token
        if data_plane and not secret:
            raise errors.AICloudError("This call needs a project API key: pass api_key= or set AICLOUD_API_KEY")
        if secret:
            h["Authorization"] = f"Bearer {secret}"
        return h

    def request(self, method: str, path: str, *, params: Optional[dict[str, Any]] = None, json_body: Any = None,
                data_plane: bool = False, raw: bool = False, **kwargs: Any) -> Any:
        """Sends one request to `/v1<path>` and returns the parsed JSON (None for 204; the response if raw=True)."""
        url = f"{self.base_url}/{API_VERSION}{path}"
        params = {k: v for k, v in (params or {}).items() if v is not None}
        r = self._http.request(method, url, params=params, json=json_body, headers=self._headers(data_plane), **kwargs)
        if r.status_code >= 400:
            try:
                body: Any = r.json()
            except ValueError:
                body = r.text
            raise errors.from_response(r.status_code, body)
        if raw:
            return r
        if r.status_code == 204 or not r.content:
            return None
        return r.json()

    def paginate(self, path: str, params: Optional[dict[str, Any]] = None, page_size: int = 100) -> Iterator[Any]:
        """Yields every item of a list route. Routes that page return {"items", "next_cursor"}; the cursor is opaque
        and is passed back unchanged. Routes that do not page return a list or {"items"} and are yielded as they are."""
        params = dict(params or {})
        cursor: Optional[str] = None
        while True:
            body = self.request("GET", path, params={**params, "limit": page_size, "cursor": cursor})
            if isinstance(body, list):
                yield from body
                return
            yield from body.get("items", [])
            cursor = body.get("next_cursor")
            if not cursor:
                return

    def organisation(self) -> dict[str, Any]:
        return self.request("GET", "/organisation")


class _Resource:
    def __init__(self, client: Client) -> None:
        self._c = client


def _clean(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if v is not None}


class Projects(_Resource):
    def list(self) -> list[Project]:
        return list(self._c.paginate("/projects"))

    def get(self, project_id: str) -> Project:
        return self._c.request("GET", f"/projects/{project_id}")

    def find(self, name_or_id: str) -> Project:
        """The project with this id or name; NotFound if there is none the caller can see."""
        for p in self.list():
            if name_or_id in (p["id"], p["name"]):
                return p
        raise errors.NotFound(404, "not_found", f"Project {name_or_id} not found")

    def create(self, name: str, *, environment: str = "development", gpu_quota: int = 0,
               monthly_budget: Optional[int] = None, services: Sequence[str] = (), cluster_id: Optional[str] = None,
               new_cluster: Optional[dict[str, Any]] = None, grants: Sequence[dict[str, Any]] = ()) -> Project:
        body = _clean({"name": name, "environment": environment, "gpu_quota": gpu_quota, "monthly_budget": monthly_budget,
                       "services": list(services), "cluster_id": cluster_id, "new_cluster": new_cluster,
                       "grants": list(grants)})
        return self._c.request("POST", "/projects", json_body=body)

    def set_services(self, project_id: str, services: Sequence[str]) -> Project:
        return self._c.request("PUT", f"/projects/{project_id}/services", json_body={"services": list(services)})

    def org_clusters(self) -> list[dict[str, Any]]:
        """Clusters registered to the organisation that a project can attach (`cluster_id` in create)."""
        return self._c.request("GET", "/clusters")


class Models(_Resource):
    def list(self, project_id: str, source: Optional[str] = None) -> list[Model]:
        return list(self._c.paginate("/models", {"project_id": project_id, "source": source}))

    def find(self, project_id: str, name: str) -> Model:
        for m in self.list(project_id):
            if m["name"] == name:
                return m
        raise errors.NotFound(404, "not_found", f"Model {name} not found")


class Endpoints(_Resource):
    def list(self, project_id: str) -> list[Endpoint]:
        return list(self._c.paginate("/endpoints", {"project_id": project_id}))

    def iter(self, project_id: str, page_size: int = 50) -> Iterator[Endpoint]:
        return self._c.paginate("/endpoints", {"project_id": project_id}, page_size)

    def get(self, project_id: str, endpoint_id: str) -> Endpoint:
        return self._c.request("GET", f"/endpoints/{endpoint_id}", params={"project_id": project_id})

    def create(self, project_id: str, name: str, *, type: str = "dedicated", gpu_type: Optional[str] = None,
               gpus_per_replica: int = 1, min_replicas: int = 1, max_replicas: int = 1, engine: str = "vllm",
               routing: Optional[str] = None) -> Endpoint:
        body = _clean({"name": name, "type": type, "gpu_type": gpu_type, "gpus_per_replica": gpus_per_replica,
                       "min_replicas": min_replicas, "max_replicas": max_replicas, "engine": engine, "routing": routing})
        return self._c.request("POST", "/endpoints", params={"project_id": project_id}, json_body=body)

    def deploy(self, project_id: str, endpoint_id: str, model_version_id: str, *, strategy: str = "replace",
               traffic_percent: Optional[int] = None) -> Endpoint:
        body = _clean({"model_version_id": model_version_id, "strategy": strategy, "traffic_percent": traffic_percent})
        return self._c.request("POST", f"/endpoints/{endpoint_id}/deploy", params={"project_id": project_id}, json_body=body)

    def promote(self, project_id: str, endpoint_id: str) -> Endpoint:
        return self._c.request("POST", f"/endpoints/{endpoint_id}/promote", params={"project_id": project_id})

    def rollback(self, project_id: str, endpoint_id: str) -> Endpoint:
        return self._c.request("POST", f"/endpoints/{endpoint_id}/rollback", params={"project_id": project_id})

    def delete(self, project_id: str, endpoint_id: str) -> None:
        self._c.request("DELETE", f"/endpoints/{endpoint_id}", params={"project_id": project_id})


class ApiKeys(_Resource):
    def list(self, project_id: str) -> list[ApiKey]:
        return list(self._c.paginate("/api-keys", {"project_id": project_id}))

    def create(self, project_id: str, name: str, scopes: Sequence[str] = ("inference",)) -> ApiKey:
        """Returns the key with its `secret`. The secret is shown once: keep it in a secret store."""
        return self._c.request("POST", "/api-keys", params={"project_id": project_id},
                               json_body={"name": name, "scopes": list(scopes)})

    def revoke(self, project_id: str, key_id: str) -> None:
        self._c.request("DELETE", f"/api-keys/{key_id}", params={"project_id": project_id})


class BareMetal(_Resource):
    def list(self, project_id: str) -> list[BareMetalAllocation]:
        return list(self._c.paginate("/bare-metal", {"project_id": project_id}))

    def get(self, project_id: str, allocation_id: str) -> BareMetalAllocation:
        return self._c.request("GET", f"/bare-metal/{allocation_id}", params={"project_id": project_id})

    def order(self, project_id: str, name: str, gpu_type: str, nodes: int = 1, *, image_id: Optional[str] = None,
              term: str = "on_demand", term_months: int = 0) -> BareMetalAllocation:
        body = _clean({"name": name, "gpu_type": gpu_type, "nodes": nodes, "image_id": image_id, "term": term,
                       "term_months": term_months})
        return self._c.request("POST", "/bare-metal", params={"project_id": project_id}, json_body=body)

    def release(self, project_id: str, allocation_id: str) -> BareMetalAllocation:
        return self._c.request("DELETE", f"/bare-metal/{allocation_id}", params={"project_id": project_id})


class CatalogueApi(_Resource):
    def get(self, product: Optional[str] = None, region: Optional[str] = None) -> Catalogue:
        return self._c.request("GET", "/platform/catalogue", params={"product": product, "region": region})

    def regions(self) -> dict[str, Any]:
        return self._c.request("GET", "/platform/regions")


class Clusters(_Resource):
    """Managed Kubernetes and Slurm clusters from catalogue shapes (`/v1/platform/clusters`)."""

    def list(self, project_id: str, include_deleted: bool = False) -> list[Cluster]:
        return list(self._c.paginate("/platform/clusters", {"project_id": project_id,
                                                            "include_deleted": include_deleted or None}))

    def get(self, project_id: str, cluster_id: str) -> Cluster:
        return self._c.request("GET", f"/platform/clusters/{cluster_id}", params={"project_id": project_id})

    def create(self, project_id: str, name: str, shape: str, *, region: Optional[str] = None,
               version: Optional[str] = None, nodes: Optional[int] = None) -> Cluster:
        body = _clean({"name": name, "shape": shape, "region": region, "version": version, "nodes": nodes})
        return self._c.request("POST", "/platform/clusters", params={"project_id": project_id}, json_body=body)

    def scale(self, project_id: str, cluster_id: str, nodes: int) -> Cluster:
        return self._c.request("POST", f"/platform/clusters/{cluster_id}/scale", params={"project_id": project_id},
                               json_body={"nodes": nodes})

    def upgrade(self, project_id: str, cluster_id: str, version: str) -> Cluster:
        return self._c.request("POST", f"/platform/clusters/{cluster_id}/upgrade", params={"project_id": project_id},
                               json_body={"version": version})

    def delete(self, project_id: str, cluster_id: str) -> Cluster:
        return self._c.request("DELETE", f"/platform/clusters/{cluster_id}", params={"project_id": project_id})


class Instances(_Resource):
    """GPU instances and VMs from catalogue SKUs (`/v1/platform/instances`)."""

    def list(self, project_id: str) -> list[Instance]:
        return list(self._c.paginate("/platform/instances", {"project_id": project_id}))

    def get(self, project_id: str, instance_id: str) -> Instance:
        return self._c.request("GET", f"/platform/instances/{instance_id}", params={"project_id": project_id})

    def launch(self, project_id: str, name: str, sku_id: str, region: Optional[str] = None) -> Instance:
        return self._c.request("POST", "/platform/instances", params={"project_id": project_id},
                               json_body=_clean({"name": name, "sku_id": sku_id, "region": region}))

    def release(self, project_id: str, instance_id: str) -> Instance:
        return self._c.request("DELETE", f"/platform/instances/{instance_id}", params={"project_id": project_id})


class Slurm(_Resource):
    """Managed Slurm (`/v1/workloads/slurm`). Job scripts are sent to Slurm and not stored by the platform."""

    def list_clusters(self, project_id: str) -> list[SlurmCluster]:
        return list(self._c.paginate("/workloads/slurm/clusters", {"project_id": project_id}))

    def create_cluster(self, project_id: str, name: str, host_cluster_id: str, *,
                       partitions: Optional[list[dict[str, Any]]] = None, shared_fs_gb: int = 1024) -> SlurmCluster:
        body = _clean({"name": name, "host_cluster_id": host_cluster_id, "partitions": partitions,
                       "shared_fs_gb": shared_fs_gb})
        return self._c.request("POST", "/workloads/slurm/clusters", params={"project_id": project_id}, json_body=body)

    def delete_cluster(self, project_id: str, cluster_id: str) -> Any:
        return self._c.request("DELETE", f"/workloads/slurm/clusters/{cluster_id}", params={"project_id": project_id})

    def submit(self, project_id: str, cluster_id: str, name: str, script: str, *, partition: Optional[str] = None,
               nodes: int = 1, gpus_per_node: int = 1, time_limit_minutes: int = 60) -> SlurmJob:
        body = _clean({"name": name, "script": script, "partition": partition, "nodes": nodes,
                       "gpus_per_node": gpus_per_node, "time_limit_minutes": time_limit_minutes})
        return self._c.request("POST", f"/workloads/slurm/clusters/{cluster_id}/jobs", params={"project_id": project_id},
                               json_body=body)

    def list_jobs(self, project_id: str, cluster_id: str) -> list[SlurmJob]:
        return list(self._c.paginate(f"/workloads/slurm/clusters/{cluster_id}/jobs", {"project_id": project_id}))

    def get_job(self, project_id: str, cluster_id: str, job_id: str) -> SlurmJob:
        return self._c.request("GET", f"/workloads/slurm/clusters/{cluster_id}/jobs/{job_id}",
                               params={"project_id": project_id})

    def cancel_job(self, project_id: str, cluster_id: str, job_id: str) -> SlurmJob:
        return self._c.request("POST", f"/workloads/slurm/clusters/{cluster_id}/jobs/{job_id}/cancel",
                               params={"project_id": project_id})


class Serverless(_Resource):
    """Serverless inference sign-up for a project (console token), and the models a key can call (API key)."""

    def signup(self, project_id: str, accept_terms: bool = True) -> dict[str, Any]:
        return self._c.request("POST", "/inference/serverless/signup", params={"project_id": project_id},
                               json_body={"accept_terms": accept_terms})

    def models(self) -> list[dict[str, Any]]:
        return self._c.request("GET", "/inference/models", data_plane=True)["data"]


class Batches(_Resource):
    """Batch inference in the OpenAI Batch format (data plane, API key). The input is a JSONL file of requests."""

    def upload(self, content: bytes, filename: str = "input.jsonl", purpose: str = "batch") -> dict[str, Any]:
        return self._c.request("POST", "/inference/files", data_plane=True, data={"purpose": purpose},
                               files={"file": (filename, content, "application/jsonl")})

    def submit(self, requests: Sequence[dict[str, Any]], *, endpoint: str = "/v1/chat/completions",
               completion_window: str = "24h", metadata: Optional[dict[str, str]] = None) -> Batch:
        """Uploads `requests` (each {"custom_id", "method", "url", "body"}, or just a chat body, which is wrapped)
        as a JSONL file and starts a batch over it."""
        lines = []
        for i, r in enumerate(requests):
            if "body" not in r:
                r = {"custom_id": f"request-{i}", "method": "POST", "url": endpoint, "body": r}
            lines.append(json.dumps(r))
        f = self.upload(("\n".join(lines) + "\n").encode())
        return self.create(f["id"], endpoint=endpoint, completion_window=completion_window, metadata=metadata)

    def create(self, input_file_id: str, *, endpoint: str = "/v1/chat/completions", completion_window: str = "24h",
               metadata: Optional[dict[str, str]] = None) -> Batch:
        body = _clean({"input_file_id": input_file_id, "endpoint": endpoint, "completion_window": completion_window,
                       "metadata": metadata})
        return self._c.request("POST", "/inference/batches", json_body=body, data_plane=True)

    def get(self, batch_id: str) -> Batch:
        return self._c.request("GET", f"/inference/batches/{batch_id}", data_plane=True)

    def list(self) -> list[Batch]:
        body = self._c.request("GET", "/inference/batches", data_plane=True)
        return body.get("data", body.get("items", [])) if isinstance(body, dict) else body

    def cancel(self, batch_id: str) -> Batch:
        return self._c.request("POST", f"/inference/batches/{batch_id}/cancel", data_plane=True)

    def results(self, batch_id: str, errors_file: bool = False) -> list[dict[str, Any]]:
        """The parsed output (or error) lines of a finished batch."""
        b = self.get(batch_id)
        file_id = b.get("error_file_id" if errors_file else "output_file_id")
        if not file_id:
            return []
        r = self._c.request("GET", f"/inference/files/{file_id}/content", data_plane=True, raw=True)
        return [json.loads(line) for line in r.text.splitlines() if line.strip()]


class _Completions(_Resource):
    def create(self, model: str, messages: Sequence[dict[str, Any]], *, stream: bool = False,
               **params: Any) -> Any:
        """OpenAI Chat Completions. With stream=True returns an iterator of chunk dicts (server-sent events)."""
        body = {"model": model, "messages": list(messages), **params}
        if not stream:
            result: ChatCompletion = self._c.request("POST", "/inference/chat/completions", json_body=body,
                                                     data_plane=True)
            return result
        return self._stream({**body, "stream": True})

    def _stream(self, body: dict[str, Any]) -> Iterator[dict[str, Any]]:
        url = f"{self._c.base_url}/{API_VERSION}/inference/chat/completions"
        with self._c._http.stream("POST", url, json=body, headers=self._c._headers(True)) as r:
            if r.status_code >= 400:
                r.read()
                raise errors.from_response(r.status_code, r.json() if r.content else None)
            for line in r.iter_lines():
                if line.startswith("data:"):
                    data = line[5:].strip()
                    if data == "[DONE]":
                        return
                    yield json.loads(data)


class Chat(_Resource):
    """`client.chat.completions.create(...)`, as in OpenAI's SDK. Any OpenAI client also works against
    `<api>/v1/inference` with the API key."""

    def __init__(self, client: Client) -> None:
        super().__init__(client)
        self.completions = _Completions(client)
