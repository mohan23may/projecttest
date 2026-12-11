"""SlurmAdapter (A2.1). Managed Slurm runs on the tenant's Kubernetes cluster through the Slinky operator.

Two halves:

- Cluster lifecycle (install Slinky's Slurm control plane, login node and NodeSets on a tenant cluster). In
  production this is a Rafay blueprint, so the real path is `NotBuilt` until Rafay supplies its API reference.
- Jobs and accounting through the Slurm REST API, `slurmrestd`, in the OpenAPI shape of plugin version v0.0.40
  (Slurm 23.11 and later): `POST /slurm/v0.0.40/job/submit`, `GET /slurm/v0.0.40/job/{id}`,
  `DELETE /slurm/v0.0.40/job/{id}`, `GET /slurm/v0.0.40/partitions` and slurmdbd's `GET /slurmdb/v0.0.40/jobs`.
  `SlurmRestClient` is the real client; tests run it against recorded JSON fixtures.

Tenancy inside a Slurm cluster (one Slinky cluster per project): the console keeps one Slurm **account** per project
and one **QOS** per project whose GrpTRES `gres/gpu` is the project's GPU quota, and gives every submitting user an
association with that account and QOS (default QOS too). Jobs are submitted with `account` and `qos`, so slurmdbd's
limits and fairshare follow the tenant, not a shared default account. With `AccountingStorageEnforce=associations,limits,qos`
on the cluster, a job without a valid association is refused at submit and a job over the QOS limit pends
(QOSGrpGRES). Field names are checked against SchedMD/slurm@slurm-25-05-9-1
src/plugins/data_parser/v0.0.40/parsers.c: account `name`, `description`, `organization` :6984-6986; QOS
`description` :7113, `limits/max/tres/total` (GrpTRES) :7119, `name` :7123; TRES `type`, `name`, `count` :7071-7074;
association `account` :6749, `cluster` :6753, `default/qos` :6755, `partition` :6785, `qos` :6787, `user` :6792; job
`account` :8214, `comment` :8231, `partition` :8291, `qos` :8298. Response keys `accounts`, `associations`, `qos`
:9130, :9133, :9140. Paths `/slurmdb/{data_parser}/qos/`, `/associations/`, `/accounts/` in
src/slurmrestd/plugins/openapi/slurmdbd/api.c:220, :252, :611 (POST handled in qos.c:177, associations.c:389,
accounts.c:401).

Accounting records are normalised to `AccountingRecord`; the workloads usage source turns them into GPU-seconds
(elapsed x allocated GPUs) the way the metering system would.
"""
import os
import time
import uuid
from dataclasses import dataclass
from typing import Callable, Protocol

import httpx

from .... import config


@dataclass(frozen=True)
class Partition:
    name: str
    nodes: int
    gpus_per_node: int
    max_time_minutes: int


@dataclass(frozen=True)
class SlurmClusterSpec:
    organisation_id: str
    project_id: str
    cluster_id: str            # console id
    name: str
    host_cluster: str          # Rafay id (or console id) of the Kubernetes cluster Slinky runs on
    namespace: str
    gpu_type: str
    partitions: tuple[Partition, ...]
    shared_fs_export: str      # mounted at /shared on the login node and every compute node


@dataclass(frozen=True)
class SlurmClusterInfo:
    external_id: str
    status: str                # provisioning | ready
    login_host: str
    login_port: int = 22


@dataclass(frozen=True)
class SlurmJobSpec:
    console_job_id: str
    name: str
    script: str
    partition: str
    nodes: int
    gpus_per_node: int
    time_limit_minutes: int
    user: str                  # Slurm user name the job runs as
    account: str = ""          # the project's Slurm account (TenantAccounting)
    qos: str = ""              # the project's QOS


@dataclass(frozen=True)
class TenantAccounting:
    """The project's account and QOS inside its Slurm cluster."""
    account: str
    qos: str
    organisation: str          # the console organisation id, recorded as the account's organization
    gpu_limit: int             # QOS GrpTRES gres/gpu: the project's GPU quota


def tenant_accounting(organisation_id: str, project_id: str, gpu_limit: int) -> TenantAccounting:
    account = "p" + project_id.replace("-", "")[:15]          # Slurm names: short, lower case, no dashes needed
    return TenantAccounting(account, f"{account}-gpu", organisation_id, gpu_limit)


@dataclass
class SlurmJobState:
    state: str                 # PENDING | RUNNING | COMPLETED | FAILED | CANCELLED | TIMEOUT | ...
    start: float | None = None
    end: float | None = None
    elapsed: int = 0


@dataclass(frozen=True)
class AccountingRecord:
    job_id: int
    name: str
    comment: str               # the console sets "console:<job id>" so the record can be matched to its row
    state: str
    start: float | None
    end: float | None          # None while running
    elapsed: int
    gpus: int                  # allocated GPUs (TRES gres/gpu)


class SlurmAdapter(Protocol):
    def create_cluster(self, spec: SlurmClusterSpec) -> SlurmClusterInfo: ...
    def cluster_status(self, external_id: str) -> str: ...
    def delete_cluster(self, external_id: str) -> None: ...
    def partitions(self, external_id: str) -> list[dict]: ...
    def submit_job(self, external_id: str, job: SlurmJobSpec) -> int: ...
    def job_state(self, external_id: str, job_id: int) -> SlurmJobState: ...
    def cancel_job(self, external_id: str, job_id: int) -> None: ...
    def accounting(self, external_id: str, start: float, end: float) -> list[AccountingRecord]: ...
    def ensure_tenant(self, external_id: str, tenant: TenantAccounting) -> None: ...
    def ensure_user(self, external_id: str, tenant: TenantAccounting, user: str) -> None: ...


TERMINAL = {"COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "NODE_FAIL", "OUT_OF_MEMORY", "PREEMPTED", "BOOT_FAIL", "DEADLINE"}


class MockSlurm:
    """Plays Slinky and slurmrestd. A job is PENDING for `queued` seconds, then RUNNING for `running` seconds (capped
    by its time limit, which ends it as TIMEOUT), then COMPLETED. Accounting is kept the way slurmdbd would."""

    def __init__(self, queued_seconds: float | None = None, running_seconds: float | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.queued = config.MOCK_SLURM_QUEUED_SECONDS if queued_seconds is None else queued_seconds
        self.running = config.MOCK_SLURM_RUNNING_SECONDS if running_seconds is None else running_seconds
        self.clock = clock
        self.clusters: dict[str, dict] = {}
        self.calls: list[tuple] = []
        self._next_job = 1000

    def create_cluster(self, spec):
        self.calls.append(("create_cluster", spec.cluster_id, spec.host_cluster, spec.shared_fs_export))
        external_id = "slinky-" + spec.cluster_id[:8]
        self.clusters.setdefault(external_id, {"spec": spec, "jobs": {}, "deleted": False})
        return SlurmClusterInfo(external_id, "ready", f"login.{spec.name}.{spec.namespace}.slurm.internal", 22)

    def _cluster(self, external_id):
        c = self.clusters.get(external_id)
        if c is None or c["deleted"]:
            raise KeyError(f"Unknown Slurm cluster {external_id}")
        return c

    def cluster_status(self, external_id):
        c = self.clusters.get(external_id)
        return "ready" if c and not c["deleted"] else "deleted"

    def delete_cluster(self, external_id):
        self.calls.append(("delete_cluster", external_id))
        if external_id in self.clusters:
            self.clusters[external_id]["deleted"] = True

    def partitions(self, external_id):
        return [{"name": p.name, "nodes": p.nodes, "gpus_per_node": p.gpus_per_node, "max_time_minutes": p.max_time_minutes}
                for p in self._cluster(external_id)["spec"].partitions]

    def ensure_tenant(self, external_id, tenant):
        c = self._cluster(external_id)
        c.setdefault("qos", {})[tenant.qos] = {"gres/gpu": tenant.gpu_limit}
        c.setdefault("accounts", {})[tenant.account] = tenant.organisation
        self.calls.append(("ensure_tenant", external_id, tenant.account, tenant.qos, tenant.gpu_limit))

    def ensure_user(self, external_id, tenant, user):
        c = self._cluster(external_id)
        if tenant.account not in c.get("accounts", {}):
            raise SlurmError(f"Unknown account {tenant.account}")
        c.setdefault("associations", set()).add((tenant.account, user, tenant.qos))

    def submit_job(self, external_id, job):
        c = self._cluster(external_id)
        if job.account and (job.account, job.user, job.qos) not in c.get("associations", set()):
            raise SlurmError("Invalid account or account/partition combination specified")    # enforce=associations
        self._next_job += 1
        c["jobs"][self._next_job] = {"spec": job, "submitted": self.clock(), "cancelled_at": None}
        self.calls.append(("submit_job", external_id, self._next_job, job.console_job_id))
        return self._next_job

    def _state(self, j) -> SlurmJobState:
        spec = j["spec"]
        now = j["cancelled_at"] if j["cancelled_at"] is not None else self.clock()
        start = j["submitted"] + self.queued
        limit = spec.time_limit_minutes * 60
        run = min(self.running, limit)
        end = start + run
        if now < start:
            return SlurmJobState("CANCELLED" if j["cancelled_at"] is not None else "PENDING")
        if now < end:
            if j["cancelled_at"] is not None:
                return SlurmJobState("CANCELLED", start, now, int(now - start))
            return SlurmJobState("RUNNING", start, None, int(now - start))
        return SlurmJobState("TIMEOUT" if self.running > limit else "COMPLETED", start, end, int(run))

    def job_state(self, external_id, job_id):
        j = self._cluster(external_id)["jobs"].get(job_id)
        return self._state(j) if j else SlurmJobState("FAILED")

    def cancel_job(self, external_id, job_id):
        self.calls.append(("cancel_job", external_id, job_id))
        j = self.clusters.get(external_id, {}).get("jobs", {}).get(job_id)
        if j is not None and j["cancelled_at"] is None and self._state(j).state in ("PENDING", "RUNNING"):
            j["cancelled_at"] = self.clock()

    def accounting(self, external_id, start, end):
        c = self.clusters.get(external_id)
        if c is None:
            return []
        out = []
        for job_id, j in c["jobs"].items():
            st = self._state(j)
            if st.start is None or st.start >= end or (st.end is not None and st.end <= start):
                continue
            spec = j["spec"]
            out.append(AccountingRecord(job_id, spec.name, f"console:{spec.console_job_id}", st.state, st.start, st.end,
                                        st.elapsed, spec.nodes * spec.gpus_per_node))
        return out


def _num(v) -> float | None:
    """slurmrestd v0.0.40 wraps many numbers as {"set": bool, "infinite": bool, "number": n}; slurmdbd uses plain ints."""
    if isinstance(v, dict):
        return v.get("number") if v.get("set") and not v.get("infinite") else None
    return v


def _state_of(v) -> str:
    """v0.0.40 gives job_state as a list of flags (["RUNNING"]) or, in slurmdb, {"current": [...], "reason": ...}."""
    if isinstance(v, dict):
        v = v.get("current", [])
    if isinstance(v, list):
        return v[0] if v else "UNKNOWN"
    return v or "UNKNOWN"


def _gpus(tres: list[dict]) -> int:
    return sum(int(t.get("count", 0)) for t in tres or [] if t.get("type") == "gres" and t.get("name", "").split(":")[0] == "gpu")


class SlurmError(Exception):
    pass


class SlurmRestClient:
    """The Slurm REST API (slurmrestd) for jobs, partitions and accounting. One base URL per Slurm cluster; Slinky
    exposes slurmrestd as a Service in the cluster's namespace. Authenticates with a Slurm JWT (`auth/jwt`), read from
    the environment variable named by SLURM_REST_TOKEN_ENV at call time and never stored."""

    def __init__(self, base_url: str, version: str = "v0.0.40", user: str = "slurm",
                 token: Callable[[], str] | None = None, client: httpx.Client | None = None) -> None:
        self.v = version
        self.user = user
        self.token = token or (lambda: os.getenv(config.SLURM_REST_TOKEN_ENV, ""))
        self.client = client or httpx.Client(base_url=base_url.rstrip("/"), timeout=15)

    def _req(self, method: str, path: str, **kw) -> dict:
        headers = {"X-SLURM-USER-NAME": self.user, "X-SLURM-USER-TOKEN": self.token()}
        r = self.client.request(method, path, headers=headers, **kw)
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        errors = [e for e in body.get("errors", []) if e.get("error_number", 0)]
        if r.status_code >= 400 or errors:
            detail = "; ".join(e.get("description") or e.get("error", "") for e in errors) or r.text[:200]
            raise SlurmError(f"slurmrestd {method} {path}: {r.status_code} {detail}")
        return body

    # Cluster lifecycle is Rafay's (a Slinky blueprint on the tenant cluster).
    def create_cluster(self, spec):
        raise NotImplementedError("Slinky cluster provisioning runs as a Rafay blueprint; blocked until Rafay supplies "
                                  "its API reference (SPEC.md 17.7)")

    def delete_cluster(self, external_id):
        raise NotImplementedError("Slinky cluster removal runs as a Rafay blueprint; blocked until Rafay supplies its API reference")

    def cluster_status(self, external_id):
        self._req("GET", f"/slurm/{self.v}/ping")
        return "ready"

    def partitions(self, external_id):
        out = []
        for p in self._req("GET", f"/slurm/{self.v}/partitions")["partitions"]:
            nodes = p.get("nodes", {})
            gres = p.get("tres", {}).get("configured", "") or ""
            gpus = 0
            for part in gres.split(","):                       # e.g. "cpu=512,mem=4T,node=4,gres/gpu=32"
                if part.startswith("gres/gpu="):
                    gpus = int(part.split("=")[1])
            total = int(nodes.get("total", 0) or 0)
            out.append({"name": p["name"], "nodes": total, "gpus_per_node": gpus // total if total else 0,
                        "max_time_minutes": _num(p.get("maximums", {}).get("time"))})
        return out

    def submit_job(self, external_id, job):
        body = {"job": {
            "name": job.name, "partition": job.partition, "script": job.script,
            **({"account": job.account, "qos": job.qos} if job.account else {}),
            "nodes": str(job.nodes), "tres_per_node": f"gres/gpu:{job.gpus_per_node}",
            "time_limit": {"set": True, "infinite": False, "number": job.time_limit_minutes},
            "current_working_directory": "/shared", "comment": f"console:{job.console_job_id}",
            "environment": ["PATH=/usr/local/bin:/usr/bin:/bin"],
        }}
        return int(self._req("POST", f"/slurm/{self.v}/job/submit", json=body)["job_id"])

    def job_state(self, external_id, job_id):
        jobs = self._req("GET", f"/slurm/{self.v}/job/{job_id}")["jobs"]
        if not jobs:
            return SlurmJobState("FAILED")
        j = jobs[0]
        start, end = _num(j.get("start_time")), _num(j.get("end_time"))
        state = _state_of(j.get("job_state"))
        start = start or None if state != "PENDING" else None
        end = end if state in TERMINAL else None
        elapsed = int(((end or time.time()) - start)) if start else 0
        return SlurmJobState(state, start, end, max(0, elapsed))

    def cancel_job(self, external_id, job_id):
        self._req("DELETE", f"/slurm/{self.v}/job/{job_id}")

    def ensure_tenant(self, external_id, tenant):
        """Create or update the project's QOS (GrpTRES gres/gpu) and account. slurmdbd's POST adds or modifies."""
        self._req("POST", f"/slurmdb/{self.v}/qos/", json={"qos": [{
            "name": tenant.qos, "description": f"GPU quota of {tenant.account}",
            "limits": {"max": {"tres": {"total": [{"type": "gres", "name": "gpu", "count": tenant.gpu_limit}]}}}}]})
        self._req("POST", f"/slurmdb/{self.v}/accounts/", json={"accounts": [{
            "name": tenant.account, "description": "console project", "organization": tenant.organisation}]})

    def ensure_user(self, external_id, tenant, user):
        self._req("POST", f"/slurmdb/{self.v}/associations/", json={"associations": [{
            "account": tenant.account, "user": user, "qos": [tenant.qos], "default": {"qos": tenant.qos}}]})

    def accounting(self, external_id, start, end):
        params = {"start_time": str(int(start)), "end_time": str(int(end))}
        out = []
        for j in self._req("GET", f"/slurmdb/{self.v}/jobs", params=params)["jobs"]:
            t = j.get("time", {})
            st, en = _num(t.get("start")) or None, _num(t.get("end")) or None
            state = _state_of(j.get("state"))
            comment = j.get("comment", "")
            if isinstance(comment, dict):
                comment = comment.get("job", "") or ""
            out.append(AccountingRecord(int(j["job_id"]), j.get("name", ""), comment, state, st,
                                        en if state in TERMINAL else None, int(t.get("elapsed", 0) or 0),
                                        _gpus(j.get("tres", {}).get("allocated", []))))
        return out


_instance = None


def get_slurm() -> SlurmAdapter:
    global _instance
    if _instance is None:
        if config.SLURM_ADAPTER == "slurmrestd":
            _instance = SlurmRestClient(config.SLURM_REST_URL, config.SLURM_REST_API_VERSION, config.SLURM_REST_USER)
        else:
            _instance = MockSlurm()
    return _instance


# Shared filesystem for login and compute nodes (A2.1). VAST in production.

class SharedFsAdapter(Protocol):
    def create_volume(self, organisation_id: str, project_id: str, name: str, size_gb: int) -> dict: ...
    def delete_volume(self, volume_id: str) -> None: ...


class MockSharedFs:
    """Plays VAST: an NFS export per Slurm cluster, under a path that names the organisation and project."""

    def __init__(self) -> None:
        self.volumes: dict[str, dict] = {}

    def create_volume(self, organisation_id, project_id, name, size_gb):
        volume_id = "vol-" + uuid.uuid4().hex[:10]
        v = {"volume_id": volume_id, "export": f"nfs://vast-mock.internal/tenants/{organisation_id}/{project_id}/{name}",
             "mount_path": "/shared", "size_gb": size_gb}
        self.volumes[volume_id] = {**v, "deleted": False}
        return v

    def delete_volume(self, volume_id):
        if volume_id in self.volumes:
            self.volumes[volume_id]["deleted"] = True


class NotBuiltVast:
    def __getattr__(self, name):
        raise NotImplementedError("VAST shared filesystem adapter is blocked until VAST supplies its API reference "
                                  "for tenant views and quotas")


_fs = None


def get_shared_fs() -> SharedFsAdapter:
    global _fs
    if _fs is None:
        _fs = MockSharedFs() if config.SHARED_FS_ADAPTER == "mock" else NotBuiltVast()
    return _fs


def reset() -> None:
    global _instance, _fs
    _instance = _fs = None
