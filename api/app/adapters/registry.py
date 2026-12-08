"""RegistryAdapter (SPEC.md section 7). The mock stands in for MLflow; the MLflow adapter uses its REST API."""
from typing import Protocol

import httpx

from .. import config


class RegistryError(Exception):
    pass


class RegistryAdapter(Protocol):
    def create_model(self, name: str) -> None: ...
    def register_version(self, name: str, artifact_uri: str, tags: dict) -> int: ...
    def set_stage(self, name: str, version: int, stage: str) -> None: ...


class MockRegistry:
    """Keeps registered models in memory and records calls so tests can assert on them."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.models: dict[str, list[dict]] = {}

    def create_model(self, name):
        self.calls.append(("create_model", name))
        self.models.setdefault(name, [])

    def register_version(self, name, artifact_uri, tags):
        self.calls.append(("register_version", name, artifact_uri))
        versions = self.models.setdefault(name, [])  # lenient: the mock forgets everything on restart
        versions.append({"artifact_uri": artifact_uri, "tags": dict(tags), "stage": None})
        return len(versions)

    def set_stage(self, name, version, stage):
        self.calls.append(("set_stage", name, version, stage))
        versions = self.models.get(name, [])
        if 0 < version <= len(versions):
            versions[version - 1]["stage"] = stage


class MlflowRegistry:
    """MLflow Model Registry over REST (MLflow 2.x and 3.x).

    MLflow's own stages are deprecated, so the console stage is written as the version tag `console.stage`.
    """

    STAGE_TAG = "console.stage"

    def __init__(self, base_url: str, client: httpx.Client | None = None) -> None:
        self.client = client or httpx.Client(base_url=base_url.rstrip("/"), timeout=10)

    def _post(self, path: str, body: dict, ok_codes: tuple[str, ...] = ()) -> dict:
        r = self.client.post(f"/api/2.0/mlflow/{path}", json=body)
        if r.status_code == 200:
            return r.json()
        code = r.json().get("error_code", "") if r.headers.get("content-type", "").startswith("application/json") else ""
        if code in ok_codes:
            return {}
        raise RegistryError(f"MLflow {path} failed: {r.status_code} {code or r.text[:200]}")

    def create_model(self, name):
        self._post("registered-models/create", {"name": name}, ok_codes=("RESOURCE_ALREADY_EXISTS",))

    def register_version(self, name, artifact_uri, tags):
        body = {"name": name, "source": artifact_uri, "tags": [{"key": k, "value": str(v)} for k, v in tags.items()]}
        return int(self._post("model-versions/create", body)["model_version"]["version"])

    def set_stage(self, name, version, stage):
        self._post("model-versions/set-tag", {"name": name, "version": str(version), "key": self.STAGE_TAG, "value": stage})


_instance = None


def get_registry() -> RegistryAdapter:
    global _instance
    if _instance is None:
        _instance = MlflowRegistry(config.MLFLOW_TRACKING_URI) if config.REGISTRY_ADAPTER == "mlflow" else MockRegistry()
    return _instance
