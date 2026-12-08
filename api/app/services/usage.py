"""One usage view (SPEC.md 16.6, 17.2, 17.4 and 17.5). Reads usage from the MeteringAdapter and amounts from the
BillingAdapter; the console counts and rates nothing itself."""
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models
from ..adapters.billing import BillingAdapter
from ..adapters.metering import MeteringAdapter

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
    return out


def report(db: Session, metering: MeteringAdapter, billing: BillingAdapter, org: models.Organisation,
           project_ids: set[str], start: datetime, end: datetime) -> dict:
    compute = metering.compute_usage(org.id, start, end)
    tokens = metering.token_usage(org.id, start, end)
    as_of = min(compute.as_of, tokens.as_of)
    show_amounts = org.billing_mode == "usage"     # contract customers see usage for information only (17.5)
    rated = {}
    if show_amounts:
        for r in billing.rated_lines(org.id, start, end):
            rated[_key(r.line)] = r
    names = _names(db, org.id)
    projects = {p.id: p.name for p in db.scalars(select(models.Project).where(models.Project.organisation_id == org.id))}
    lines = []
    for line in compute.lines + tokens.lines:
        # Defence in depth: keep only this organisation's projects that the caller may see.
        if line.organisation_id != org.id or line.project_id not in project_ids:
            continue
        r = rated.get(_key(line))
        kind, name = names.get(line.resource_id, ("unknown", line.resource_id[:8]))
        lines.append({
            "project_id": line.project_id, "project": projects.get(line.project_id), "service_key": line.service_key,
            "resource_id": line.resource_id, "resource_kind": kind, "resource_name": name, "meter": line.meter,
            "quantity": round(line.quantity, 3), "unit": line.unit, "sku": line.sku,
            "day": line.ts_start.date().isoformat(), "ts_start": line.ts_start.isoformat(), "ts_end": line.ts_end.isoformat(),
            "pricing_quantity": float(r.pricing_quantity) if r else None, "pricing_unit": r.price.pricing_unit if r else None,
            "unit_price": float(r.price.unit_price) if r else None, "contract_price": bool(r and r.price.organisation_id),
            "amount": float(r.amount) if r else None,
        })
    return {"organisation_id": org.id, "billing_mode": org.billing_mode, "currency": "USD" if show_amounts else None,
            "from": start.isoformat(), "to": end.isoformat(), "data_as_of": as_of.isoformat(), "lines": lines,
            "totals": _totals(lines, show_amounts)}


def _key(line) -> tuple:
    return (line.project_id, line.resource_id, line.meter, line.sku, line.ts_start.isoformat())


def _totals(lines: list[dict], show_amounts: bool) -> dict:
    by_meter: dict[str, float] = defaultdict(float)
    for l in lines:
        by_meter[l["meter"]] += l["quantity"]
    gpu = sum(l["quantity"] for l in lines if l["meter"] == "gpu_seconds")
    training = sum(l["quantity"] for l in lines if l["meter"] == "gpu_seconds" and l["resource_kind"] == "training_job")
    tokens = sum(l["quantity"] for l in lines if l["unit"] == "tokens")
    amount = sum((Decimal(str(l["amount"])) for l in lines if l["amount"] is not None), Decimal("0"))
    return {"by_meter": {k: round(v, 3) for k, v in sorted(by_meter.items())},
            "gpu_hours": round(gpu / 3600, 4), "training_gpu_hours": round(training / 3600, 4),
            "serving_gpu_hours": round((gpu - training) / 3600, 4), "tokens": int(tokens),
            "amount": float(amount) if show_amounts else None}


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
