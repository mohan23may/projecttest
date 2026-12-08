"""The physical fleet: which server's GPUs each live resource holds right now.

Bare-metal allocations hold whole hosts (`bm_hosts.allocation_id`). Everything else runs on the nodes behind the
platform's GPU pools: one 8-GPU node per eight GPUs of each catalogue pool (`regions[].pools`). Live clusters,
instances, dedicated and shared endpoints, serverless pools and fine-tuning jobs are packed onto those nodes in the
order they started (first fit; fractional instances share a GPU), the way the scheduler would have placed them.
Workloads that run inside a listed tenant cluster (Slurm, Kueue jobs, workspaces) are already inside its GPUs.
The mock DCIM puts these nodes in racks, and their live power is the sum of their GPUs' telemetry.
"""
import math
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...adapters.dcim import SERVER_ENVELOPES, site_slug
from ...adapters.telemetry import HOUR, Point, get_telemetry, spec
from . import resources as res


@dataclass
class PNode:
    name: str
    kind: str                 # bare_metal | pool
    region: str
    gpu_type: str
    gpu_count: int
    host: object | None = None
    slots: list = field(default_factory=list)      # per GPU index: [(resource key, share)]

    def free(self, i: int) -> float:
        return 1.0 - sum(s for _, s in self.slots[i])


@dataclass
class Fleet:
    nodes: list[PNode]
    resources: dict                       # key -> Resource
    points: dict                          # key -> Point now
    unplaced: list                        # keys that did not fit
    at: float

    def node_power(self, node: PNode, readings=None) -> dict:
        """Live server power (W), GPU temperatures and SM active per GPU, from the GPUs' telemetry."""
        s = spec(node.gpu_type)
        env = SERVER_ENVELOPES.get(node.gpu_type, SERVER_ENVELOPES["H100"])
        off = node.host is not None and getattr(node.host, "power_state", "On") == "Off" and not any(node.slots)
        gpu_w, temps, sms = [], [], []
        for i in range(node.gpu_count):
            w = t = sm = 0.0
            used = 0.0
            for key, share in node.slots[i]:
                p = self.points.get(key)
                if p is None:
                    continue
                w += share * p.power_w
                t = max(t, p.temp_c)
                sm += share * p.sm
                used += share
            if off:
                w, t = 0.0, 0.0
            else:
                w += (1 - used) * s["idle_w"]
                t = max(t, 30 + 45 * s["idle_w"] / s["tdp_w"]) if used < 1 else t
            gpu_w.append(w)
            temps.append(t)
            sms.append(sm)
        avg_sm = sum(sms) / len(sms) if sms else 0
        nongpu_max = env["max_w"] - node.gpu_count * s["tdp_w"]
        server = 60.0 if off else env["nongpu_idle_w"] + max(0, nongpu_max - env["nongpu_idle_w"]) * avg_sm + sum(gpu_w)
        if readings is not None and node.host is not None and getattr(node.host, "bmc_address", ""):
            live = readings.host(node.host.bmc_address)
            if live and live.get("power_w") is not None:
                server = float(live["power_w"])
        return {"power_w": round(server, 1), "gpu_temp_max_c": round(max(temps), 1) if temps else None,
                "sm_active_pct": round(avg_sm * 100, 1), "gpu_power_w": [round(x, 1) for x in gpu_w]}


def pool_nodes() -> list[PNode]:
    from ..platform.catalogue import get_catalogue
    out = []
    for r in get_catalogue().regions:
        for gpu, n in sorted(r.pools.items()):
            for i in range(math.ceil(n / 8)):
                out.append(PNode(f"{site_slug(r.id)}-{gpu.lower()}-n{i + 1:02d}", "pool", r.id, gpu,
                                 min(8, n - 8 * i), slots=[[] for _ in range(min(8, n - 8 * i))]))
    return out


def bm_nodes(db: Session) -> list[PNode]:
    from ..baremetal.models import Host
    out = []
    for h in db.scalars(select(Host).where(Host.in_inventory.is_(True)).order_by(Host.name)):
        out.append(PNode(h.name, "bare_metal", res.region_of_site(h.site), h.gpu_type, h.gpu_count, h,
                         [[] for _ in range(h.gpu_count)]))
    return out


def build(db: Session, at: float | None = None) -> Fleet:
    at = res.now() if at is None else at
    start, end = at - HOUR, at
    live: list = []
    for org in res.all_orgs(db):
        live += [r for r in res.org_resources(db, org.id, start, end) if r.gpus_now > 0 and r.in_totals]
    live += res.serverless_pools(start, end)
    nodes = bm_nodes(db) + pool_nodes()
    by_host = {n.host.id: n for n in nodes if n.host is not None}
    keyed = {(r.kind, r.id): r for r in live}
    unplaced = []

    def first_start(r):
        return min((a for a, _, _ in r.intervals), default=at)

    for key, r in sorted(keyed.items(), key=lambda kv: (first_start(kv[1]), kv[0])):
        if r.kind == "bare_metal":
            for hid in r.extra.get("host_ids", []):
                n = by_host.get(hid)
                if n is not None:
                    for i in range(n.gpu_count):
                        n.slots[i].append((key, 1.0))
            continue
        need = r.gpus_now
        pool = [n for n in nodes if n.kind == "pool" and n.gpu_type == r.gpu_type and n.region == r.region] or \
               [n for n in nodes if n.kind == "pool" and n.gpu_type == r.gpu_type]
        placed: list[tuple] = []
        whole = need >= 1
        for n in pool:
            for i in range(n.gpu_count):
                if need <= 1e-9:
                    break
                free = n.free(i)
                take = min(free, need) if not whole else (1.0 if free >= 1 - 1e-9 else 0.0)
                if take > 1e-9:
                    placed.append((n, i, take))
                    need -= take
            if need <= 1e-9:
                break
        if need > 1e-9:
            unplaced.append({"kind": r.kind, "id": r.id, "gpus": r.gpus_now, "gpu_type": r.gpu_type, "region": r.region})
            continue
        for n, i, take in placed:
            n.slots[i].append((key, take))
        hosts: dict[str, list[int]] = {}
        for n, i, _ in placed:
            hosts.setdefault(n.name, []).append(i)
        r.hosts = list(hosts.items())
    tel = get_telemetry()
    hour = int(at // HOUR * HOUR)
    points: dict = {}
    for key, r in keyed.items():
        s = tel.series(r.target(), hour, hour + HOUR)
        points[key] = s.get(hour) or Point(0, 0, 0, 0, spec(r.gpu_type)["idle_w"], 30)
    return Fleet(nodes, keyed, points, unplaced, at)
