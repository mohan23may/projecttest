"""What holds GPUs, for how long, at what cost, and what the telemetry says about it.

GPU time held comes from the metering system (the same usage lines the ledger and invoices are built from), so the
utilisation view agrees with billing by construction:

| Usage SKU | kind | href_kind |
|---|---|---|
| `node.<gpu>.bare_metal` (node-seconds x GPUs per node) | bare_metal | bare_metal |
| `gpu.<gpu>.cluster` | cluster | cluster |
| `gpu.<gpu>.instance*`, `gpu.<gpu>.vm*`, `gpu.<gpu>.enclave` | instance | instance / enclave |
| `gpu.<gpu>.serving` | deployment | deployment, else endpoint |
| `gpu.<gpu>.slurm` (per Slurm cluster) | slurm | slurm_cluster |
| `gpu.<gpu>.jobs`, `gpu.<gpu>.training` | job | job / training_job |

Workspaces are not metered yet (A2.3), so their GPU time comes from the hub's server start and the console's stop time,
priced at the rate card's GPU-hour price for the type (`cost_basis: rate_card_estimate`).

Slurm jobs, Kueue jobs and workspaces run on one of the project's Kubernetes clusters. When that cluster is listed
too, they carry `runs_on` and are left out of the GPU-hour totals (their GPU time is busy time of the cluster, which
counts each physical GPU once); their cost still counts, because it is billed.

The serverless pools belong to the platform; customers see their own token share of a pool, never the pool itself.
"""
import math
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import models as core
from ...adapters import billing as billing_mod
from ...adapters.gateway import get_gateway
from ...adapters.metering import get_metering
from ...adapters.telemetry import HOUR, GpuTarget, Point, get_telemetry, hours

DAY = 86400
KIND_SERVICES = {"bare_metal": {"bare_metal"}, "instance": {"gpu_instances", "confidential_ai"}, "cluster": {"k8s", "slurm"},
                 "deployment": {"inference", "serverless"}, "slurm": {"slurm"}, "job": {"jobs", "models"},
                 "workspace": {"workspaces"}, "serverless": {"serverless", "inference"}}
READ_SERVICES = ["observability", "inference", "serverless", "bare_metal", "k8s", "slurm", "gpu_instances", "jobs",
                 "workspaces", "models", "confidential_ai"]

# Serverless shared pools (A1.8) as the mock places them: GPU type and count per model. The real pools are sized by
# operations from P1 benchmarks; these are mock figures for a small fleet.
SERVERLESS_POOLS = {
    "llama-3.1-8b-instruct": ("H100", 2), "llama-3.3-70b-instruct": ("H200", 4), "qwen2.5-7b-instruct": ("H100", 2),
    "mistral-7b-instruct-v0.3": ("H100", 1), "gpt-oss-20b": ("H100", 1), "bge-m3": ("H100", 1),
    "bge-reranker-v2-m3": ("H100", 1),
}
POOL_PARAMS = {"llama-3.1-8b-instruct": 8, "llama-3.3-70b-instruct": 70, "qwen2.5-7b-instruct": 7.6,
               "mistral-7b-instruct-v0.3": 7.2, "gpt-oss-20b": 3.6, "bge-m3": 0.6, "bge-reranker-v2-m3": 0.6}


def now() -> float:
    """The metering system's clock: usage and utilisation are read as of the same moment."""
    m = get_metering()
    return m.clock() if hasattr(m, "clock") else time.time()


def window(days: int) -> tuple[float, float]:
    end = now()
    return end - days * DAY, end


def _ts(t: datetime | None) -> float | None:
    if t is None:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()


@dataclass
class Resource:
    kind: str
    id: str
    name: str
    organisation_id: str | None
    project_id: str | None
    gpu_type: str
    product: str                      # bare_metal | kubernetes | instances | dedicated | shared | serverless | slurm | jobs | workspaces
    href_kind: str
    region: str = ""
    intervals: list = field(default_factory=list)       # (start, end, gpus)
    cost: Decimal = Decimal("0")
    cost_basis: str = "rated_usage"
    gpus_now: float = 0.0
    profile: str = "seeded"
    load: dict | None = None
    hosts: list = field(default_factory=list)
    selector: dict = field(default_factory=dict)
    xid: int = 0
    runs_on: dict | None = None
    in_totals: bool = True
    extra: dict = field(default_factory=dict)

    def target(self) -> GpuTarget:
        return GpuTarget(self.kind, self.id, self.gpu_type, self.gpus_now or self.avg_gpus() or 1, self.profile, self.load,
                         self.hosts, self.selector, self.xid)

    def avg_gpus(self) -> float:
        span = sum(b - a for a, b, _ in self.intervals)
        return sum((b - a) * g for a, b, g in self.intervals) / span if span else 0.0


@dataclass
class Measured:
    gpu_hours: float = 0.0
    busy: float = 0.0
    covered: float = 0.0               # GPU-hours with telemetry
    sm_w: float = 0.0                  # SM active x GPU-hours (covered only)
    util_w: float = 0.0
    tensor_w: float = 0.0
    mem_w: float = 0.0
    power_wh: float = 0.0
    temp_max: float | None = None
    xid: int = 0
    by_day: dict = field(default_factory=lambda: defaultdict(lambda: [0.0, 0.0]))   # date -> [allocated, busy]
    by_hour: dict = field(default_factory=dict)                                     # hour -> Point (as measured)

    def add(self, other: "Measured") -> None:
        for k in ("gpu_hours", "busy", "covered", "sm_w", "util_w", "tensor_w", "mem_w", "power_wh"):
            setattr(self, k, getattr(self, k) + getattr(other, k))
        self.xid += other.xid
        if other.temp_max is not None:
            self.temp_max = other.temp_max if self.temp_max is None else max(self.temp_max, other.temp_max)
        for d, (a, b) in other.by_day.items():
            self.by_day[d][0] += a
            self.by_day[d][1] += b

    def pct(self, value: float, base: float) -> float:
        return round(100 * value / base, 1) if base else 0.0


def measure(r: Resource, start: float, end: float, series: dict[int, Point] | None = None) -> Measured:
    """Allocated and busy GPU-hours of a resource, hour by hour, from its intervals and its telemetry."""
    m = Measured()
    if series is None:
        series = get_telemetry().series(r.target(), start, end) if r.intervals else {}
    m.by_hour = series
    for a, b, g in r.intervals:
        a, b = max(a, start), min(b, end)
        for h in hours(a, b):
            frac = (min(b, h + HOUR) - max(a, h)) / HOUR
            gh = g * frac
            if gh <= 0:
                continue
            day = datetime.fromtimestamp(h, timezone.utc).date().isoformat()
            m.gpu_hours += gh
            m.by_day[day][0] += gh
            p = series.get(h)
            if p is None:
                continue
            m.covered += gh
            m.busy += gh * p.sm
            m.by_day[day][1] += gh * p.sm
            m.sm_w += gh * p.sm
            m.util_w += gh * p.util
            m.tensor_w += gh * p.tensor
            m.mem_w += gh * p.mem
            m.power_wh += gh * p.power_w
            m.temp_max = p.temp_c if m.temp_max is None else max(m.temp_max, p.temp_c)
    m.xid = sum(p.xid for p in series.values())
    return m


# ------------------------------------------------------------------------------------------- token records

def token_records(start: float, end: float, org_id: str | None = None) -> list[dict]:
    """Per-request token counts the gateway recorded (data plane and the console's playground path), normalised.
    Counts and timings only; nothing else of a request is ever kept."""
    g = get_gateway()
    adapters = {a.get("adapter_id"): a.get("endpoint_id") for a in getattr(g, "adapters", {}).values()}
    out = []
    for r in getattr(g, "token_records", []):
        if not start <= r["ts"] <= end or (org_id and r["organisation_id"] != org_id):
            continue
        rid = r.get("resource_id") or ""
        endpoint = rid if r.get("kind") == "dedicated" else adapters.get(rid) if r.get("kind") == "lora" else None
        out.append({"ts": r["ts"], "organisation_id": r["organisation_id"], "project_id": r["project_id"],
                    "endpoint_id": endpoint, "model": r.get("model"), "lane": r.get("kind"), "sku_prefix": r.get("sku_prefix"),
                    "input": r.get("input_tokens", 0), "cached": r.get("cache_read_input_tokens", 0),
                    "output": r.get("output_tokens", 0)})
    for r in getattr(g, "requests", []):
        if not start <= r["ts"] <= end or (org_id and r["organisation_id"] != org_id):
            continue
        out.append({"ts": r["ts"], "organisation_id": r["organisation_id"], "project_id": r["project_id"],
                    "endpoint_id": r.get("endpoint_id"), "model": None, "lane": "endpoint", "sku_prefix": None,
                    "input": r.get("input_tokens", 0), "cached": r.get("cache_read_input_tokens", 0),
                    "output": r.get("output_tokens", 0)})
    return out


def hourly_load(records: list[dict], capacity_tps: float) -> dict[int, float]:
    """Demand per hour: output tokens plus a tenth of prompt tokens (prefill is cheaper per token than decode),
    over what the GPUs sustain in an hour."""
    if capacity_tps <= 0:
        return {}
    acc: dict[int, float] = defaultdict(float)
    for r in records:
        acc[int(r["ts"] // HOUR * HOUR)] += r["output"] + 0.1 * (r["input"] + r["cached"])
    return {h: min(1.0, v / (capacity_tps * HOUR)) for h, v in acc.items()}


def capacity_tps(params_b: float, gpu_type: str, tp: int, replicas: float) -> float:
    from ..deploy.planner import GPU_SPEED, replica_tokens_per_second
    if gpu_type not in GPU_SPEED:
        gpu_type = "H100"
    return replica_tokens_per_second(params_b, gpu_type, max(1, tp)) * replicas


# ------------------------------------------------------------------------------------------- tenant resources

def _price(org_id: str, sku: str):
    return billing_mod.get_billing().price_for(org_id, sku)


def _line_kind(sku: str) -> tuple[str, str] | None:
    parts = sku.split(".")
    if sku.startswith("node.") and sku.endswith(".bare_metal"):
        return "bare_metal", "bare_metal"
    if not sku.startswith("gpu.") or len(parts) < 3:
        return None
    use = parts[2]
    if use == "cluster":
        return "cluster", "cluster"
    if use.startswith(("instance", "vm")):
        return "instance", "instance"
    if use == "enclave":
        return "instance", "enclave"
    if use == "serving":
        return "deployment", "deployment"
    if use == "slurm":
        return "slurm", "slurm_cluster"
    if use == "jobs":
        return "job", "job"
    if use == "training":
        return "job", "training_job"
    return None


def org_resources(db: Session, org_id: str, start: float, end: float, project_id: str | None = None) -> list[Resource]:
    """Every GPU-holding resource of an organisation (optionally one project) with GPU time in the window."""
    from ..platform import models as pm
    from ..workloads.tables import SlurmCluster, SlurmJob, Workspace
    from ..deploy.tables import Deployment

    s, e = datetime.fromtimestamp(start, timezone.utc), datetime.fromtimestamp(end, timezone.utc)
    lines = [ln for ln in get_metering().compute_usage(org_id, s, e).lines
             if ln.organisation_id == org_id and (project_id is None or ln.project_id == project_id)]
    found: dict[tuple, Resource] = {}
    for ln in lines:
        kk = _line_kind(ln.sku)
        if kk is None:
            continue
        kind, href = kk
        gpu = ln.sku.split(".")[1]
        rid = ln.resource_id
        if kind == "slurm":
            if rid.startswith("slurm:"):
                rid = rid.split(":")[1]
            else:
                job = db.scalar(select(SlurmJob).where(SlurmJob.id == rid, SlurmJob.organisation_id == org_id))
                rid = job.cluster_id if job else rid
        key = (kind, rid)
        r = found.get(key)
        if r is None:
            r = found[key] = Resource(kind, rid, rid[:8], org_id, ln.project_id, gpu, "", href)
            r.extra["skus"] = set()
        a, b = ln.ts_start.timestamp(), ln.ts_end.timestamp()
        per_gpu = ln.quantity
        if kind == "bare_metal":
            alloc = db.scalar(select(core.BareMetalAllocation).where(core.BareMetalAllocation.id == rid,
                                                                     core.BareMetalAllocation.organisation_id == org_id))
            per_gpu = ln.quantity * (alloc.gpus_per_node if alloc else 8)
        if b > a:
            r.intervals.append((a, b, per_gpu / (b - a)))
        price = _price(org_id, ln.sku)
        r.cost += Decimal(str(ln.quantity)) / price.units_per_pricing_unit * price.unit_price
        r.extra["skus"].add(ln.sku)

    # Workspaces: not metered yet; GPU time from the hub's start time to the console's stop time.
    from ..workloads.adapters.jupyterhub import get_hub
    hub = get_hub()
    q = select(Workspace).where(Workspace.organisation_id == org_id, Workspace.gpus > 0)
    if project_id:
        q = q.where(Workspace.project_id == project_id)
    for w in db.scalars(q):
        srv = getattr(hub, "servers", {}).get((w.hub_user, w.name))
        a = srv["started"] if srv else _ts(w.created_at)
        b = _ts(w.stopped_at) if w.status == "stopped" and w.stopped_at else end
        if srv and srv.get("stopped") and w.stopped_at is None:
            b = a
        a, b = max(a, start), min(b, end)
        if b <= a:
            continue
        cluster = _attached_cluster(db, org_id, w.project_id)
        gpu = cluster.gpu_type if cluster else "H100"
        r = Resource("workspace", w.id, w.name, org_id, w.project_id, gpu, "kubernetes", "workspace",
                     cost_basis="rate_card_estimate")
        r.intervals.append((a, b, float(w.gpus)))
        price = _price(org_id, f"gpu.{gpu}.workspace")
        r.cost = Decimal(str((b - a) * w.gpus)) / price.units_per_pricing_unit * price.unit_price
        r.extra["skus"] = {f"gpu.{gpu}.workspace"}
        r.gpus_now = float(w.gpus) if w.status != "stopped" else 0.0
        found[("workspace", w.id)] = r

    out = list(found.values())
    for r in out:
        _describe(db, r, org_id, start, end, pm, SlurmCluster, Deployment)
    listed = {(r.kind, r.id) for r in out}
    for r in out:
        if r.runs_on and ("cluster", r.runs_on["id"]) in listed:
            r.in_totals = False
    return sorted(out, key=lambda r: (r.kind, r.name, r.id))


def _attached_cluster(db: Session, org_id: str, project_id: str):
    return db.scalar(select(core.Cluster).join(core.ProjectCluster, core.ProjectCluster.cluster_id == core.Cluster.id)
                     .where(core.ProjectCluster.project_id == project_id, core.Cluster.organisation_id == org_id,
                            core.Cluster.type == "kubernetes"))


def _describe(db, r: Resource, org_id: str, start: float, end: float, pm, SlurmCluster, Deployment) -> None:
    """Name, current GPUs, region, telemetry profile and label selector of a resource."""
    from ..baremetal.models import Host
    from ..workloads.tables import WorkloadJob
    cat_region = _default_region()
    r.region = cat_region
    live_alloc = db.scalar(select(pm.Allocation).where(pm.Allocation.organisation_id == org_id,
                                                       pm.Allocation.resource_id == r.id).order_by(pm.Allocation.started_at.desc()))
    if r.kind == "bare_metal":
        a = db.scalar(select(core.BareMetalAllocation).where(core.BareMetalAllocation.id == r.id,
                                                             core.BareMetalAllocation.organisation_id == org_id))
        hosts = list(db.scalars(select(Host).where(Host.allocation_id == r.id, Host.organisation_id == org_id).order_by(Host.name)))
        r.product = "bare_metal"
        if a:
            r.name = a.name
            r.gpus_now = float(a.nodes * a.gpus_per_node) if a.status == "allocated" else 0.0
        r.hosts = [(h.name, list(range(h.gpu_count))) for h in hosts]
        if hosts:
            r.region = region_of_site(hosts[0].site)
        r.extra["host_ids"] = [h.id for h in hosts]
        r.xid = xid_events(db, [h.id for h in hosts], start)
    elif r.kind == "cluster":
        c = db.scalar(select(core.Cluster).where(core.Cluster.id == r.id, core.Cluster.organisation_id == org_id))
        d = db.scalar(select(pm.PlatformCluster).where(pm.PlatformCluster.cluster_id == r.id, pm.PlatformCluster.organisation_id == org_id))
        r.product = "kubernetes"
        if c:
            r.name = c.name
            r.gpus_now = float(d.node_count * d.gpus_per_node) if d and c.status not in ("deleted",) else 0.0
            r.selector = {"cluster": c.rafay_cluster_id or c.id}
            r.extra["nodes"] = d.node_count if d else None
            r.extra["shape"] = d.shape if d else None
        if d:
            r.region = d.region
    elif r.kind == "instance":
        i = db.scalar(select(pm.GpuInstance).where(pm.GpuInstance.id == r.id, pm.GpuInstance.organisation_id == org_id))
        r.product = "instances"
        if i:
            r.name, r.region = i.name, i.region
            r.gpus_now = float(i.gpus) if i.status == "running" else 0.0
            r.selector = {"namespace": f"inst-{i.id[:8]}"}
            r.extra.update(sku_id=i.sku_id, pricing=i.pricing, fraction=i.gpus)
        else:
            e = db.scalar(select(pm.Enclave).where(pm.Enclave.id == r.id, pm.Enclave.organisation_id == org_id))
            if e:
                r.name, r.region = e.name, e.region
                r.gpus_now = 1.0 if e.status == "running" else 0.0
    elif r.kind == "deployment":
        ep = db.scalar(select(core.Endpoint).where(core.Endpoint.id == r.id, core.Endpoint.organisation_id == org_id))
        dep = db.scalar(select(Deployment).where(Deployment.endpoint_id == r.id, Deployment.organisation_id == org_id))
        r.product = "shared" if ep is not None and ep.routing == "llm-d" else "dedicated"
        r.profile = "inference"
        r.extra["endpoint_id"] = r.id
        params = 8.0
        if ep:
            r.name = ep.name
            r.gpus_now = float(ep.min_replicas * ep.gpus_per_replica) if ep.status != "deleted" else 0.0
            r.extra.update(model=ep.model_name, tp=ep.gpus_per_replica, replicas=ep.min_replicas, engine=ep.engine)
            r.selector = {"namespace": ".+", "pod": f"{_re(ep.name)}-.*"}
            params = _endpoint_params(db, ep)
        if dep:
            r.id, r.name, r.href_kind = dep.id, dep.name, "deployment"
            r.extra["serverless_name"] = (dep.source or {}).get("serverless_name")
            params = (dep.source or {}).get("active_params_b") or (dep.source or {}).get("params_b") or params
        else:
            r.href_kind = "endpoint"
            r.extra["serverless_name"] = _serverless_equivalent(db, ep) if ep else None
        r.extra["base_model"] = (base_model(db, ep) if ep else None) or r.extra.get("serverless_name")
        r.extra["params_b"] = params
        recs = [x for x in token_records(start, end, org_id) if x["endpoint_id"] == r.extra["endpoint_id"]]
        r.extra["tokens"] = recs
        cap = capacity_tps(params, r.gpu_type, int(r.extra.get("tp") or 1), max(1, r.extra.get("replicas") or 1))
        r.extra["capacity_tps"] = cap
        r.load = hourly_load(recs, cap)
    elif r.kind == "slurm":
        sc = db.scalar(select(SlurmCluster).where(SlurmCluster.id == r.id, SlurmCluster.organisation_id == org_id))
        r.product, r.profile = "slurm", "training"
        if sc:
            r.name = sc.name
            r.runs_on = {"kind": "cluster", "id": sc.host_cluster_id}
            r.selector = {"cluster": sc.host_cluster_id, "namespace": "slurm.*"}
        r.gpus_now = _now_gpus(r, end)
    elif r.kind == "job":
        r.product, r.profile = ("jobs", "training")
        j = db.scalar(select(WorkloadJob).where(WorkloadJob.id == r.id, WorkloadJob.organisation_id == org_id))
        if j:
            r.name = j.name
            c = _attached_cluster(db, org_id, j.project_id)
            if c:
                r.runs_on = {"kind": "cluster", "id": c.id}
            r.selector = {"pod": f"{_re(j.name)}-.*"}
        else:
            t = db.scalar(select(core.TrainingJob).where(core.TrainingJob.id == r.id, core.TrainingJob.organisation_id == org_id))
            if t:
                m = db.get(core.Model, t.model_id)
                r.name = f"fine-tune {m.name}" if m else r.name
                r.selector = {"pod": f"train-{r.id[:8]}-.*"}
        r.gpus_now = _now_gpus(r, end)
    elif r.kind == "workspace":
        r.product, r.profile = "workspaces", "interactive"
        w_project = r.project_id
        c = _attached_cluster(db, org_id, w_project)
        if c:
            r.runs_on = {"kind": "cluster", "id": c.id}
        r.selector = {"pod": f"jupyter-.*-{_re(r.name)}"}
    if live_alloc is not None and r.kind in ("cluster", "instance"):
        r.region = live_alloc.region


def xid_events(db: Session, host_ids: list[str], since: float) -> int:
    """Xid events the break-fix intake recorded for these hosts since `since` (B.9). Events are recorded at the time
    they arrive, so later ones count too."""
    from ..baremetal.models import HealthEvent
    if not host_ids:
        return 0
    return sum(1 for ev in db.scalars(select(HealthEvent).where(HealthEvent.host_id.in_(host_ids)))
               if ev.code.upper().startswith("XID") and (_ts(ev.at) or 0) >= since)


def _now_gpus(r: Resource, end: float) -> float:
    for a, b, g in r.intervals:
        if b >= end - 1:
            return g
    return 0.0


def _re(name: str) -> str:
    import re
    return re.escape(name)


def _endpoint_params(db: Session, ep: core.Endpoint) -> float:
    from ..deploy.routes import _params_from
    route = db.scalar(select(core.EndpointRoute).where(core.EndpointRoute.endpoint_id == ep.id,
                                                       core.EndpointRoute.organisation_id == ep.organisation_id)
                      .order_by(core.EndpointRoute.traffic_percent.desc()))
    if route is not None:
        v = db.get(core.ModelVersion, route.model_version_id)
        m = db.get(core.Model, v.model_id) if v else None
        if m is not None:
            return _params_from(f"{m.base_model or ''} {m.name}")
    return _params_from(ep.model_name)


def _route_model(db: Session, ep: core.Endpoint):
    route = db.scalar(select(core.EndpointRoute).where(core.EndpointRoute.endpoint_id == ep.id,
                                                       core.EndpointRoute.organisation_id == ep.organisation_id)
                      .order_by(core.EndpointRoute.traffic_percent.desc()))
    if route is None:
        return None, None
    v = db.get(core.ModelVersion, route.model_version_id)
    return v, (db.get(core.Model, v.model_id) if v else None)


def base_model(db: Session, ep: core.Endpoint) -> str | None:
    """The model an endpoint serves (its main route's model), for grouping economics by model."""
    _, m = _route_model(db, ep)
    return m.name if m else None


def _serverless_equivalent(db: Session, ep: core.Endpoint) -> str | None:
    """The serverless model serving the same weights as a dedicated endpoint, if the pool has one."""
    from ..inference.catalogue import SERVERLESS, _by_repo
    v, m = _route_model(db, ep)
    if m is None:
        return None
    if m.name in SERVERLESS:
        return m.name
    base = _by_repo(m.base_model or "")
    return None if base is None or getattr(v, "kind", "") == "lora" else (base if base in SERVERLESS else None)


def _default_region() -> str:
    from ..platform.catalogue import get_catalogue
    return get_catalogue().default_region


def region_of_site(site: str) -> str:
    """Inventory site slug to catalogue region: syd1 -> au-syd-1."""
    from ..platform.catalogue import get_catalogue
    cat = get_catalogue()
    s = (site or "").lower()
    for r in cat.regions:
        parts = r.id.split("-")
        if len(parts) == 3 and (s == f"{parts[1]}{parts[2]}" or s == r.id or s.startswith(parts[1])):
            return r.id
    return cat.default_region


# ------------------------------------------------------------------------------------------- platform pools

def serverless_pools(start: float, end: float) -> list[Resource]:
    """The platform's shared serverless pools: always held, loaded by every tenant's serverless traffic."""
    from ..inference.catalogue import published_serverless
    published = published_serverless()
    recs = token_records(start, end)
    out = []
    for model, (gpu, n) in SERVERLESS_POOLS.items():
        if model not in published:
            continue
        r = Resource("serverless", f"pool:{model}", model, None, None, gpu, "serverless", "serverless_model",
                     region=_default_region(), cost_basis="platform")
        r.intervals = [(start, end, float(n))]
        r.gpus_now = float(n)
        r.profile = "inference"
        mine = [x for x in recs if x["model"] == model and x["lane"] in ("serverless", "batch", "reserved")]
        r.extra.update(tokens=mine, params_b=POOL_PARAMS.get(model, 8), model=model)
        cap = capacity_tps(POOL_PARAMS.get(model, 8), gpu, 1, n)
        r.extra["capacity_tps"] = cap
        r.load = hourly_load(mine, cap)
        r.selector = {"namespace": "serverless", "pod": f"{_re(model)}-.*"}
        out.append(r)
    return out


def all_orgs(db: Session) -> list[core.Organisation]:
    return list(db.scalars(select(core.Organisation).order_by(core.Organisation.name)))


def gpus_ceil(x: float) -> int:
    return max(1, math.ceil(x - 1e-9))
