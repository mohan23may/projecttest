"""Billing reconciliation and shadow invoices (programme F.5 and C.6; tests E8 and E9).

The console counts and rates nothing (SPEC.md 17.2). Reconciliation compares three independent records of the same
period and reports any difference larger than the tolerance (`RECONCILE_TOLERANCE_PCT`):

1. `ledger_vs_billing`: usage in the Sharon AI ledger (`usage_events`, copied from the metering system) against the
   quantities in the billing platform's rated lines, per SKU.
2. `ledger_vs_inventory`: for platform resources (clusters, instances), GPU-seconds in the ledger against the
   platform's own allocation records (`platform_allocations`), per resource.
3. `shadow_vs_invoice`: the shadow invoice (ledger events priced with the rated lines copied into `rated_usage`)
   against the invoice the billing platform issues for the period.

`run_daily` is the daily job: it copies the previous UTC day's usage and rated lines into the ledger and then
reconciles every organisation. Run it once a day, e.g. from a Kubernetes CronJob:
`python -m app.products.platform.reconciliation` (or call `POST /v1/internal/platform/reconcile`).
"""
from collections import defaultdict
from datetime import date, datetime, time as dtime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import config, models as core
from ...services import ledger
from ...services import usage as usage_svc
from . import models as pm


def _utc(t: datetime) -> datetime:
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _pct(a: Decimal, b: Decimal) -> float:
    if a == b:
        return 0.0
    return float(abs(a - b) / max(abs(a), abs(b)) * 100)


CENT = Decimal("0.01")


def cents(x) -> Decimal:
    """An amount as shown: half up to the cent."""
    return Decimal(str(x)).quantize(CENT, ROUND_HALF_UP)


def within(ours, theirs, tolerance: float) -> tuple[float, bool]:
    """The one tolerance rule of the reconciliation and the invoice check: the difference as a share of the larger
    value, within `tolerance` percent (RECONCILE_TOLERANCE_PCT). Returns (difference %, within)."""
    pct = _pct(Decimal(str(ours)), Decimal(str(theirs)))
    return pct, pct <= tolerance


def _ledger_events(db: Session, org_id: str, start: datetime, end: datetime) -> list[core.UsageEvent]:
    return list(db.scalars(select(core.UsageEvent).where(
        core.UsageEvent.organisation_id == org_id, core.UsageEvent.ts_start >= start, core.UsageEvent.ts_start < end)))


def shadow_invoice(db: Session, org_id: str, start: datetime, end: datetime) -> dict:
    """The invoice Sharon AI expects, from its own ledger and the rated lines copied from the billing platform."""
    events = _ledger_events(db, org_id, start, end)
    rated = {r.event_id: r for r in db.scalars(select(core.RatedUsage).where(
        core.RatedUsage.organisation_id == org_id, core.RatedUsage.event_id.in_([e.event_id for e in events])))} if events else {}
    by_sku: dict[str, dict] = {}
    for e in events:
        row = by_sku.setdefault(e.sku, {"sku": e.sku, "quantity": Decimal("0"), "unit": e.unit, "amount": Decimal("0"),
                                        "pending_events": 0})
        row["quantity"] += Decimal(e.quantity)
        r = rated.get(e.event_id)
        if r is None:
            row["pending_events"] += 1
        else:
            row["amount"] += Decimal(r.amount)
    total = sum((r["amount"] for r in by_sku.values()), Decimal("0"))
    lines = [{**r, "quantity": str(r["quantity"]), "amount": str(r["amount"])} for _, r in sorted(by_sku.items())]
    return {"organisation_id": org_id, "period_start": start.isoformat(), "period_end": end.isoformat(),
            "currency": "USD", "lines": lines, "total": str(total),
            "pending_events": sum(r["pending_events"] for r in by_sku.values())}


def _item(name: str, ours, theirs, tolerance: float) -> dict:
    ours, theirs = Decimal(str(ours)), Decimal(str(theirs))
    pct, ok = within(ours, theirs, tolerance)
    return {"key": name, "ledger": str(ours), "other": str(theirs), "difference_pct": round(pct, 4), "within_tolerance": ok}


def reconcile(db: Session, billing, org: core.Organisation, start: datetime, end: datetime,
              tolerance: float | None = None) -> pm.ReconciliationRun:
    tolerance = config.RECONCILE_TOLERANCE_PCT if tolerance is None else tolerance
    events = _ledger_events(db, org.id, start, end)

    # 1. ledger against the billing platform's rated lines, per SKU
    ledger_qty: dict[str, Decimal] = defaultdict(Decimal)
    for e in events:
        ledger_qty[e.sku] += Decimal(e.quantity)
    billed_qty: dict[str, Decimal] = defaultdict(Decimal)
    for r in billing.rated_lines(org.id, start, end):
        if r.line.organisation_id == org.id and start <= r.line.ts_start < end:
            billed_qty[r.line.sku] += Decimal(str(r.line.quantity))
    check1 = [_item(sku, ledger_qty.get(sku, 0), billed_qty.get(sku, 0), tolerance)
              for sku in sorted(set(ledger_qty) | set(billed_qty))]

    # 2. ledger against the platform's allocation records, per resource
    expected: dict[str, Decimal] = defaultdict(Decimal)
    # bare metal is billed on node-seconds from acceptance, not metered GPU-seconds, so it has no line here
    for a in db.scalars(select(pm.Allocation).where(pm.Allocation.organisation_id == org.id,
                                                    pm.Allocation.resource_kind != "bare_metal")):
        a_start, a_end = max(_utc(a.started_at), start), min(_utc(a.ended_at) if a.ended_at else end, end)
        expected[a.resource_id] += Decimal(str(max(0.0, (a_end - a_start).total_seconds()) * a.gpus))
    metered: dict[str, Decimal] = defaultdict(Decimal)
    for e in events:
        if e.resource_id in expected and e.meter == "gpu_seconds":
            metered[e.resource_id] += Decimal(e.quantity)
    check2 = [_item(rid, metered.get(rid, 0), qty, tolerance) for rid, qty in sorted(expected.items())]

    # 3. shadow invoice against the billing platform's invoice
    shadow = shadow_invoice(db, org.id, start, end)
    invoice = billing.issue_invoice(org.id, start, end) if hasattr(billing, "issue_invoice") else None
    check3 = [_item("total", shadow["total"], invoice["total"] if invoice else 0, tolerance)]
    if shadow["pending_events"]:
        check3[0]["within_tolerance"] = False
        check3[0]["note"] = f"{shadow['pending_events']} ledger events have no rated line yet"

    checks = {"ledger_vs_billing": check1, "ledger_vs_inventory": check2, "shadow_vs_invoice": check3,
              "invoice_id": invoice["invoice_id"] if invoice else None}
    ok = all(i["within_tolerance"] for k in ("ledger_vs_billing", "ledger_vs_inventory", "shadow_vs_invoice") for i in checks[k])
    run = db.scalar(select(pm.ReconciliationRun).where(pm.ReconciliationRun.organisation_id == org.id,
                                                       pm.ReconciliationRun.period_start == start,
                                                       pm.ReconciliationRun.period_end == end))
    if run is None:
        run = pm.ReconciliationRun(organisation_id=org.id, period_start=start, period_end=end)
        db.add(run)
    run.status, run.tolerance_pct, run.checks = ("reconciled" if ok else "mismatch"), tolerance, checks
    run.created_at = datetime.now(timezone.utc)
    db.commit()
    return run


def run_out(r: pm.ReconciliationRun) -> dict:
    return {"id": r.id, "organisation_id": r.organisation_id, "period_start": _utc(r.period_start).isoformat(),
            "period_end": _utc(r.period_end).isoformat(), "status": r.status, "tolerance_pct": r.tolerance_pct,
            "checks": r.checks, "created_at": _utc(r.created_at).isoformat()}


def day_window(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, dtime(0), tzinfo=timezone.utc)
    return start, start + timedelta(days=1)


def run_daily(db: Session, metering, billing, day: date | None = None, org_ids: list[str] | None = None,
              start: datetime | None = None, end: datetime | None = None) -> list[pm.ReconciliationRun]:
    """Copy the period's usage and rated lines into the ledger, then reconcile each organisation. The period is
    the previous UTC day unless given."""
    if start is None or end is None:
        start, end = day_window(day or (datetime.now(timezone.utc).date() - timedelta(days=1)))
    ledger.run(db, metering, billing, org_ids, start, end)
    q = select(core.Organisation)
    if org_ids:
        q = q.where(core.Organisation.id.in_(org_ids))
    return [reconcile(db, billing, org, start, end) for org in db.scalars(q)]


def invoice_check(db: Session, billing, org: core.Organisation, start: datetime, end: datetime) -> dict:
    """E9: the customer's usage view (GET /v1/usage for every project) against the billing platform's invoice.
    Both totals are compared as shown, rounded to the cent, and on the reconciliation's tolerance rule (`within`), so
    the check and the daily reconciliation agree."""
    tolerance = config.RECONCILE_TOLERANCE_PCT
    projects = set(db.scalars(select(core.Project.id).where(core.Project.organisation_id == org.id)))
    rep = usage_svc.report(db, org, projects, start, end)
    console_total = cents(rep["totals"]["amount"] or 0)
    invoice = billing.issue_invoice(org.id, start, end)
    invoice_total = cents(invoice["total"])
    diff = abs(console_total - invoice_total)
    pct, ok = within(console_total, invoice_total, tolerance)
    return {"organisation_id": org.id, "period_start": start.isoformat(), "period_end": end.isoformat(),
            "console_total": float(console_total), "invoice_total": float(invoice_total), "invoice_id": invoice["invoice_id"],
            "difference": float(diff), "difference_pct": round(pct, 4), "tolerance_pct": tolerance,
            "tolerance_amount": float(cents(max(console_total, invoice_total) * Decimal(str(tolerance)) / 100)),
            "matches": ok, "pending_lines": rep["totals"]["pending_lines"]}


if __name__ == "__main__":
    from ...adapters.metering import get_metering
    from ...db import SessionLocal
    from .adapters import get_platform_billing
    with SessionLocal() as session:
        for r in run_daily(session, get_metering(), get_platform_billing()):
            print(r.organisation_id, r.status)
