"""Usage ledger and billing copies (phase 5a; SPEC.md 16.6, 17.2; project document 2.1 and F.5).

Three copies, each idempotent:

- `collect`: usage events from the MeteringAdapter (Rafay Usage Metering and Token Factory) into `usage_events`,
  keyed by `event_id`. Collecting an event again replaces its quantity; it never adds a second row.
- `sync_prices`: the billing platform's rate card into `price_cache` (list prices, and contract prices per
  organisation).
- `sync_rated`: the billing platform's rated lines into `rated_usage`, keyed by `event_id`.

The console still counts and rates nothing: every number is copied from an adapter.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import config, models
from ..adapters.billing import BillingAdapter
from ..adapters.metering import MeteringAdapter, event_key


def _utc(t: datetime) -> datetime:
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def default_window(now: datetime) -> tuple[datetime, datetime]:
    """From the start of the previous month (late events and corrections) to now."""
    first = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    start = (first - timedelta(days=1)).replace(day=1)
    return start, now


def _state(db: Session, org_id: str) -> models.UsageSyncState:
    st = db.get(models.UsageSyncState, org_id)
    if st is None:
        st = models.UsageSyncState(organisation_id=org_id)
        db.add(st)
    return st


def collect(db: Session, metering: MeteringAdapter, org: models.Organisation, start: datetime, end: datetime) -> dict:
    compute = metering.compute_usage(org.id, start, end)
    tokens = metering.token_usage(org.id, start, end)
    now = datetime.now(timezone.utc)
    seen: dict[str, tuple] = {}
    for source, report in (("compute", compute), ("tokens", tokens)):
        for line in report.lines:
            if line.organisation_id != org.id:          # an adapter must never hand us another tenant's usage
                continue
            seen[event_key(line)] = (source, line)      # the same event twice in one feed is one event
    existing = {e.event_id: e for e in db.scalars(select(models.UsageEvent).where(
        models.UsageEvent.organisation_id == org.id, models.UsageEvent.event_id.in_(list(seen))))} if seen else {}
    created = updated = 0
    for key, (source, line) in seen.items():
        qty = str(Decimal(str(line.quantity)))
        row = existing.get(key)
        if row is None:
            db.add(models.UsageEvent(event_id=key, organisation_id=org.id, project_id=line.project_id,
                                     service_key=line.service_key, resource_id=line.resource_id, meter=line.meter,
                                     quantity=qty, unit=line.unit, sku=line.sku, ts_start=line.ts_start,
                                     ts_end=line.ts_end, source=source, collected_at=now))
            created += 1
        elif row.quantity != qty or _utc(row.ts_end) != line.ts_end:
            row.quantity, row.ts_end, row.collected_at = qty, line.ts_end, now
            updated += 1
    st = _state(db, org.id)
    st.usage_as_of = min(compute.as_of, tokens.as_of)
    st.usage_collected_at = now
    db.commit()
    return {"events": len(seen), "created": created, "updated": updated}


def sync_prices(db: Session, billing: BillingAdapter, orgs: list[models.Organisation]) -> int:
    """Replace the cached rate card: list prices (no organisation) and each organisation's own prices."""
    now = datetime.now(timezone.utc)
    rows = [(None, p) for p in billing.prices(None)] + [(o.id, p) for o in orgs for p in billing.prices(o.id)]
    db.execute(delete(models.PriceCache).where(models.PriceCache.organisation_id.is_(None)))
    for o in orgs:
        db.execute(delete(models.PriceCache).where(models.PriceCache.organisation_id == o.id))
    for org_id, p in rows:
        db.add(models.PriceCache(organisation_id=org_id, sku=p.sku, meter=p.meter, pricing_unit=p.pricing_unit,
                                 units_per_pricing_unit=p.units_per_pricing_unit, unit_price=str(p.unit_price),
                                 currency=p.currency, valid_from=p.valid_from, valid_to=p.valid_to, synced_at=now))
    for o in orgs:
        _state(db, o.id).prices_synced_at = now
    db.commit()
    return len(rows)


def sync_rated(db: Session, billing: BillingAdapter, org: models.Organisation, start: datetime, end: datetime) -> dict:
    now = datetime.now(timezone.utc)
    lines = {r.event_id or event_key(r.line): r for r in billing.rated_lines(org.id, start, end)
             if r.line.organisation_id == org.id}
    existing = {r.event_id: r for r in db.scalars(select(models.RatedUsage).where(
        models.RatedUsage.organisation_id == org.id, models.RatedUsage.event_id.in_(list(lines))))} if lines else {}
    created = updated = 0
    for key, r in lines.items():
        values = dict(sku=r.line.sku, pricing_quantity=str(r.pricing_quantity), pricing_unit=r.price.pricing_unit,
                      unit_price=str(r.price.unit_price), contract_price=bool(r.price.organisation_id),
                      amount=str(r.amount), currency=r.price.currency)
        row = existing.get(key)
        if row is None:
            db.add(models.RatedUsage(event_id=key, organisation_id=org.id, synced_at=now, **values))
            created += 1
        elif any(getattr(row, k) != v for k, v in values.items()):
            for k, v in values.items():
                setattr(row, k, v)
            row.synced_at = now
            updated += 1
    _state(db, org.id).rated_synced_at = now
    db.commit()
    return {"lines": len(lines), "created": created, "updated": updated}


def run(db: Session, metering: MeteringAdapter, billing: BillingAdapter, org_ids: list[str] | None = None,
        start: datetime | None = None, end: datetime | None = None) -> dict:
    """One pass for every organisation (or the ones named): usage, then prices, then rated lines."""
    end = end or datetime.now(timezone.utc)
    if start is None:
        start, _ = default_window(end)
    q = select(models.Organisation)
    if org_ids:
        q = q.where(models.Organisation.id.in_(org_ids))
    orgs = list(db.scalars(q))
    out = {"organisations": len(orgs), "usage": {}, "rated": {}}
    for o in orgs:
        out["usage"][o.id] = collect(db, metering, o, start, end)
    out["prices"] = sync_prices(db, billing, orgs)
    for o in orgs:
        out["rated"][o.id] = sync_rated(db, billing, o, start, end)
    return out


_last_run = 0.0


def maybe_run(db: Session, metering: MeteringAdapter, billing: BillingAdapter, now: float) -> bool:
    """Called by the reconciler loop; runs at most every COLLECT_INTERVAL seconds (0 turns it off)."""
    global _last_run
    if not config.COLLECT_INTERVAL or now - _last_run < config.COLLECT_INTERVAL:
        return False
    _last_run = now
    run(db, metering, billing)
    return True
