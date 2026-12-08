"""One usage view (SPEC.md 16.6, 17.2, 17.4 and 17.5). Reads the usage ledger and the rated lines, both copied from
adapters by `services/ledger.py`; the console counts and rates nothing itself."""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models

FOCUS_VERSION = "1.4"
GROUPS = ("sku", "service", "resource", "day", "project", "meter")


def _names(db: Session, org_id: str) -> dict[str, tuple[str, str]]:
    """resource id -> (kind, name), for this organisation's resources only."""
    out = {}
    for e in db.scalars(select(models.Endpoint).where(models.Endpoint.organisation_id == org_id)):
        out[e.id] = ("endpoint", e.name)
    for j in db.scalars(select(models.TrainingJob).where(models.TrainingJob.organisation_id == org_id)):
        model = db.get(models.Model, j.model_id)
        out[j.id] = ("training_job", f"{model.name if model else 'job'} ({j.id[:8]})")
    for a in db.scalars(select(models.BareMetalAllocation).where(models.BareMetalAllocation.organisation_id == org_id)):
        out[a.id] = ("bare_metal", a.name)
    for c in db.scalars(select(models.Cluster).where(models.Cluster.organisation_id == org_id)):
        out[c.id] = ("cluster", c.name)
    from .. import products
    for table, kind in products.resource_tables():     # resources of the product packages (app/products)
        for r in db.scalars(select(table).where(table.organisation_id == org_id)):
            label = getattr(r, "name", None) or (f"{r.model} {kind.replace('_', ' ')}" if getattr(r, "model", None) else r.id[:8])
            out[r.id] = (kind, label)
    return out


def _fallback_name(resource_id: str) -> tuple[str, str]:
    """Resources with no console row: the serverless pool (`serverless:<model>`) and anything else by its id."""
    if resource_id.startswith("serverless:"):
        return "serverless", resource_id.split(":", 1)[1]
    return "unknown", resource_id[:8]


def _iso(t: datetime | None) -> str | None:
    if t is None:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).isoformat()


def report(db: Session, org: models.Organisation, project_ids: set[str], start: datetime, end: datetime) -> dict:
    """Usage from the ledger (copied from the MeteringAdapter) with amounts from `rated_usage` (copied from the
    BillingAdapter). An event the billing platform has not rated yet shows no amount ("pending")."""
    show_amounts = org.billing_mode == "usage"     # contract customers see usage for information only (17.5)
    events = list(db.scalars(select(models.UsageEvent).where(
        models.UsageEvent.organisation_id == org.id, models.UsageEvent.project_id.in_(project_ids),
        models.UsageEvent.ts_start < end, models.UsageEvent.ts_end > start).order_by(
        models.UsageEvent.ts_start, models.UsageEvent.sku, models.UsageEvent.resource_id)))
    rated = {}
    if show_amounts and events:
        rated = {r.event_id: r for r in db.scalars(select(models.RatedUsage).where(
            models.RatedUsage.organisation_id == org.id, models.RatedUsage.event_id.in_([e.event_id for e in events])))}
    names = _names(db, org.id)
    projects = {p.id: p.name for p in db.scalars(select(models.Project).where(models.Project.organisation_id == org.id))}
    lines = []
    for e in events:
        r = rated.get(e.event_id)
        kind, name = names.get(e.resource_id) or _fallback_name(e.resource_id)
        ts_start = e.ts_start if e.ts_start.tzinfo else e.ts_start.replace(tzinfo=timezone.utc)
        lines.append({
            "event_id": e.event_id, "project_id": e.project_id, "project": projects.get(e.project_id),
            "service_key": e.service_key, "resource_id": e.resource_id, "resource_kind": kind, "resource_name": name,
            "meter": e.meter, "quantity": round(float(e.quantity), 3), "unit": e.unit, "sku": e.sku,
            "day": ts_start.date().isoformat(), "ts_start": _iso(e.ts_start), "ts_end": _iso(e.ts_end),
            "pricing_quantity": float(r.pricing_quantity) if r else None, "pricing_unit": r.pricing_unit if r else None,
            "unit_price": float(r.unit_price) if r else None, "contract_price": bool(r and r.contract_price),
            "amount": float(r.amount) if r else None,
            "rating": None if not show_amounts else ("rated" if r else "pending"),
        })
    st = db.get(models.UsageSyncState, org.id)
    return {"organisation_id": org.id, "billing_mode": org.billing_mode, "currency": "USD" if show_amounts else None,
            "from": start.isoformat(), "to": end.isoformat(),
            "data_as_of": _iso(st.usage_as_of) if st else None,
            "collected_at": _iso(st.usage_collected_at) if st else None,
            "amounts_as_of": _iso(st.rated_synced_at) if st and show_amounts else None,
            "lines": lines, "totals": _totals(lines, show_amounts)}


def _totals(lines: list[dict], show_amounts: bool) -> dict:
    by_meter: dict[str, float] = defaultdict(float)
    for l in lines:
        by_meter[l["meter"]] += l["quantity"]
    gpu = sum(l["quantity"] for l in lines if l["meter"] == "gpu_seconds")
    training = sum(l["quantity"] for l in lines if l["meter"] == "gpu_seconds" and l["resource_kind"] == "training_job")
    nodes = sum(l["quantity"] for l in lines if l["meter"] == "node_seconds")
    tokens = sum(l["quantity"] for l in lines if l["unit"] == "tokens")
    amount = sum((Decimal(str(l["amount"])) for l in lines if l["amount"] is not None), Decimal("0"))
    return {"by_meter": {k: round(v, 3) for k, v in sorted(by_meter.items())},
            "gpu_hours": round(gpu / 3600, 4), "training_gpu_hours": round(training / 3600, 4),
            "serving_gpu_hours": round((gpu - training) / 3600, 4), "node_hours": round(nodes / 3600, 4),
            "tokens": int(tokens), "amount": float(amount) if show_amounts else None,
            "pending_lines": sum(1 for l in lines if l["rating"] == "pending")}


def rate_card(db: Session, org: models.Organisation) -> dict:
    """The cached rate card: list prices, with this organisation's own prices in their place (SPEC.md 16.6)."""
    st = db.get(models.UsageSyncState, org.id)
    if org.billing_mode != "usage":
        return {"billing_mode": org.billing_mode, "prices": [], "synced_at": None}
    rows = list(db.scalars(select(models.PriceCache).where(
        (models.PriceCache.organisation_id.is_(None)) | (models.PriceCache.organisation_id == org.id))))
    by_sku: dict[str, models.PriceCache] = {}
    for r in rows:
        if r.sku not in by_sku or r.organisation_id is not None:
            by_sku[r.sku] = r
    prices = [{"sku": r.sku, "meter": r.meter, "pricing_unit": r.pricing_unit, "unit_price": float(r.unit_price),
               "currency": r.currency, "contract_price": r.organisation_id is not None, "valid_from": _iso(r.valid_from),
               "valid_to": _iso(r.valid_to)} for r in sorted(by_sku.values(), key=lambda r: r.sku)]
    return {"billing_mode": org.billing_mode, "prices": prices, "synced_at": _iso(st.prices_synced_at) if st else None}


def group(lines: list[dict], by: str) -> list[dict]:
    field = {"sku": "sku", "service": "service_key", "resource": "resource_name", "day": "day", "project": "project",
             "meter": "meter"}[by]
    acc: dict[str, dict] = {}
    for l in lines:
        g = acc.setdefault(l[field], {"key": l[field], "quantity_by_unit": defaultdict(float), "amount": None})
        g["quantity_by_unit"][l["unit"]] += l["quantity"]
        if l["amount"] is not None:
            g["amount"] = (g["amount"] or 0) + l["amount"]
    out = []
    for g in acc.values():
        out.append({"key": g["key"], "quantity_by_unit": {u: round(q, 3) for u, q in g["quantity_by_unit"].items()},
                    "amount": None if g["amount"] is None else round(g["amount"], 6)})
    return sorted(out, key=lambda g: -(g["amount"] or 0))


def focus_rows(rep: dict, org: models.Organisation) -> list[dict]:
    """FOCUS 1.4 columns (SPEC.md 17.4), one row per SKU, project and day."""
    acc: dict[tuple, dict] = {}
    for l in rep["lines"]:
        k = (l["sku"], l["project_id"], l["day"])
        row = acc.get(k)
        if row is None:
            row = acc[k] = {
                "BillingAccountId": org.id, "BillingAccountName": org.name, "SubAccountId": l["project_id"],
                "SubAccountName": l["project"],
                "ServiceCategory": "AI and Machine Learning" if l["unit"] == "tokens" or l["service_key"] == "models" else "Compute",
                "ServiceName": l["service_key"], "SkuId": l["sku"], "ConsumedQuantity": 0.0, "ConsumedUnit": l["unit"],
                "PricingQuantity": 0.0 if l["pricing_quantity"] is not None else None, "PricingUnit": l["pricing_unit"],
                "ListCost": 0.0 if l["amount"] is not None else None, "BilledCost": 0.0 if l["amount"] is not None else None,
                "BillingCurrency": rep["currency"], "ChargePeriodStart": f"{l['day']}T00:00:00+00:00",
                "ChargePeriodEnd": None}
        row["ConsumedQuantity"] += l["quantity"]
        if l["pricing_quantity"] is not None:
            row["PricingQuantity"] += l["pricing_quantity"]
        if l["amount"] is not None:
            row["BilledCost"] += l["amount"]
            # Without the list price from the billing platform, a contract line's list cost is not known here.
            row["ListCost"] = None if l["contract_price"] else (row["ListCost"] or 0.0) + l["amount"]
    for row in acc.values():
        row["ChargePeriodEnd"] = (date.fromisoformat(row["ChargePeriodStart"][:10]) + timedelta(days=1)).isoformat() + "T00:00:00+00:00"
        for k in ("ConsumedQuantity", "PricingQuantity", "ListCost", "BilledCost"):
            if row[k] is not None:
                row[k] = round(row[k], 6)
    return sorted(acc.values(), key=lambda r: (r["ChargePeriodStart"], r["SubAccountId"], r["SkuId"]))
