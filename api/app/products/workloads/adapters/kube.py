"""JobAdapter (A2.2, A2.4): applies Kubeflow Trainer, KubeRay and Kueue manifests to the tenant's cluster.

- `MockKueueCluster` (default) plays a cluster with Kueue installed: it reads the ClusterQueue, LocalQueue and
  WorkloadPriorityClass manifests it is given, admits jobs with `kueue.admit` (quota and priority, no borrowing), runs
  each admitted job for `running` seconds and frees its quota.
- `KubeJobAdapter` talks to a kube-apiserver with server-side apply (`PATCH`, `application/apply-patch+yaml`), reads a
  job's status, and deletes it. Kueue itself does the admission there. Tests run it against a recorded stub.
"""
import json
import os
import time
from dataclasses import dataclass
from typing import Callable, Protocol

import httpx

from .... import config
from .. import kueue
from ..templates import gpus_of

PLURALS = {"TrainJob": "trainjobs", "RayJob": "rayjobs", "ResourceFlavor": "resourceflavors",
           "ClusterQueue": "clusterqueues", "LocalQueue": "localqueues", "WorkloadPriorityClass": "workloadpriorityclasses"}
CLUSTER_SCOPED = {"ResourceFlavor", "ClusterQueue", "WorkloadPriorityClass"}


@dataclass
class WorkloadStatus:
    state: str                     # queued | running | succeeded | failed | cancelled
    admitted_at: float | None = None
    finished_at: float | None = None
    message: str | None = None


class JobAdapter(Protocol):
    def apply(self, cluster: str, manifest: dict) -> str: ...
    def status(self, cluster: str, external_id: str) -> WorkloadStatus: ...
    def delete(self, cluster: str, external_id: str) -> None: ...


def ref(manifest: dict) -> str:
    md = manifest["metadata"]
    return f"{manifest['kind']}/{md.get('namespace', '')}/{md['name']}"


class MockKueueCluster:
    """One simulated cluster per `cluster` id. Time is evaluated lazily: before each call the simulation is advanced
    event by event (finishes free quota, then pending workloads are admitted) up to the clock's now."""

    def __init__(self, running_seconds: float | None = None, clock: Callable[[], float] = time.time) -> None:
        self.running = config.MOCK_WORKLOAD_RUNNING_SECONDS if running_seconds is None else running_seconds
        self.clock = clock
        self.clusters: dict[str, dict] = {}
        self.applied: list[tuple[str, str]] = []

    def _c(self, cluster):
        return self.clusters.setdefault(cluster, {"cq": {}, "lq": {}, "pc": {}, "jobs": {}, "t": self.clock()})

    def _cq_of(self, c, job) -> str | None:
        labels = job["manifest"]["metadata"].get("labels", {})
        return c["lq"].get((job["manifest"]["metadata"]["namespace"], labels.get("kueue.x-k8s.io/queue-name")))

    def _advance(self, c, now: float) -> None:
        t = c["t"]
        while True:
            for job in c["jobs"].values():            # finished at or before t
                if job["admitted"] is not None and job["finished"] is None and job["admitted"] + self.running <= t:
                    job["finished"] = job["admitted"] + self.running
            for cq_name, quota in c["cq"].items():   # admit what fits, priority first
                active = [j for j in c["jobs"].values() if self._cq_of(c, j) == cq_name and j["finished"] is None]
                in_use = sum(j["gpus"] for j in active if j["admitted"] is not None)
                pending = [kueue.Pending(k, j["gpus"], j["priority"], j["submitted"]) for k, j in c["jobs"].items()
                           if j in active and j["admitted"] is None and j["submitted"] <= t]
                for key in kueue.admit(quota, in_use, pending):
                    c["jobs"][key]["admitted"] = t
            upcoming = [j["admitted"] + self.running for j in c["jobs"].values()
                        if j["admitted"] is not None and j["finished"] is None]
            nxt = min(upcoming, default=None)
            if nxt is None or nxt > now:
                break
            t = nxt
        c["t"] = max(c["t"], now)

    def apply(self, cluster, manifest):
        c = self._c(cluster)
        now = self.clock()
        self._advance(c, now)
        kind, md = manifest["kind"], manifest["metadata"]
        self.applied.append((cluster, ref(manifest)))
        if kind == "ClusterQueue":
            res = manifest["spec"]["resourceGroups"][0]["flavors"][0]["resources"]
            c["cq"][md["name"]] = next(r["nominalQuota"] for r in res if r["name"] == "nvidia.com/gpu")
        elif kind == "LocalQueue":
            c["lq"][(md["namespace"], md["name"])] = manifest["spec"]["clusterQueue"]
        elif kind == "WorkloadPriorityClass":
            c["pc"][md["name"]] = manifest["value"]
        elif kind in ("TrainJob", "RayJob"):
            key = ref(manifest)
            if key not in c["jobs"]:
                pc = md.get("labels", {}).get("kueue.x-k8s.io/priority-class")
                c["jobs"][key] = {"manifest": manifest, "gpus": gpus_of(manifest), "priority": c["pc"].get(pc, 0),
                                  "submitted": now, "admitted": None, "finished": None, "deleted": None}
                self._advance(c, now)
        return ref(manifest)

    def status(self, cluster, external_id):
        c = self._c(cluster)
        self._advance(c, self.clock())
        j = c["jobs"].get(external_id)
        if j is None:
            return WorkloadStatus("failed", message="Not found")
        if j["deleted"] is not None:
            return WorkloadStatus("cancelled", j["admitted"], j["deleted"])
        if j["admitted"] is None:
            msg = None if self._cq_of(c, j) in c["cq"] else "LocalQueue or ClusterQueue does not exist"
            return WorkloadStatus("queued", message=msg)
        if j["finished"] is None:
            return WorkloadStatus("running", j["admitted"])
        return WorkloadStatus("succeeded", j["admitted"], j["finished"])

    def delete(self, cluster, external_id):
        c = self._c(cluster)
        self._advance(c, self.clock())
        j = c["jobs"].get(external_id)
        if j is not None and j["finished"] is None and j["deleted"] is None:
            j["deleted"] = j["finished"] = self.clock()


class KubeError(Exception):
    pass


class KubeJobAdapter:
    """kube-apiserver REST. One API URL here; with Rafay, each tenant cluster is reached through Rafay's Kubernetes API
    proxy, which is a later change to `base_for`. The bearer token is read from the environment at call time."""

    FIELD_MANAGER = "console"

    def __init__(self, base_url: str, token: Callable[[], str] | None = None, client: httpx.Client | None = None) -> None:
        self.token = token or (lambda: os.getenv(config.KUBE_TOKEN_ENV, ""))
        self.client = client or httpx.Client(base_url=base_url.rstrip("/"), timeout=15)

    @staticmethod
    def path(kind: str, api_version: str, namespace: str | None, name: str) -> str:
        group_version = api_version if "/" in api_version else f"core/{api_version}"
        ns = "" if kind in CLUSTER_SCOPED else f"/namespaces/{namespace}"
        return f"/apis/{group_version}{ns}/{PLURALS[kind]}/{name}"

    def _headers(self, extra: dict | None = None) -> dict:
        return {"Authorization": f"Bearer {self.token()}", "Accept": "application/json", **(extra or {})}

    def apply(self, cluster, manifest):
        md = manifest["metadata"]
        p = self.path(manifest["kind"], manifest["apiVersion"], md.get("namespace"), md["name"])
        r = self.client.patch(p, params={"fieldManager": self.FIELD_MANAGER, "force": "true"},
                              content=json.dumps(manifest),   # JSON is valid YAML for apply-patch+yaml
                              headers=self._headers({"Content-Type": "application/apply-patch+yaml"}))
        if r.status_code not in (200, 201):
            raise KubeError(f"apply {ref(manifest)}: {r.status_code} {r.text[:200]}")
        return f"{manifest['apiVersion']}|{ref(manifest)}"

    def _split(self, external_id):
        api_version, rest = external_id.split("|", 1)
        kind, namespace, name = rest.split("/")
        return self.path(kind, api_version, namespace or None, name), kind

    def status(self, cluster, external_id):
        p, kind = self._split(external_id)
        r = self.client.get(p, headers=self._headers())
        if r.status_code == 404:
            return WorkloadStatus("failed", message="Not found")
        if r.status_code != 200:
            raise KubeError(f"get {external_id}: {r.status_code}")
        obj = r.json()
        st = obj.get("status", {}) or {}
        if kind == "RayJob":
            js = st.get("jobStatus", "")
            state = {"SUCCEEDED": "succeeded", "FAILED": "failed", "STOPPED": "cancelled", "RUNNING": "running"}.get(js)
            if state is None:
                state = "queued" if obj["spec"].get("suspend") or st.get("jobDeploymentStatus") in (None, "", "Suspended") else "running"
            return WorkloadStatus(state, message=st.get("message"))
        conds = {c["type"]: c for c in st.get("conditions", []) if c.get("status") == "True"}
        if "Complete" in conds:
            return WorkloadStatus("succeeded", message=conds["Complete"].get("message"))
        if "Failed" in conds:
            return WorkloadStatus("failed", message=conds["Failed"].get("message"))
        if obj["spec"].get("suspend") or "Suspended" in conds:
            return WorkloadStatus("queued")
        return WorkloadStatus("running")

    def delete(self, cluster, external_id):
        p, _ = self._split(external_id)
        r = self.client.delete(p, headers=self._headers(), params={"propagationPolicy": "Foreground"})
        if r.status_code not in (200, 202, 404):
            raise KubeError(f"delete {external_id}: {r.status_code}")


_instance = None


def get_jobs() -> JobAdapter:
    global _instance
    if _instance is None:
        _instance = KubeJobAdapter(config.KUBE_API_URL) if config.WORKLOAD_JOB_ADAPTER == "k8s" else MockKueueCluster()
    return _instance


def reset() -> None:
    global _instance
    _instance = None
