"""The capacity forecast (docs/FORECAST.md): GPU demand per month and GPU type against supply.

Demand = baseline + pipeline.
- Baseline: each project's run rate today, from the MeteringAdapter's GPU-hours (compute usage) over the last 30 days,
  divided by the hours it covers (up to 720). With 60 or more days of history a trend is added (the change between
  30-day buckets, per month); with less, the baseline is held flat and the response says so. Capacity that is ordered
  but not metered yet (a managed cluster still provisioning, bare-metal servers awaiting acceptance) is committed spend:
  it counts at its full GPU count, so the forecast does not change when it finishes provisioning.
- Pipeline: the projects' demand items active in the month, each weighted by its likelihood (P50), or by the rule of
  the P90 below. The scenario says which stages count: `committed`, `likely` (committed, approved, proposed) or `all`.
- P50 = baseline + sum(likelihood x GPUs). P90 = baseline + every approved and committed item in full + the expected
  GPUs of proposed and idea items + 1.2816 x their standard deviation (each item lands or not: variance
  p(1-p)GPUs^2), capped at everything landing. Committed = baseline + committed items only.

Supply = reservations held in the month (by term) + on-demand headroom within the organisation's GPU quota, never
more than the region pools of the catalogue. Prices come only from the BillingAdapter's rate card, through the
reservation rule shared with the assistant (rule.py). Nothing is written.
"""
import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import models as core
from ...adapters.metering import get_metering
from ..platform import models as pm, placement
from ..platform.adapters import get_platform_billing
from ..platform.catalogue import get_catalogue
from . import rule
from .models import DemandItem

DAY = 86400
Z90 = 1.2816                    # one-sided 90th percentile of the normal distribution
GPUS_PER_NODE = 8               # bare-metal usage is metered in node-seconds of 8-GPU servers
MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
STAGES = ("idea", "proposed", "approved", "committed")
DEFAULT_LIKELIHOOD = {"idea": 0.2, "proposed": 0.5, "approved": 0.8, "committed": 1.0}
SCENARIO_STAGES = {"committed": ("committed",), "likely": ("proposed", "approved", "committed"), "all": STAGES}
FIRM = ("approved", "committed")
CITATIONS = {
    "metering": ("Compute usage over the last 90 days (metering)", "/v1/usage", "/usage"),
    "pipeline": ("Pipeline demand items", "/v1/capacity/demand", "/capacity?tab=pipeline"),
    "capacity": ("Quotas and holdings", "/v1/platform/capacity", "/capacity?tab=quotas"),
    "reservations": ("Reservations", "/v1/platform/reservations", "/capacity?tab=quotas"),
    "regions": ("Regions and GPU pools", "/v1/platform/regions", "/capacity?tab=regions"),
    "catalogue": ("Catalogue shapes and SKUs", "/v1/platform/catalogue", "/usage?tab=skus"),
    "prices": ("Rate card (billing platform)", "/v1/prices", "/usage?tab=skus"),
    "utilisation": ("GPU utilisation over the last 7 days", "/v1/utilisation", "/utilisation"),
}
METHOD = {
    "summary": "Demand per month and GPU type is today's run rate per project plus the pipeline, weighted by likelihood; "
               "supply is reservations held plus on-demand headroom within the GPU quota, capped by the region pools.",
    "baseline": "Each project's GPU-hours in the last 30 days (MeteringAdapter compute usage; node-hours of bare-metal "
                "servers count 8 GPUs) divided by the hours they cover, up to 720. With 60 or more days of history a "
                "trend is added: the change per month between 30-day buckets. With less the baseline is held flat. "
                "Capacity that is ordered or still provisioning (not metered yet) counts at its full GPU count: it is "
                "committed spend.",
    "pipeline": "An item counts in a month when the month is between its start and its end (ongoing items never end; "
                "repeating items count for their duration every N months). The scenario sets which stages count.",
    "p50": "Baseline + sum over the items of likelihood x GPUs.",
    "p90": "Baseline + approved and committed items in full + the expected GPUs of proposed and idea items + 1.2816 x "
           "the square root of the sum of likelihood x (1 - likelihood) x GPUs squared over those items; never above "
           "everything landing.",
    "committed": "Baseline + committed items only, whatever the scenario.",
    "supply": "Reserved GPUs active in the month (on the 15th, or now for this month) + on-demand headroom: the GPU "
              "quota less every reservation of that GPU type, never more than the region pools less the reservations "
              "in them. Other tenants' holdings are not shown.",
    "gap": "Supply less P50 demand: positive is headroom, negative is a shortfall. At risk when P90 is above supply.",
    "reservation_rule": rule.RULE,
    "hours_per_month": rule.HOURS_PER_MONTH,
    "z90": Z90,
}
ASSUMPTIONS = [
    "A month has 730 hours; months start on the 1st, UTC.",
    "Each pipeline item lands in full or not at all, independently of the others (the P90 uses a normal approximation).",
    "Usage without a known region counts in the default region.",
    "Other tenants' holdings in a region pool are not visible: on-demand headroom can still be refused when the pool is full.",
]


# ------------------------------------------------------------------ numbers and months

def r1(x: float) -> float:
    """Half up to one decimal, the same in the API and the in-browser mirror."""
    return math.floor(x * 10 + 0.5 + 1e-9) / 10


def r2(x: float) -> float:
    return math.floor(x * 100 + 0.5 + 1e-9) / 100


def money(x) -> str:
    return str(Decimal(str(x)).quantize(Decimal("0.01"), ROUND_HALF_UP))


def amount_text(x) -> str:
    return f"{Decimal(str(x)).quantize(Decimal('0.01'), ROUND_HALF_UP):,.2f}"


def num(x) -> str:
    t = f"{float(x):,.1f}"
    return t[:-2] if t.endswith(".0") else t


def plural(n, word: str) -> str:
    return f"{n:g} {word}{'' if n == 1 else 's'}" if isinstance(n, float) else f"{n} {word}{'' if n == 1 else 's'}"


def month_index(t: datetime) -> int:
    return t.year * 12 + t.month - 1


def month_key(i: int) -> str:
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def month_label(i: int) -> str:
    return f"{MONTH_NAMES[i % 12]} {i // 12}"


def parse_month(s: str) -> int:
    y, m = s.split("-")
    return int(y) * 12 + int(m) - 1


def month_start(i: int) -> datetime:
    return datetime(i // 12, i % 12 + 1, 1, tzinfo=timezone.utc)


def active(item, k: int) -> bool:
    """Whether a demand item needs its GPUs in month index k."""
    s = parse_month(item.start_month)
    if k < s:
        return False
    d = item.duration_months
    if item.every_months:
        return (k - s) % item.every_months < (d or 1)
    return d is None or k < s + d


def _utc(t: datetime) -> datetime:
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _cost(amount, currency, unit, basis, sku=None, missing=None) -> dict:
    return {"amount": None if amount is None else money(amount), "currency": currency, "unit": unit, "basis": basis,
            "sku": sku, "missing": missing}


def _no_cost(basis: str, missing: str | None = None) -> dict:
    return {"amount": None, "currency": None, "unit": None, "basis": basis, "sku": None, "missing": missing}


# ------------------------------------------------------------------ inputs

def committed_unmetered(db: Session, org_id: str, regions: dict, default_region: str) -> list[dict]:
    """Capacity the organisation has ordered that the metering system does not report yet: managed clusters still
    provisioning (their state read from the ClusterAdapter, nothing written) and bare-metal allocations awaiting their
    signed acceptance (billing starts there, B.5). Sorted by project, kind and name."""
    from ..platform.adapters import get_clusters
    out = []
    adapter = get_clusters()
    for d in db.scalars(select(pm.PlatformCluster).where(pm.PlatformCluster.organisation_id == org_id, pm.PlatformCluster.deleted_at.is_(None))):
        c = db.get(core.Cluster, d.cluster_id)
        if c is None or c.organisation_id != org_id or c.status == "deleted":
            continue
        try:
            status = adapter.status(d.external_id)["status"] if d.external_id else c.status
        except Exception:                         # the orchestration system is unreachable: the stored state
            status = c.status
        if status == "provisioning":
            out.append({"project_id": d.project_id, "resource_id": c.id, "name": c.name, "kind": "cluster", "gpu_type": c.gpu_type,
                        "gpus": float(d.node_count * d.gpus_per_node), "region": d.region, "status": "provisioning"})
    for a in db.scalars(select(core.BareMetalAllocation).where(core.BareMetalAllocation.organisation_id == org_id,
                                                               core.BareMetalAllocation.status == "allocated",
                                                               core.BareMetalAllocation.accepted_at.is_(None))):
        out.append({"project_id": a.project_id, "resource_id": a.id, "name": a.name, "kind": "bare_metal", "gpu_type": a.gpu_type,
                    "gpus": float(a.nodes * a.gpus_per_node), "region": regions.get(a.id, default_region), "status": "awaiting_acceptance"})
    out.sort(key=lambda x: (x["project_id"], x["kind"], x["name"]))
    return out


def baselines(db: Session, org_id: str, now: datetime, default_region: str) -> tuple[dict, list, str | None]:
    """Run rate per (project, GPU type, region) from the MeteringAdapter, with the history behind it, plus capacity
    that is ordered but not metered yet at its full GPU count.
    Returns ({key: {"rate", "slope", "history_days"}}, [ordered capacity not metered yet], data as of)."""
    rep = get_metering().compute_usage(org_id, now - timedelta(days=90), now)
    regions = {a.resource_id: a.region for a in db.scalars(select(pm.Allocation).where(pm.Allocation.organisation_id == org_id)
                                                           .order_by(pm.Allocation.started_at))}
    pending = committed_unmetered(db, org_id, regions, default_region)
    pending_ids = {p["resource_id"] for p in pending}
    now_ts = now.timestamp()
    # Per resource first: its GPU-hours in three 30-day buckets and its first metered second in the window.
    acc: dict[tuple, dict] = {}
    for line in rep.lines:
        if line.meter == "gpu_seconds":
            gpu_s = line.quantity
        elif line.meter == "node_seconds":
            gpu_s = line.quantity * GPUS_PER_NODE
        else:
            continue
        parts = line.sku.split(".")
        if len(parts) < 2 or parts[0] not in ("gpu", "node"):
            continue
        if line.resource_id in pending_ids:     # counted below at its full size, whatever it has metered so far
            continue
        key = (line.project_id, parts[1], regions.get(line.resource_id, default_region), line.resource_id)
        a = acc.setdefault(key, {"b": [0.0, 0.0, 0.0], "first": now_ts})
        start = _utc(line.ts_start).timestamp()
        a["b"][min(2, max(0, int((now_ts - start) // (30 * DAY))))] += gpu_s / 3600
        a["first"] = min(a["first"], start)
    # A resource's run rate is its GPU-hours in the last 30 days over the hours since it was first metered (up to 720):
    # a server that ran all week counts in full, a job that ran once three weeks ago counts for little.
    out: dict[tuple, dict] = {}
    for key in sorted(acc):
        a = acc[key]
        history = now_ts - a["first"]
        o = out.setdefault(key[:3], {"rate": 0.0, "prev": 0.0, "old": 0.0, "history": 0.0})
        covered_h = max(min(history, 30 * DAY) / 3600, 1 / 3600)
        o["rate"] += a["b"][0] / covered_h
        o["prev"] += a["b"][1] / 720
        o["old"] += a["b"][2] / 720
        o["history"] = max(o["history"], history)
    for p in pending:
        o = out.setdefault((p["project_id"], p["gpu_type"], p["region"]), {"rate": 0.0, "prev": 0.0, "old": 0.0, "history": 0.0})
        o["rate"] += p["gpus"]
    for key, o in list(out.items()):
        slope = None
        if o["history"] >= 89 * DAY:
            slope = (o["rate"] - o["old"]) / 2
        elif o["history"] >= 60 * DAY:
            slope = o["rate"] - o["prev"]
        if o["rate"] <= 0 and not slope:
            del out[key]
            continue
        out[key] = {"rate": r2(o["rate"]), "slope": None if slope is None else r2(slope), "history_days": int(o["history"] // DAY)}
    return out, pending, rep.as_of.isoformat() if rep.as_of else None


def utilisation_flags(db: Session, user, project_ids: list[str]) -> list[dict]:
    """Idle resources the utilisation view recommends releasing or rightsizing, per project the caller can read."""
    from ..fleet.routes import utilisation
    out = []
    for pid in project_ids:
        try:
            u = utilisation(project_id=pid, days=7, user=user, db=db)
        except HTTPException:
            continue
        for r in u["resources"]:
            rec = r.get("recommendation")
            if rec and rec["code"] in ("release", "rightsize") and r.get("live"):
                out.append({"project_id": pid, "id": r["id"], "name": r["name"], "kind": r["kind"], "gpu_type": r["gpu_type"],
                            "region": r["region"], "gpus": float(r["gpus"]), "utilisation_pct": float(r["utilisation_pct"]),
                            "idle_cost": r["idle_cost"], "code": rec["code"]})
    return out


# ------------------------------------------------------------------ the forecast

def build(db: Session, user, *, horizon: int = 6, scenario: str = "likely", region: str | None = None,
          gpu_type: str | None = None, project_id: str | None = None, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    cat = get_catalogue()
    org = db.get(core.Organisation, user.organisation_id)
    admin = bool(user.is_org_admin)
    scope = "organisation" if admin else "project"
    contract = org.billing_mode == "contract"
    used: list[str] = []
    gaps: dict[str, str] = {}

    def cite(*keys):
        for k in keys:
            if k not in used:
                used.append(k)
        return list(keys)

    k0 = month_index(now)
    months = [k0 + j for j in range(horizon)]
    regions_all = [r for r in cat.regions if r.status != "retired"]
    region_ids = [r.id for r in regions_all if region is None or r.id == region]
    projects = {p.id: p for p in db.scalars(select(core.Project).where(core.Project.organisation_id == org.id))}
    visible = set(projects) if admin else {project_id}

    # Demand inputs
    base, pending, as_of = baselines(db, org.id, now, cat.default_region)
    cite("metering")
    base = {k: v for k, v in base.items() if k[0] in visible}
    pending = [p for p in pending if p["project_id"] in visible and (gpu_type is None or p["gpu_type"] == gpu_type)]
    rows = list(db.scalars(select(DemandItem).where(DemandItem.organisation_id == org.id)))
    rows = [i for i in rows if i.project_id in visible]
    rows.sort(key=lambda i: (i.start_month, i.name, _utc(i.created_at).timestamp()))
    cite("pipeline")
    stages = SCENARIO_STAGES[scenario]
    gpu_types = sorted({g for r in regions_all for g in r.pools} | {k[1] for k in base} | {i.gpu_type for i in rows})
    if gpu_type:
        gpu_types = [g for g in gpu_types if g == gpu_type]

    def in_filter(g: str, reg: str) -> bool:
        return reg in region_ids

    # Supply inputs (organisation admins only)
    reservations = []
    if admin:
        reservations = [r for r in db.scalars(select(pm.Reservation).where(pm.Reservation.organisation_id == org.id))
                        if r.status == "active" and _utc(r.ends_at) > now]
        cite("capacity", "reservations", "regions")

    def reserved_at(g: str, k: int, regs: list[str] | None) -> float:
        t = max(now, month_start(k) + timedelta(days=14))
        return float(sum(r.gpus for r in reservations if r.gpu_type == g and (regs is None or r.region in regs)
                         and _utc(r.starts_at) <= t < _utc(r.ends_at)))

    def demand(g: str, k: int, *, regs: list[str] | None = None, project: str | None = None) -> dict:
        b = sum(v["rate"] + (v["slope"] or 0) * (k - k0) for (pid, gg, reg), v in base.items()
                if gg == g and (in_filter(g, reg) if regs is None else reg in regs) and (project is None or pid == project))
        b = max(0.0, b)
        p50 = firm = mean_soft = var = everything = committed = 0.0
        for i in rows:
            if i.gpu_type != g or not active(i, k) or (project is not None and i.project_id != project):
                continue
            if not (in_filter(g, i.region) if regs is None else i.region in regs):
                continue
            if i.stage == "committed":
                committed += i.gpu_count
            if i.stage not in stages:
                continue
            p50 += i.likelihood * i.gpu_count
            everything += i.gpu_count
            if i.stage in FIRM:
                firm += i.gpu_count
            else:
                mean_soft += i.likelihood * i.gpu_count
                var += i.likelihood * (1 - i.likelihood) * i.gpu_count ** 2
        p90 = min(b + everything, b + firm + mean_soft + Z90 * math.sqrt(var))
        return {"baseline": r1(b), "pipeline": r1(p50), "p50": r1(b + p50), "p90": r1(max(p90, b + p50)),
                "committed": r1(b + committed), "_firm": firm}

    series = []
    for g in gpu_types:
        regs = [r for r in regions_all if r.id in region_ids and g in r.pools]
        pool = sum(r.pools[g] for r in regs)
        quota, quota_scope = placement.tenant_quota(db, org, g) if admin else (None, None)
        if admin and not regs:
            gaps[f"pool:{g}"] = f"No {g} pool in {region or 'any region'}: there is no supply to plan against"
        mrows = []
        for k in months:
            d = demand(g, k)
            firm = d.pop("_firm")
            row = {"month": month_key(k), "label": month_label(k), "demand": d, "supply": None, "gap": None, "gap_p90": None,
                   "status": None, "reserved_utilisation_pct": None, "_firm": firm}
            if admin:
                res = reserved_at(g, k, [r.id for r in regs])
                res_all = reserved_at(g, k, None)
                quota_room = quota - res_all
                pool_room = pool - res
                on_demand = max(0.0, min(quota_room, pool_room))
                total = res + on_demand
                row["supply"] = {"reserved": r1(res), "on_demand": r1(on_demand), "total": r1(total),
                                 "binding": "quota" if quota_room <= pool_room else "pool"}
                row["gap"] = r1(total - d["p50"])
                row["gap_p90"] = r1(total - d["p90"])
                row["status"] = "short" if d["p50"] > total + 1e-9 else "at_risk" if d["p90"] > total + 1e-9 else "ok"
                row["reserved_utilisation_pct"] = r1(min(d["p50"], res) / res * 100) if res else None
            mrows.append(row)
        series.append({"gpu_type": g, "quota": quota, "quota_scope": quota_scope, "pool": pool if admin else None,
                       "regions": [r.id for r in regs], "months": mrows})

    # Projects and items
    names = {pid: p.name for pid, p in projects.items()}
    proj_out = []
    for pid in sorted({k[0] for k in base} | {i.project_id for i in rows}, key=lambda x: names.get(x, x)):
        b = defaultdict(float)
        trend = {}
        hist = None
        for (p, g, reg), v in base.items():
            if p == pid:
                b[g] += v["rate"]
                if v["slope"] is not None:
                    trend[g] = r2(trend.get(g, 0) + v["slope"])
                hist = v["history_days"] if hist is None else max(hist, v["history_days"])
        proj_out.append({"project_id": pid, "project": names.get(pid), "baseline": {g: r1(x) for g, x in sorted(b.items())},
                         "trend": trend, "history_days": hist, "items": sum(1 for i in rows if i.project_id == pid)})
        if hist is None and any(i.project_id == pid for i in rows):
            gaps[f"usage:{names.get(pid)}"] = f"{names.get(pid)} has no metered GPU usage in the last 90 days: its baseline is 0"
    short_history = [p["project"] for p in proj_out if p["history_days"] is not None and not p["trend"]]
    if short_history:
        gaps["trend"] = (f"Less than 60 days of usage history for {', '.join(short_history)}: "
                         f"{'its baseline is' if len(short_history) == 1 else 'their baselines are'} held flat at today's run rate")
    items_out = []
    for i in rows:
        inc = i.stage in stages and (gpu_type is None or i.gpu_type == gpu_type) and in_filter(i.gpu_type, i.region)
        items_out.append(item_out(i, names) | {
            "included": inc, "by_month": [r1(i.likelihood * i.gpu_count) if inc and active(i, k) else 0.0 for k in months]})
        if admin and not any(r.id == i.region and i.gpu_type in r.pools for r in regions_all):
            gaps[f"pool:{i.region}/{i.gpu_type}"] = f"{i.name} asks for {i.gpu_type} in {i.region}, which has no {i.gpu_type} pool"

    # Shortfalls
    shortfalls = []
    for s in series:
        short = [(j, m) for j, m in enumerate(s["months"]) if m["status"] == "short"]
        if not short:
            continue
        g = s["gpu_type"]
        j0, first = short[0]
        k = months[j0]
        peak_j, peak = max(short, key=lambda x: (-x[1]["gap"], -x[0]))
        risk = next((m for m in s["months"] if m["status"] in ("short", "at_risk")), first)
        by_region = sorted(((demand(g, k, regs=[r])["p50"], r) for r in s["regions"]), key=lambda x: (-x[0], x[1]))
        contributors = []
        for pid in sorted({p for (p, gg, _), v in base.items() if gg == g}, key=lambda x: names.get(x, x)):
            v = demand(g, k, project=pid)["baseline"]
            if v > 0:
                contributors.append({"project_id": pid, "project": names.get(pid), "item_id": None, "name": "Run rate today",
                                     "kind": "baseline", "stage": None, "gpus": v})
        for i in rows:
            if i.gpu_type == g and i.stage in stages and active(i, k) and in_filter(g, i.region):
                contributors.append({"project_id": i.project_id, "project": names.get(i.project_id), "item_id": i.id,
                                     "name": i.name, "kind": i.kind, "stage": i.stage, "gpus": r1(i.likelihood * i.gpu_count)})
        contributors.sort(key=lambda c: (-c["gpus"], c["project"] or "", c["name"]))
        shortfalls.append({"gpu_type": g, "region": by_region[0][1] if by_region else None, "first_month": first["month"],
                           "first_label": first["label"], "last_month": short[-1][1]["month"], "months_short": len(short),
                           "first_risk_month": risk["month"], "peak_month": peak["month"], "peak_label": peak["label"],
                           "peak_gap": r1(-peak["gap"]), "gpus_needed": int(math.ceil(-peak["gap"] - 1e-9)),
                           "binding": first["supply"]["binding"], "demand_p50": first["demand"]["p50"],
                           "demand_p90": first["demand"]["p90"], "supply": first["supply"]["total"],
                           "contributors": contributors})

    recs = recommendations(db, user, org, cat, series, shortfalls, rows, months, names, demand, reserved_at, contract,
                           cite, gaps, scenario, region_ids) if admin else []
    if not admin:
        gaps["supply"] = "Supply, quotas, reservations and the organisation's totals are visible to organisation admins only"
    if contract:
        gaps["amounts"] = "Billed on contract: amounts come from the contract schedule, so none are shown"
    for s in series:
        for m in s["months"]:
            m.pop("_firm", None)
    assumptions = list(ASSUMPTIONS)
    if pending:
        assumptions.append(pending_text(pending, names))
    return {"organisation_id": org.id, "scope": scope, "project_id": project_id if not admin else None,
            "generated_at": now.isoformat(), "data_as_of": as_of, "horizon": horizon, "scenario": scenario,
            "filters": {"region": region, "gpu_type": gpu_type}, "billing_mode": org.billing_mode,
            "currency": None if contract else "USD",
            "months": [{"month": month_key(k), "label": month_label(k)} for k in months],
            "method": METHOD, "assumptions": assumptions + ([f"The quota of {org.gpu_quota_total} GPUs is shared by every GPU type without a quota of its own."]
                                                          if admin and any(s["quota_scope"] == "all" for s in series) else []),
            "series": series, "shortfalls": shortfalls, "projects": proj_out, "items": items_out,
            "provisioning": [{**p, "project": names.get(p["project_id"])} for p in pending],
            "recommendations": recs,
            "data_gaps": [{"source": k, "reason": v} for k, v in sorted(gaps.items())],
            "citations": [{"id": k, "label": CITATIONS[k][0], "resource": CITATIONS[k][1], "page": CITATIONS[k][2]} for k in used]}


def pending_text(pending: list[dict], names: dict) -> str:
    """'The run rate includes 8 GPUs still provisioning: lab-k8s (8 x H200, platform-lab, provisioning). ...'"""
    total = sum(p["gpus"] for p in pending)
    what = "; ".join(f"{p['name']} ({num(p['gpus'])} x {p['gpu_type']}, {names.get(p['project_id'])}, "
                     f"{p['status'].replace('_', ' ')})" for p in pending)
    return (f"The run rate includes {plural(int(total) if total == int(total) else total, 'GPU')} still provisioning or "
            f"awaiting acceptance: {what}. Ordered capacity counts in full from the day it is ordered, because it is "
            "committed spend; the forecast does not change when it starts to be metered.")


def item_out(i: DemandItem, names: dict | None = None) -> dict:
    return {"id": i.id, "project_id": i.project_id, "project": (names or {}).get(i.project_id), "name": i.name, "kind": i.kind,
            "gpu_type": i.gpu_type, "gpu_count": i.gpu_count, "start_month": i.start_month, "duration_months": i.duration_months,
            "every_months": i.every_months, "ongoing": i.duration_months is None and not i.every_months, "stage": i.stage,
            "likelihood": i.likelihood, "region": i.region, "note": i.note, "created_by": i.created_by,
            "created_at": _utc(i.created_at).isoformat(), "updated_at": _utc(i.updated_at).isoformat(),
            "decided_by": i.decided_by, "decided_at": _utc(i.decided_at).isoformat() if i.decided_at else None}


# ------------------------------------------------------------------ recommendations

def _rec(rid, kind, g, region, title, recommended, why, numbers, assumptions, cites, cost, draft=None, page=None) -> dict:
    return {"id": rid, "kind": kind, "gpu_type": g, "region": region, "title": title, "recommended": recommended, "why": why,
            "numbers": numbers, "assumptions": assumptions, "citations": cites, "cost": cost,
            "draft": {"form": draft[0], "fields": draft[1]} if draft else None, "page": page}


def recommendations(db, user, org, cat, series, shortfalls, rows, months, names, demand, reserved_at, contract, cite, gaps,
                    scenario, region_ids) -> list[dict]:
    billing = get_platform_billing()
    cat_dict = {"skus": [s.model_dump() for s in cat.skus]}
    short_by = {s["gpu_type"]: s for s in shortfalls}
    flags = None
    out = []
    order = sorted(series, key=lambda s: (s["gpu_type"] not in short_by, s["gpu_type"]))
    for s in order:
        g = s["gpu_type"]
        sf = short_by.get(g)
        mrows = s["months"]
        default_region = s["regions"][0] if s["regions"] else cat.default_region
        # 1. Raise the quota: the shortfall is set by the quota, not by the pool.
        if sf and sf["binding"] == "quota":
            peak50 = max(m["demand"]["p50"] for m in mrows)
            peak90 = max(m["demand"]["p90"] for m in mrows)
            new = int(math.ceil(peak50 - 1e-9))
            scope = "" if s["quota_scope"] == g else " (the organisation's quota for every GPU type)"
            out.append(_rec(
                f"raise-quota-{g.lower()}", "raise_quota", g, sf["region"], f"Raise the {g} quota from {s['quota']} to {new}", True,
                f"From {sf['first_label']} the P50 demand for {g} ({num(sf['demand_p50'])}) is above what the quota of "
                f"{s['quota']}{scope} lets you hold: {num(sf['peak_gap'])} GPUs short at the peak in {sf['peak_label']}. "
                f"A quota of {new} covers the P50 peak of {num(peak50)}; the P90 peak is {num(peak90)}. The pool in "
                f"{', '.join(s['regions'])} has {s['pool']} {g} GPUs.",
                {"quota": s["quota"], "proposed_quota": new, "peak_p50": peak50, "peak_p90": peak90, "first_month": sf["first_month"],
                 "peak_gap": sf["peak_gap"]},
                ["The platform operator sets quotas (at order time or on request)", "A quota is a limit, not a charge"],
                cite("capacity", "pipeline", "metering"),
                _no_cost("A quota is a limit, not a charge: GPUs are billed when they are used or reserved"), None, None))
        # 2. Reserve the approved and committed pipeline, on the shared rule.
        need = []
        for j, m in enumerate(mrows):
            # Reservations already held go to the approved and committed work first: running work holds its GPUs.
            res = m["supply"]["reserved"] if m["supply"] else 0
            need.append(max(0.0, m["_firm"] - res))
        x = next((j for j, v in enumerate(need) if v >= 1), None)
        if x is not None:
            n = int(math.floor(need[x] + 1e-9))
            term = 0
            for v in need[x:]:
                if v + 1e-9 < n or term == 12:
                    break
                term += 1
            k = months[x]
            firm_items = [i for i in rows if i.gpu_type == g and i.stage in FIRM and i.stage in SCENARIO_STAGES[scenario]
                          and active(i, k) and i.region in region_ids]
            reg = firm_items[0].region if firm_items else default_region
            expected = 0.0
            for m in mrows[x:x + term]:
                res = m["supply"]["reserved"] if m["supply"] else 0
                expected += min(n, max(0.0, m["demand"]["p50"] - res)) * rule.HOURS_PER_MONTH
            expected_h = int(Decimal(str(expected)).quantize(Decimal(1), ROUND_HALF_UP))
            rs, os_ = rule.reserved_sku(cat_dict, g), rule.on_demand_sku(cat_dict, g)
            p_res = billing.price_for(org.id, rs["billing_sku"]) if rs else None
            p_on = billing.price_for(org.id, os_["billing_sku"]) if os_ else None
            cite("prices", "catalogue")
            who = "; ".join(f"{i.name} in {names.get(i.project_id)}, {i.stage}" for i in firm_items)
            start = month_key(k)
            fields = {"region": reg, "gpu_type": g, "gpus": n, "months": term, "start_month": start}
            title = f"Reserve {n} x {g} from {month_label(k)} for {plural(term, 'month')}"
            lead = (f"{n} x {g} {'is' if n == 1 else 'are'} approved or committed from {month_label(k)}"
                    + (f" ({who})" if who else "") + ". ")
            if p_res is None or p_on is None:
                gaps[f"price:{g}"] = f"The rate card has no {'reserved' if p_res is None else 'on-demand'} price for {g}, so no reservation is recommended for it"
                out.append(_rec(f"reserve-{g.lower()}", "reserve", g, reg, title, False,
                                lead + f"The rate card has no {'reserved' if p_res is None else 'on-demand'} {g} price, so the "
                                "rule cannot be applied: stay on demand.",
                                {"gpus": n, "months": term, "start_month": start, "expected_gpu_hours": expected_h},
                                ["Reservations start on the first day of the month"], cite("pipeline", "prices", "catalogue"),
                                _no_cost(f"No {'reserved' if p_res is None else 'on-demand'} {g} price in the rate card", "price"),
                                ("reservation", fields), "/capacity?tab=quotas"))
            else:
                d = rule.decide(n, term, expected_h, p_res.unit_price, p_on.unit_price)
                quota_ok = s["quota"] is None or reserved_at(g, k, None) + n <= s["quota"]
                share = f"{float(d['rate_share']) * 100:.0f}%"
                numbers = (f"Over {plural(term, 'month')} the P50 forecast puts {num(expected_h)} GPU-hours on them"
                           + (f": {amount_text(d['on_demand'])} {p_on.currency} on demand against {amount_text(d['committed'])} "
                              f"{p_res.currency} committed for the reservation." if not contract else ".")
                           + f" A reservation of {n} x {g} holds {num(d['held_hours'])} GPU-hours and pays off from "
                             f"{num(d['breakeven_hours'])} of them ({share} of the term, its rate against the on-demand rate).")
                verdict = ("So reserving costs less." if d["reserve_cheaper"] else "So staying on demand costs less.")
                if d["reserve_cheaper"] and not quota_ok:
                    verdict += f" It needs the {g} quota raised first: {s['quota']} would be exceeded."
                cost = (_no_cost("Billed on contract: amounts come from the contract schedule, not the rate card") if contract else
                        _cost(d["committed"], p_res.currency, f"for {plural(term, 'month')}",
                              f"{p_res.unit_price} {p_res.currency} per GPU-hour ({p_res.sku}) x {plural(n, 'GPU')} x "
                              f"{rule.HOURS_PER_MONTH} h x {term}", p_res.sku))
                out.append(_rec(f"reserve-{g.lower()}", "reserve", g, reg, title, d["reserve_cheaper"],
                                " ".join([lead.strip(), rule.RULE, numbers, verdict]),
                                {"gpus": n, "months": term, "start_month": start, "expected_gpu_hours": expected_h,
                                 "held_gpu_hours": d["held_hours"], "breakeven_gpu_hours": d["breakeven_hours"],
                                 "reserved_rate": str(p_res.unit_price), "on_demand_rate": str(p_on.unit_price),
                                 "committed": None if contract else money(d["committed"]),
                                 "on_demand": None if contract else money(d["on_demand"]), "fits_quota": quota_ok},
                                ["Reservations start on the first day of the month and hold capacity for the whole term",
                                 "Expected use is the P50 demand above what existing reservations cover, up to the GPUs reserved",
                                 f"{rule.HOURS_PER_MONTH} hours a month"],
                                cite("pipeline", "metering", "reservations", "prices", "catalogue"), cost,
                                ("reservation", fields), "/capacity?tab=quotas"))
        # 3. Move an item to another GPU type or region where there is headroom in every month it runs.
        if sf:
            movable = sorted((i for i in rows if i.gpu_type == g and i.stage in SCENARIO_STAGES[scenario] and i.stage != "committed"
                              and active(i, parse_month(sf["first_month"])) and i.region in region_ids),
                             key=lambda i: (-i.likelihood * i.gpu_count, i.name))
            for i in movable[:1]:
                run = [j for j, k in enumerate(months) if active(i, k)]
                choice = None
                for other in sorted((x for x in series if x["gpu_type"] != g), key=lambda x: x["gpu_type"]):
                    if all(other["months"][j]["supply"] and other["months"][j]["gap"] >= i.gpu_count for j in run):
                        choice = ("gpu_type", other["gpu_type"], min(other["months"][j]["gap"] for j in run))
                        break
                if choice is None and sf["binding"] == "pool":
                    for r in [r for r in cat.regions if r.status == "active" and g in r.pools and r.id != i.region]:
                        room = min(r.pools[g] - reserved_at(g, months[j], [r.id]) - demand(g, months[j], regs=[r.id])["p50"] for j in run)
                        if room >= i.gpu_count:
                            choice = ("region", r.id, r1(room))
                            break
                if choice:
                    what, to, room = choice
                    frm = i.gpu_type if what == "gpu_type" else i.region
                    out.append(_rec(
                        f"move-{g.lower()}-{what.replace('_', '-')}", "move", g, i.region if what == "gpu_type" else to,
                        f"Move {i.name} from {frm} to {to}", False,
                        f"{i.name} ({names.get(i.project_id)}, {i.stage}, {i.gpu_count} x {g}) runs in {month_label(months[run[0]])}"
                        f"{'' if len(run) == 1 else f' and {len(run) - 1} more month' + ('' if len(run) == 2 else 's')}, when {g} is short. "
                        f"{to} has at least {num(room)} GPUs of headroom in each of those months, enough for all {i.gpu_count}.",
                        {"item_id": i.id, "item": i.name, "gpus": i.gpu_count, "from": frm, "to": to, "headroom": room},
                        ["The workload runs on the other GPU type or region without changes" if what == "gpu_type"
                         else "The data and the workload may move to that region (check sovereignty)"],
                        cite("pipeline", "capacity", "regions"),
                        _no_cost("The rate card prices GPU-hours by SKU: see the other GPU type's rate" if what == "gpu_type"
                                 else "Same GPU-hour price in every region"),
                        ("demand", {"id": i.id, what: to}), "/capacity?tab=pipeline"))
        # 4. Release: idle reservations, and idle resources when the type is short.
        idle_res = [m["supply"]["reserved"] - m["demand"]["p50"] for m in mrows if m["supply"] and m["supply"]["reserved"] > 0]
        if idle_res and min(idle_res) >= 1:
            n = int(math.floor(min(idle_res) + 1e-9))
            out.append(_rec(
                f"release-reserved-{g.lower()}", "release", g, default_region,
                f"Release {n} idle reserved {g} {'GPU' if n == 1 else 'GPUs'} at the end of the term", False,
                f"P50 demand stays at least {n} {g} GPUs below what is reserved in every month of the forecast: those "
                "GPUs are paid for and idle. Do not renew them, or move pipeline items onto them.",
                {"gpus": n, "reserved_peak": max(m["supply"]["reserved"] for m in mrows if m["supply"])},
                ["A reservation cannot be ended early in the console"], cite("reservations", "pipeline", "metering"),
                _no_cost("Saves the reserved rate for the GPUs not renewed"), None, "/capacity?tab=quotas"))
        if sf:
            if flags is None:
                flags = utilisation_flags(db, user, sorted(names, key=lambda p: names[p]))
            mine = [f for f in flags if f["gpu_type"] == g and f["region"] in region_ids]
            freed = []
            for f in mine:
                keep = math.ceil(f["gpus"] * f["utilisation_pct"] / 100 - 1e-9) if f["code"] == "rightsize" else 0
                if f["gpus"] - keep > 0:
                    freed.append((f, f["gpus"] - keep))
            total = sum(x for _, x in freed)
            if freed:
                cite("utilisation")
                idle = sum(Decimal(f["idle_cost"]) for f, _ in freed)
                what = "; ".join(f"{f['name']} ({names.get(f['project_id'])}) was {f['utilisation_pct']:.0f}% busy over 7 days: "
                                 f"{f['code']} frees {num(x)}" for f, x in freed)
                out.append(_rec(
                    f"release-idle-{g.lower()}", "release", g, sf["region"], f"Release or rightsize idle {g}: frees {num(total)} GPUs",
                    False,
                    f"{what}. That covers {num(min(total, sf['peak_gap']))} of the {num(sf['peak_gap'])} GPUs short in {sf['peak_label']}.",
                    {"gpus_freed": total, "peak_gap": sf["peak_gap"], "resources": [f["name"] for f, _ in freed]},
                    ["Rightsizing keeps the GPUs the resource was busy on, rounded up", "Nobody still needs the idle capacity"],
                    cite("utilisation"),
                    _no_cost("Billed on contract") if contract else
                    _cost(idle, "USD", "idle cost in 7 days", "Sum of the idle cost of these resources (GPU utilisation)"),
                    None, "/utilisation"))
    return out
