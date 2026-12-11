"""Utilisation, recommendations and token economics (programme A1.23, F.6, section 14.6, P2).

Definitions (docs/FLEET.md):
- GPU-hours allocated: GPU time held, from the metering system's usage lines (what is billed).
- GPU-hours busy: allocated GPU-hours x SM active in each hour: `DCGM_FI_PROF_SM_UTIL_RATIO` at dcgm-exporter 4.10.0
  (DCGM field 1002, formerly `DCGM_FI_PROF_SM_ACTIVE`), read through the TelemetryAdapter. `DCGM_FI_DEV_GPU_UTIL_RATIO`
  is shown beside it as `gpu_util_pct` and never used for "busy": it counts any kernel running, so it overstates.
- utilisation_pct = busy / allocated (hours without telemetry count as not busy); sm_active_pct = SM active averaged
  over the hours that have telemetry; telemetry_coverage_pct = share of allocated GPU-hours with telemetry.
- cost: the rated usage of the resource in the window (rate card or contract price); idle_cost = cost x (1 - utilisation).
"""
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from ... import config, models as core
from ...adapters import billing as billing_mod
from ...adapters.billing import CURRENCY
from . import economics as eco, resources as res
from .resources import Measured, Resource, measure

LOW_UTILISATION_PCT = 20.0        # below this, sustained: release, rightsize, scale to zero or move to serverless
RELEASE_UTILISATION_PCT = 5.0     # below this an instance, cluster or server is effectively unused
HIGH_UTILISATION_PCT = 85.0       # above this, sustained: scale out
MEMORY_HIGH_PCT = 90.0            # above this: larger GPU
SUSTAINED_HOURS = 6.0             # a rule fires only on at least this many hours of allocation in the window
MILLION = Decimal(1_000_000)


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _money(x) -> str:
    return str(Decimal(x).quantize(Decimal("0.01")))


def _money_fine(x) -> str:
    """Amounts that can be fractions of a cent (the price of a few thousand tokens): six decimal places."""
    return str(Decimal(x).quantize(Decimal("0.000001")))


def _f(x: float, n: int = 1) -> float:
    return round(float(x), n)


# ------------------------------------------------------------------------------------------- recommendations

def serverless_cost(org_id: str, model: str, tokens_in: float, cached: float, out: float) -> Decimal | None:
    from ..inference.catalogue import SERVERLESS
    if model not in SERVERLESS:
        return None
    b = billing_mod.get_billing()
    total = Decimal(0)
    for meter, qty in (("input_tokens", tokens_in), ("cache_read_input_tokens", cached), ("output_tokens", out)):
        p = b.price_for(org_id, f"serverless.{model}.{meter}")
        total += Decimal(str(qty)) / p.units_per_pricing_unit * p.unit_price
    return total


def token_totals(recs: list[dict]) -> tuple[int, int, int]:
    return (sum(r["input"] for r in recs), sum(r["cached"] for r in recs), sum(r["output"] for r in recs))


def recommend(r: Resource, m: Measured, util: float, mem: float) -> dict | None:
    """Deterministic rules, first match wins (docs/FLEET.md, "Recommendations")."""
    hours_held = m.gpu_hours / max(r.avg_gpus(), 1e-9) if r.intervals else 0
    if m.xid > 0 or r.xid > 0:
        n = max(m.xid, r.xid)
        return {"code": "health_check", "severity": "critical",
                "message": f"{n} Xid error{'s' if n != 1 else ''} reported by the GPUs in this window. Run a health check; "
                           "bare-metal servers are replaced automatically through break-fix when the code is fatal.",
                "link": {"kind": "break_fix", "path": "/v1/bare-metal/tickets"}}
    if m.covered and mem > MEMORY_HIGH_PCT and r.kind in ("job", "instance", "bare_metal", "cluster", "workspace", "slurm"):
        return {"code": "larger_gpu", "severity": "warning",
                "message": f"GPU memory is {mem:.0f}% used. Move to a GPU with more memory (H100 80 GB to H200 141 GB "
                           "or B200 180 GB) or reduce batch size to avoid out-of-memory failures.", "link": None}
    if hours_held < SUSTAINED_HOURS or not m.covered:
        return None
    if util > HIGH_UTILISATION_PCT:
        return {"code": "scale_out", "severity": "info",
                "message": f"Busy {util:.0f}% of the time it was held. Add replicas or nodes before queues and latency grow.",
                "link": None}
    if util >= LOW_UTILISATION_PCT:
        return None
    if r.kind == "deployment":
        recs = r.extra.get("tokens", [])
        model = r.extra.get("serverless_name")
        i, c, o = token_totals(recs)
        sc = serverless_cost(r.organisation_id, model, i, c, o) if model else None
        if sc is not None and sc < r.cost:
            return {"code": "move_to_serverless", "severity": "warning",
                    "message": f"Busy only {util:.0f}% of the time. The same {i + c + o:,} tokens on the serverless "
                               f"{model} pool would have cost {_money_fine(sc)} {CURRENCY} instead of {_money(r.cost)} {CURRENCY} "
                               "of GPU time.", "link": {"kind": "serverless_model", "path": "/v1/inference/serverless/models"},
                    "serverless_cost": _money_fine(sc), "dedicated_cost": _money(r.cost)}
        return {"code": "scale_to_zero", "severity": "warning",
                "message": f"Busy only {util:.0f}% of the time. Set min_replicas to 0 so it scales to zero when idle "
                           f"(idle cost in this window: {_money(r.cost * Decimal(str(1 - util / 100)))} {CURRENCY}).",
                "link": {"kind": "deployment", "path": f"/v1/deployments/{r.id}"} if r.href_kind == "deployment" else None}
    if r.kind in ("instance", "cluster", "bare_metal"):
        if util < RELEASE_UTILISATION_PCT:
            return {"code": "release", "severity": "warning",
                    "message": f"Busy {util:.1f}% of the time. Release it if it is not needed; it is billed while held.",
                    "link": None}
        what = {"instance": "a fractional GPU SKU", "cluster": "fewer nodes", "bare_metal": "fewer servers"}[r.kind]
        return {"code": "rightsize", "severity": "info",
                "message": f"Busy {util:.0f}% of the time. Rightsize to {what} or share it across more workloads.",
                "link": None}
    return None


# ------------------------------------------------------------------------------------------- customer views

def resource_out(r: Resource, m: Measured) -> dict:
    util = m.pct(m.busy, m.gpu_hours)
    mem = m.pct(m.mem_w, m.covered)
    cost = r.cost
    idle = cost * Decimal(str(1 - util / 100))
    return {"kind": r.kind, "id": r.id, "name": r.name, "project_id": r.project_id, "gpu_type": r.gpu_type,
            "region": r.region, "gpus": _f(r.gpus_now or r.avg_gpus(), 3), "live": r.gpus_now > 0,
            "gpu_hours_allocated": _f(m.gpu_hours, 2), "gpu_hours_busy": _f(m.busy, 2), "utilisation_pct": util,
            "sm_active_pct": m.pct(m.sm_w, m.covered), "gpu_util_pct": m.pct(m.util_w, m.covered),
            "tensor_active_pct": m.pct(m.tensor_w, m.covered), "memory_used_pct": mem,
            "power_w_avg": _f(m.power_wh / m.covered, 1) if m.covered else None,
            "temp_c_max": _f(m.temp_max, 1) if m.temp_max is not None else None, "xid_errors": max(m.xid, r.xid),
            "telemetry_coverage_pct": m.pct(m.covered, m.gpu_hours), "cost": _money(cost), "idle_cost": _money(idle),
            "cost_basis": r.cost_basis, "href_kind": r.href_kind, "runs_on": r.runs_on, "in_totals": r.in_totals,
            "recommendation": recommend(r, m, util, mem)}


def project_resources(db: Session, project: core.Project, kinds: set[str], start: float, end: float) -> list[Resource]:
    return [r for r in res.org_resources(db, project.organisation_id, start, end, project.id) if r.kind in kinds]


def customer_utilisation(db: Session, org_id: str, project_id: str | None, kinds: set[str], days: int) -> dict:
    """One project's (or, for operators, one organisation's) GPU utilisation. Every read filters on `org_id`."""
    start, end = res.window(days)
    items, total = [], Measured()
    cost = idle = Decimal(0)
    gpus_now = 0.0
    for r in res.org_resources(db, org_id, start, end, project_id):
        if r.kind not in kinds:
            continue
        m = measure(r, start, end)
        out = resource_out(r, m)
        items.append(out)
        cost += r.cost
        idle += Decimal(out["idle_cost"])
        if r.in_totals:
            total.add(m)
            gpus_now += r.gpus_now
    util = total.pct(total.busy, total.gpu_hours)
    days_out = []
    d0 = datetime.fromtimestamp(start, timezone.utc).date()
    d1 = datetime.fromtimestamp(end, timezone.utc).date()
    d = d0
    while d <= d1:
        a, b = total.by_day.get(d.isoformat(), (0.0, 0.0))
        days_out.append({"date": d.isoformat(), "gpu_hours_allocated": _f(a, 2), "gpu_hours_busy": _f(b, 2),
                         "utilisation_pct": round(100 * b / a, 1) if a else 0.0})
        d = d.fromordinal(d.toordinal() + 1)
    return {"organisation_id": org_id, "project_id": project_id, "days": days,
            "window": {"start": _iso(start), "end": _iso(end)}, "currency": CURRENCY,
            "totals": {"gpus_allocated": _f(gpus_now, 3), "gpu_hours_allocated": _f(total.gpu_hours, 2),
                       "gpu_hours_busy": _f(total.busy, 2), "utilisation_pct": util,
                       "sm_active_pct": total.pct(total.sm_w, total.covered),
                       "gpu_util_pct": total.pct(total.util_w, total.covered),
                       "memory_used_pct": total.pct(total.mem_w, total.covered),
                       "power_kwh": _f(total.power_wh / 1000, 2), "cost": _money(cost), "idle_cost": _money(idle)},
            "by_day": days_out, "resources": items,
            "thresholds": {"low_utilisation_pct": LOW_UTILISATION_PCT, "release_utilisation_pct": RELEASE_UTILISATION_PCT,
                           "high_utilisation_pct": HIGH_UTILISATION_PCT, "memory_high_pct": MEMORY_HIGH_PCT,
                           "sustained_hours": SUSTAINED_HOURS}}


def resource_detail(db: Session, project: core.Project, kinds: set[str], kind: str, rid: str, days: int) -> dict | None:
    from ...adapters.telemetry import get_telemetry
    start, end = res.window(days)
    match = [r for r in project_resources(db, project, kinds, start, end) if r.kind == kind and r.id == rid]
    if not match:
        return None
    r = match[0]
    if not r.hosts and r.gpus_now > 0 and r.kind != "bare_metal":
        from . import physical
        fleet = physical.build(db, end)
        placed = fleet.resources.get((r.kind, r.id))
        if placed is not None:
            r.hosts = placed.hosts
    tel = get_telemetry()
    series = tel.series(r.target(), start, end) if r.intervals else {}
    m = measure(r, start, end, series)
    held = lambda h: any(a < h + 3600 and b > h for a, b, _ in r.intervals)
    series = {h: p for h, p in series.items() if held(h)}          # only the hours it was held
    gpus = [g.__dict__ for g in tel.gpus(r.target(), end)] if r.gpus_now > 0 else []
    return {"resource": resource_out(r, m), "days": days, "window": {"start": _iso(start), "end": _iso(end)},
            "hosts": [{"host": h, "gpu_indices": idx} for h, idx in r.hosts],
            "gpus": gpus,
            "series": [{"ts": _iso(h), "util_pct": _f(p.util * 100), "sm_active_pct": _f(p.sm * 100),
                        "tensor_active_pct": _f(p.tensor * 100), "memory_used_pct": _f(p.mem * 100),
                        "power_w": _f(p.power_w), "temp_c": _f(p.temp_c), "xid_errors": p.xid}
                       for h, p in sorted(series.items())]}


def _rate(org_id: str, sku_prefix: str | None, rec: dict) -> Decimal:
    if not sku_prefix:
        return Decimal(0)
    b = billing_mod.get_billing()
    total = Decimal(0)
    for meter, key in (("input_tokens", "input"), ("cache_read_input_tokens", "cached"), ("output_tokens", "output")):
        if rec[key]:
            p = b.price_for(org_id, f"{sku_prefix}.{meter}")
            total += Decimal(rec[key]) / p.units_per_pricing_unit * p.unit_price
    return total


# Under this many output tokens in the window a cost per million tokens is mostly idle GPU time divided by a handful of
# tokens: the row says "too little traffic to compare" and leaves out the comparison with serverless.
MIN_COMPARE_OUTPUT_TOKENS = 100_000


def _token_row(name, kind, gpu_type, gpus, gpu_hours, busy, recs, cost, serverless) -> dict:
    i, c, o = token_totals(recs)
    comparable = o >= MIN_COMPARE_OUTPUT_TOKENS
    tph = o / gpu_hours if gpu_hours else None
    tps = o / (busy * 3600) if busy else None
    cpm = cost / (Decimal(o) / MILLION) if o else None
    cheaper = None
    if serverless is not None and comparable and kind != "serverless":
        cheaper = "dedicated" if cost <= serverless else "serverless"
    return {"name": name, "kind": kind, "gpu_type": gpu_type, "gpus": gpus, "gpu_hours": _f(gpu_hours, 2) if gpu_hours is not None else None,
            "requests": len(recs), "input_tokens": i, "cached_tokens": c, "output_tokens": o,
            "tokens_per_gpu_hour": round(tph) if tph is not None else None,
            "output_tokens_per_sec_per_gpu": _f(tps, 1) if tps is not None else None,
            "cost": _money_fine(cost) if kind == "serverless" else _money(cost),
            "cost_per_million_tokens": _money(cpm) if cpm is not None else None,
            "serverless_cost_same_tokens": _money_fine(serverless) if serverless is not None else None, "cheaper": cheaper,
            "comparable": comparable, "min_output_tokens": MIN_COMPARE_OUTPUT_TOKENS}


def customer_tokens(db: Session, project: core.Project, kinds: set[str], days: int) -> dict:
    """Tokens and their GPU economics per dedicated or shared deployment and per serverless model the project used.
    cost_per_million_tokens is per million output tokens (P2): cost / output tokens x 1,000,000."""
    start, end = res.window(days)
    org = project.organisation_id
    rows = []
    if "deployment" in kinds:
        for r in project_resources(db, project, {"deployment"}, start, end):
            m = measure(r, start, end)
            recs = r.extra.get("tokens", [])
            i, c, o = token_totals(recs)
            model = r.extra.get("serverless_name")
            sc = serverless_cost(org, model, i, c, o) if model else None
            row = _token_row(r.name, r.product, r.gpu_type, _f(r.gpus_now or r.avg_gpus(), 3), m.gpu_hours, m.busy, recs,
                             r.cost, sc)
            row.update(id=r.id, href_kind=r.href_kind, model=r.extra.get("model"), serverless_model=model)
            rows.append(row)
    if "serverless" in kinds:
        recs = [x for x in res.token_records(start, end, org) if x["project_id"] == project.id]
        pools = {p.extra["model"]: p for p in res.serverless_pools(start, end)}
        by_model: dict[str, list] = defaultdict(list)
        for x in recs:
            if x["lane"] in ("serverless", "batch", "reserved"):
                by_model[x["model"]].append(x)
        for model, mine in sorted(by_model.items()):
            pool = pools.get(model)
            cost = sum((_rate(org, x["sku_prefix"], x) for x in mine), Decimal(0))
            gh = busy = None
            if pool is not None:
                pm_ = measure(pool, start, end)
                pool_out = sum(x["output"] for x in pool.extra["tokens"]) or 1
                share = sum(x["output"] for x in mine) / pool_out
                gh, busy = pm_.gpu_hours * share, pm_.busy * share
            row = _token_row(model, "serverless", pool.gpu_type if pool else None, None, gh, busy, mine, cost, None)
            row.update(id=f"serverless:{model}", href_kind="serverless_model", model=model, serverless_model=model)
            rows.append(row)
    return {"project_id": project.id, "days": days, "window": {"start": _iso(start), "end": _iso(end)},
            "currency": CURRENCY, "items": rows}


# ------------------------------------------------------------------------------------------- operator: fleet

def _inventory(db: Session) -> dict[tuple, int]:
    """GPUs in the fleet per (region, gpu_type, pool): catalogue pools plus bare-metal hosts in inventory."""
    from sqlalchemy import select
    from ..baremetal.models import Host
    from ..platform.catalogue import get_catalogue
    inv: dict[tuple, int] = defaultdict(int)
    for r in get_catalogue().regions:
        for gpu, n in r.pools.items():
            inv[(r.id, gpu, "platform")] += n
    for h in db.scalars(select(Host).where(Host.in_inventory.is_(True), Host.managed.is_(True))):
        inv[(res.region_of_site(h.site), h.gpu_type, "bare_metal")] += h.gpu_count
    return inv


def fleet_resources(db: Session, start: float, end: float) -> list[Resource]:
    out = []
    for org in res.all_orgs(db):
        out += [r for r in res.org_resources(db, org.id, start, end) if r.in_totals]
    return out + res.serverless_pools(start, end)


PRODUCTS = ["bare_metal", "kubernetes", "instances", "dedicated", "shared", "serverless", "slurm", "jobs", "workspaces"]


def fleet_utilisation(db: Session, days: int, region: str | None, gpu_type: str | None) -> dict:
    from sqlalchemy import select
    from ..workloads.tables import SlurmCluster
    start, end = res.window(days)
    span_h = (end - start) / 3600
    inv = {k: v for k, v in _inventory(db).items() if (region is None or k[0] == region) and (gpu_type is None or k[1] == gpu_type)}
    total_gpus = sum(inv.values())
    orgs = {o.id: o.name for o in res.all_orgs(db)}
    product: dict[str, list] = {p: [0.0, 0.0] for p in PRODUCTS}
    pools: dict[tuple, list] = defaultdict(lambda: [0.0, 0.0])
    tenants: dict[str | None, list] = defaultdict(lambda: [0.0, 0.0])
    days_acc: dict[str, list] = defaultdict(lambda: [0.0, 0.0])
    all_alloc = all_busy = 0.0
    for r in fleet_resources(db, start, end):
        if (region and r.region != region) or (gpu_type and r.gpu_type != gpu_type):
            continue
        m = measure(r, start, end)
        split = [(r.product, 1.0)]
        if r.kind == "cluster" and r.gpus_now:
            slurm_gpus = sum(sum(p.get("nodes", 0) * p.get("gpus_per_node", 0) for p in (sc.partitions or []))
                             for sc in db.scalars(select(SlurmCluster).where(SlurmCluster.host_cluster_id == r.id,
                                                                             SlurmCluster.organisation_id == r.organisation_id,
                                                                             SlurmCluster.status != "deleted")))
            share = min(1.0, slurm_gpus / r.gpus_now) if slurm_gpus else 0.0
            if share:
                split = [("kubernetes", 1 - share), ("slurm", share)]
        for prod, f in split:
            product.setdefault(prod, [0.0, 0.0])
            product[prod][0] += m.gpu_hours * f
            product[prod][1] += m.busy * f
        key = (r.region, r.gpu_type, "bare_metal" if r.kind == "bare_metal" else "platform")
        pools[key][0] += m.gpu_hours
        pools[key][1] += m.busy
        tenants[r.organisation_id][0] += m.gpu_hours
        tenants[r.organisation_id][1] += m.busy
        for d, (a, b) in m.by_day.items():
            days_acc[d][0] += a
            days_acc[d][1] += b
        all_alloc += m.gpu_hours
        all_busy += m.busy
    pct = lambda a, b: round(100 * a / b, 1) if b else 0.0
    alloc_gpus, busy_gpus = all_alloc / span_h, all_busy / span_h
    by_product = [{"product": p, "gpus": _f(a / span_h, 2), "gpu_hours_allocated": _f(a, 1), "gpu_hours_busy": _f(b, 1),
                   "utilisation_pct": pct(b, a), "share_of_fleet_pct": pct(a / span_h, total_gpus)}
                  for p, (a, b) in product.items()]
    by_product.append({"product": "unallocated", "gpus": _f(max(0.0, total_gpus - alloc_gpus), 2),
                       "gpu_hours_allocated": _f(max(0.0, total_gpus * span_h - all_alloc), 1), "gpu_hours_busy": 0.0,
                       "utilisation_pct": 0.0, "share_of_fleet_pct": pct(max(0.0, total_gpus - alloc_gpus), total_gpus)})
    by_pool = []
    for key in sorted(set(inv) | set(pools)):
        a, b = pools.get(key, (0.0, 0.0))
        n = inv.get(key, 0)
        by_pool.append({"region": key[0], "gpu_type": key[1], "pool": key[2], "gpus_total": n,
                        "gpus_allocated": _f(a / span_h, 2), "gpus_busy_equiv": _f(b / span_h, 2),
                        "allocation_pct": pct(a / span_h, n), "utilisation_pct": pct(b, a), "effective_pct": pct(b / span_h, n)})
    by_tenant = [{"organisation_id": oid, "organisation": orgs.get(oid, "Platform: shared serverless pools") if oid else
                  "Platform: shared serverless pools", "gpus": _f(a / span_h, 2), "gpu_hours_allocated": _f(a, 2),
                  "gpu_hours_busy": _f(b, 2), "utilisation_pct": pct(b, a)}
                 for oid, (a, b) in sorted(tenants.items(), key=lambda kv: -kv[1][0])]
    by_day = []
    for d, (a, b) in sorted(days_acc.items()):
        day_start = datetime.fromisoformat(d).replace(tzinfo=timezone.utc).timestamp()
        h = (min(end, day_start + 86400) - max(start, day_start)) / 3600
        by_day.append({"date": d, "gpus_allocated": _f(a / h, 2) if h else 0.0, "gpu_hours_allocated": _f(a, 1),
                       "gpu_hours_busy": _f(b, 1), "allocation_pct": pct(a / h, total_gpus) if h else 0.0,
                       "utilisation_pct": pct(b, a)})
    return {"days": days, "window": {"start": _iso(start), "end": _iso(end)}, "filters": {"region": region, "gpu_type": gpu_type},
            "gpus_total": total_gpus, "gpus_allocated": _f(alloc_gpus, 2), "gpus_busy_equiv": _f(busy_gpus, 2),
            "allocation_pct": pct(alloc_gpus, total_gpus), "utilisation_pct": pct(all_busy, all_alloc),
            "effective_pct": pct(busy_gpus, total_gpus), "gpu_hours_allocated": _f(all_alloc, 2), "gpu_hours_busy": _f(all_busy, 2),
            "by_pool": by_pool, "by_product": by_product, "by_tenant": by_tenant, "by_day": by_day,
            "targets": {"allocation_pct": config.FLEET_TARGET_ALLOCATION_PCT,
                        "utilisation_pct": config.FLEET_TARGET_UTILISATION_PCT}}


# ------------------------------------------------------------------------------------------- operator: A1.23

# Below this many output tokens in the window the measured rate is noise (a few requests against hours of idle
# GPU), so P2 uses the planning figure from deploy.planner instead and says so in `throughput_basis`.
MIN_MEASURED_OUTPUT_TOKENS = 100_000


def rental_price(gpu_type: str) -> tuple[float, str]:
    sku = f"gpu.{gpu_type}.instance"
    return float(billing_mod.get_billing().price_for("", sku).unit_price), sku


def _economics_row(gpu_type: str, gh: float, busy: float, recs: list[dict], revenue: Decimal, basis: str) -> dict:
    i, c, o = token_totals(recs)
    price, sku = rental_price(gpu_type)
    rev_per = float(revenue) / gh if gh else None
    tps = o / (busy * 3600) if busy else 0.0
    measured = tps > 0 and o >= MIN_MEASURED_OUTPUT_TOKENS
    if not measured:
        from ..deploy.planner import GPU_SPEED, replica_tokens_per_second
        tps_basis = replica_tokens_per_second(8.0, gpu_type if gpu_type in GPU_SPEED else "H100", 1)
    else:
        tps_basis = tps
    cost = eco.gpu_costs().get(gpu_type)
    return {"gpu_hours_available": _f(gh, 2), "gpu_hours_serving": _f(busy, 2),
            "utilisation_pct": round(100 * busy / gh, 1) if gh else 0.0,
            "input_tokens": i, "cached_tokens": c, "output_tokens": o, "tokens": i + c + o,
            "tokens_per_gpu_hour": round(o / gh) if gh else None,
            "tokens_per_sec_per_gpu": _f(tps, 3) if measured else None,
            "token_revenue": _money_fine(revenue), "revenue_basis": basis,
            "revenue_per_gpu_hour": round(rev_per, 4) if rev_per is not None else None,
            "rental_price_per_gpu_hour": price, "rental_price_sku": sku,
            "decision": eco.better_use(rev_per, price) if rev_per is not None else None,
            "gpu_cost_per_hour": cost,
            "cost_per_million_tokens": eco.p2_costs(cost, tps_basis) if cost is not None else None,
            "throughput_basis": "measured" if measured else "planning_estimate"}


def token_economics(db: Session, days: int, tps: float, price: float) -> dict:
    """A1.23 weekly report: per pool (region x GPU type x product) and per model, tokens and revenue per GPU-hour
    against the GPU's rental price, and P2 cost per million tokens at 35, 50 and 70% utilisation."""
    start, end = res.window(days)
    serving = [r for r in fleet_resources(db, start, end) if r.kind in ("deployment", "serverless")]
    pools: dict[tuple, dict] = {}
    models: dict[str, dict] = {}
    for r in serving:
        m = measure(r, start, end)
        recs = r.extra.get("tokens", [])
        if r.kind == "serverless":
            revenue = sum((_rate(x["organisation_id"], x["sku_prefix"], x) for x in recs), Decimal(0))
        else:
            revenue = r.cost                       # dedicated and shared endpoints earn GPU time
        model = r.extra.get("base_model") or r.extra.get("model") or r.name
        for key, acc in (((r.region, r.gpu_type, r.product), pools), ((model, r.gpu_type, r.product), models)):
            a = acc.setdefault(key, {"gh": 0.0, "busy": 0.0, "recs": [], "rev": Decimal(0), "n": 0})
            a["gh"] += m.gpu_hours
            a["busy"] += m.busy
            a["recs"] += recs
            a["rev"] += revenue
            a["n"] += 1
    basis = lambda product: "per_token" if product == "serverless" else "per_gpu_hour"
    pool_rows = [{"region": k[0], "gpu_type": k[1], "product": k[2], "resources": a["n"],
                  **_economics_row(k[1], a["gh"], a["busy"], a["recs"], a["rev"], basis(k[2]))}
                 for k, a in sorted(pools.items())]
    model_rows = [{"model": k[0], "gpu_type": k[1], "product": k[2], "resources": a["n"],
                   **_economics_row(k[1], a["gh"], a["busy"], a["recs"], a["rev"], basis(k[2]))}
                  for k, a in sorted(models.items())]
    week = datetime.fromtimestamp(start, timezone.utc).isocalendar()
    return {"days": days, "week": f"{week[0]}-W{week[1]:02d}", "window": {"start": _iso(start), "end": _iso(end)},
            "currency": CURRENCY, "pools": pool_rows, "models": model_rows,
            "scenarios": {"tokens_per_second": tps, "price_per_million_tokens": price, "cases": eco.scenarios(tps, price)},
            "assumptions": {"p2_utilisation": list(eco.P2_UTILISATION), "gpu_cost_per_hour": eco.gpu_costs(),
                            "target_utilisation_pct": config.FLEET_TARGET_UTILISATION_PCT}}
