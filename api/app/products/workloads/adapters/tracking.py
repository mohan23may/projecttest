"""TrackingAdapter (A2.5): MLflow experiments and runs. Model versions stay with the existing RegistryAdapter
(app/adapters/registry.py), which this does not replace.

Tenancy: the console names each experiment `<organisation id>/<project id>/<name>` and only ever reads runs of
experiment ids it holds in `wl_experiments` for the caller's project, so one tenant cannot list another's runs
through the console. (MLflow itself has no tenant model; per-tenant MLflow servers are the production option.)

MLflow REST calls used (2.x and 3.x): experiments/create, experiments/get-by-name, runs/create, runs/log-batch,
runs/update, runs/search.
"""
import time
import uuid
from typing import Protocol

import httpx

from .... import config


class TrackingError(Exception):
    pass


class TrackingAdapter(Protocol):
    def create_experiment(self, name: str, tags: dict) -> str: ...
    def log_run(self, experiment_id: str, run_name: str, params: dict, metrics: dict, tags: dict) -> str: ...
    def search_runs(self, experiment_ids: list[str], max_results: int = 100) -> list[dict]: ...


class MockTracking:
    def __init__(self) -> None:
        self.experiments: dict[str, dict] = {}
        self.runs: dict[str, dict] = {}
        self.calls: list[tuple] = []

    def create_experiment(self, name, tags):
        self.calls.append(("create_experiment", name))
        for eid, e in self.experiments.items():
            if e["name"] == name:
                return eid
        eid = str(len(self.experiments) + 1)
        self.experiments[eid] = {"name": name, "tags": dict(tags)}
        return eid

    def log_run(self, experiment_id, run_name, params, metrics, tags):
        run_id = uuid.uuid4().hex
        self.runs[run_id] = {"run_id": run_id, "experiment_id": experiment_id, "run_name": run_name, "status": "FINISHED",
                             "start_time": int(time.time() * 1000), "params": dict(params), "metrics": dict(metrics),
                             "tags": dict(tags)}
        return run_id

    def search_runs(self, experiment_ids, max_results=100):
        rows = [r for r in self.runs.values() if r["experiment_id"] in experiment_ids]
        return sorted(rows, key=lambda r: -r["start_time"])[:max_results]


class MlflowTracking:
    def __init__(self, base_url: str, client: httpx.Client | None = None) -> None:
        self.client = client or httpx.Client(base_url=base_url.rstrip("/"), timeout=10)

    def _call(self, method: str, path: str, body: dict, ok_codes: tuple[str, ...] = ()) -> dict:
        kw = {"params": body} if method == "GET" else {"json": body}
        r = self.client.request(method, f"/api/2.0/mlflow/{path}", **kw)
        if r.status_code == 200:
            return r.json()
        code = r.json().get("error_code", "") if r.headers.get("content-type", "").startswith("application/json") else ""
        if code in ok_codes:
            return {"error_code": code}
        raise TrackingError(f"MLflow {path} failed: {r.status_code} {code or r.text[:200]}")

    def create_experiment(self, name, tags):
        res = self._call("POST", "experiments/create", {"name": name, "tags": [{"key": k, "value": str(v)} for k, v in tags.items()]},
                         ok_codes=("RESOURCE_ALREADY_EXISTS",))
        if "experiment_id" in res:
            return res["experiment_id"]
        return self._call("GET", "experiments/get-by-name", {"experiment_name": name})["experiment"]["experiment_id"]

    def log_run(self, experiment_id, run_name, params, metrics, tags):
        now = int(time.time() * 1000)
        run = self._call("POST", "runs/create", {"experiment_id": experiment_id, "run_name": run_name, "start_time": now,
                                                  "tags": [{"key": k, "value": str(v)} for k, v in tags.items()]})["run"]
        run_id = run["info"]["run_id"]
        self._call("POST", "runs/log-batch", {
            "run_id": run_id, "params": [{"key": k, "value": str(v)} for k, v in params.items()],
            "metrics": [{"key": k, "value": float(v), "timestamp": now, "step": 0} for k, v in metrics.items()]})
        self._call("POST", "runs/update", {"run_id": run_id, "status": "FINISHED", "end_time": now})
        return run_id

    def search_runs(self, experiment_ids, max_results=100):
        res = self._call("POST", "runs/search", {"experiment_ids": list(experiment_ids), "max_results": max_results,
                                                 "order_by": ["attributes.start_time DESC"]})
        out = []
        for r in res.get("runs", []):
            info, data = r["info"], r.get("data", {})
            out.append({"run_id": info["run_id"], "experiment_id": info["experiment_id"],
                        "run_name": info.get("run_name"), "status": info.get("status"),
                        "start_time": int(info.get("start_time", 0)),
                        "params": {p["key"]: p["value"] for p in data.get("params", [])},
                        "metrics": {m["key"]: m["value"] for m in data.get("metrics", [])},
                        "tags": {t["key"]: t["value"] for t in data.get("tags", []) if not t["key"].startswith("mlflow.")}})
        return out


_instance = None


def get_tracking() -> TrackingAdapter:
    global _instance
    if _instance is None:
        _instance = MlflowTracking(config.MLFLOW_TRACKING_URI) if config.TRACKING_ADAPTER == "mlflow" else MockTracking()
    return _instance


def reset() -> None:
    global _instance
    _instance = None
