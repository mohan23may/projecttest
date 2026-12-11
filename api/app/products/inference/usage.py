"""Usage of the inference products, as the metering system reports it (A1.5, A1.8, A1.9, A1.14, A1.17, A1.18, A1.21).

The gateway (Token Factory) meters every data-plane request; `token_source` turns its records into usage lines, one
per project, resource, SKU, meter and UTC day, as Rafay's token usage API would report them. Cached input is its own
meter (`cache_read_input_tokens`) and its own SKU, priced lower. Reserved throughput is reported as kTPM-seconds by
`reservation_source`. The console counts nothing: it reads these through the MeteringAdapter like every other usage.

SKUs (prices are placeholders the mock billing platform uses; the real rate card lives in the billing platform):
- `serverless.<model>.<meter>`, `serverless.<model>.priority.<meter>`, `serverless.<model>.background.<meter>`
- `batch.<model>.<meter>` (half the standard rate), `reserved.<model>.<meter>` (covered by the reservation)
- `reserved.<model>.throughput` (per 1,000 tokens per minute per hour), `dedicated.<meter>` and
  `dedicated.lora.<meter>` (dedicated endpoints are billed on GPU time)

`reconcile` is the A1.5 check (tests E6 and P10): ledger tokens per resource and meter against the engine's own
counters for the same resource.
"""
import hashlib
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import models
from ...adapters import billing
from ...adapters.gateway import get_gateway
from ...adapters.metering import DAY, UsageLine, split_by_day
from ...adapters.serving import get_serving
from .catalogue import BATCH_MULTIPLIER, CACHED_FRACTION, RESERVED_PER_KTPM_HOUR, SERVERLESS, TIER_MULTIPLIER

METERS = ("input_tokens", "cache_read_input_tokens", "output_tokens")
MILLION = 1_000_000


def _dt(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, timezone.utc)


def _event_id(*parts) -> str:
    """Its own idempotency namespace, so these lines never collide with the gateway's playground lines."""
    return "ue_" + hashlib.sha256("|".join(["inference-dataplane", *map(str, parts)]).encode()).hexdigest()[:32]


def token_source(org_id: str, start: float, end: float) -> list[UsageLine]:
    sums: dict[tuple, float] = defaultdict(float)
    for r in getattr(get_gateway(), "token_records", []):
        if r["organisation_id"] != org_id or not start <= r["ts"] < end:
            continue
        day = r["ts"] // DAY * DAY
        for meter in METERS:
            if r[meter]:
                sums[(r["project_id"], r["service_key"], r["resource_id"], r["sku_prefix"], day, meter)] += r[meter]
    out = []
    for (project, service, resource, prefix, day, meter), qty in sorted(sums.items()):
        sku = f"{prefix}.{meter}"
        a, b = max(day, start), min(day + DAY, end)
        out.append(UsageLine(org_id, project, service, resource, meter, qty, "tokens", sku, _dt(a), _dt(b),
                             _event_id(org_id, project, resource, sku, day)))
    return out


def reservation_source(org_id: str, start: float, end: float) -> list[UsageLine]:
    gw = get_gateway()
    out = []
    for rid, r in getattr(gw, "reservations", {}).items():
        if r["organisation_id"] != org_id:
            continue
        stop = r["cancelled"] if r["cancelled"] is not None else gw.clock()
        sku = f"reserved.{r['model']}.throughput"
        for a, b in split_by_day(r["created"], stop, start, end):
            out.append(UsageLine(org_id, r["project_id"], "serverless", rid, "reserved_ktpm_seconds", (b - a) * r["tpm"] / 1000,
                                 "kTPM-seconds", sku, _dt(a), _dt(b), _event_id(org_id, r["project_id"], rid, sku, a // DAY)))
    return out


def price_list() -> dict[str, tuple]:
    """The mock billing platform's entries for these SKUs: sku -> (pricing unit, price, meter units per pricing unit)."""
    out = {}
    for model, s in SERVERLESS.items():
        base = {"input_tokens": s["price_input"], "cache_read_input_tokens": s["price_input"] * CACHED_FRACTION,
                "output_tokens": s["price_output"]}
        for meter, price in base.items():
            for t, mult in TIER_MULTIPLIER.items():
                suffix = "" if t == "standard" else f".{t}"
                out[f"serverless.{model}{suffix}.{meter}"] = ("1M tokens", price * mult, MILLION)
            out[f"batch.{model}.{meter}"] = ("1M tokens", price * BATCH_MULTIPLIER, MILLION)
            out[f"reserved.{model}.{meter}"] = ("1M tokens", Decimal("0"), MILLION)
        out[f"reserved.{model}.throughput"] = ("1k TPM-hour", RESERVED_PER_KTPM_HOUR, 3600)
    for meter in METERS:
        out[f"dedicated.lora.{meter}"] = ("1M tokens", Decimal("0"), MILLION)
    return out


def register_prices() -> None:
    """Adds the SKUs to the mock billing platform's rate card (BILLING_ADAPTER=mock only)."""
    for sku, entry in price_list().items():
        billing.MOCK_PRICES.setdefault(sku, entry)


def reconcile(db: Session, org_id: str, project_ids: set[str], start: datetime, end: datetime) -> dict:
    """Ledger (usage_events, copied from metering) against the engine's counters, per project, resource and meter.
    Uses whole UTC days, the granularity of both."""
    s = start.timestamp() // DAY * DAY
    e = -(-end.timestamp() // DAY) * DAY
    ledger: dict[tuple, Decimal] = defaultdict(Decimal)
    for ev in db.scalars(select(models.UsageEvent).where(
            models.UsageEvent.organisation_id == org_id, models.UsageEvent.project_id.in_(project_ids),
            models.UsageEvent.meter.in_(METERS), models.UsageEvent.ts_start >= _dt(s), models.UsageEvent.ts_start < _dt(e))):
        ledger[(ev.project_id, ev.resource_id, ev.meter)] += Decimal(ev.quantity)
    counters = get_serving().token_counters(org_id, s, e) if hasattr(get_serving(), "token_counters") else {}
    keys = {k[:2] for k in ledger} | {k for k in counters if k[0] in project_ids}
    rows, matched = [], True
    for project, resource in sorted(keys):
        for meter in METERS:
            lv = int(ledger.get((project, resource, meter), 0))
            ev = int(counters.get((project, resource), {}).get(meter, 0))
            ok = lv == ev
            matched &= ok
            rows.append({"project_id": project, "resource_id": resource, "meter": meter, "ledger": lv, "endpoint": ev,
                         "difference": lv - ev, "matched": ok})
    return {"from": _dt(s).isoformat(), "to": _dt(e).isoformat(), "matched": matched, "rows": rows}


def cache_stats(org_id: str, project_id: str, start: datetime, end: datetime) -> list[dict]:
    """A1.14: prompt-cache hit rate per resource (endpoint, adapter, serverless model, reservation) from metered tokens,
    and what the cache saved: cached input tokens x (input price - cached input price), both read from the
    BillingAdapter for the same SKU. `saved` is null with a reason when either price is not available (for example a
    dedicated endpoint billed by GPU time, whose token SKUs carry no price)."""
    from ...adapters.metering import get_metering
    acc: dict[str, dict] = {}
    cached: dict[str, dict[str, int]] = {}
    for line in get_metering().token_usage(org_id, start, end).lines:
        if line.project_id != project_id or line.meter not in ("input_tokens", "cache_read_input_tokens"):
            continue
        a = acc.setdefault(line.resource_id, {"resource_id": line.resource_id, "input_tokens": 0, "cache_read_input_tokens": 0})
        a[line.meter] += int(line.quantity)
        if line.meter == "cache_read_input_tokens":
            by_sku = cached.setdefault(line.resource_id, {})
            by_sku[line.sku] = by_sku.get(line.sku, 0) + int(line.quantity)
    out = []
    for a in acc.values():
        total = a["input_tokens"] + a["cache_read_input_tokens"]
        out.append({**a, "prompt_tokens": total, "hit_rate": round(a["cache_read_input_tokens"] / total, 4) if total else 0.0,
                    **_cache_saving(org_id, cached.get(a["resource_id"], {}))})
    return sorted(out, key=lambda x: x["resource_id"])


def _cache_saving(org_id: str, cached: dict[str, int]) -> dict:
    """Prices come from the BillingAdapter only; the platform never invents one."""
    if not cached:
        return {"saved": 0.0, "currency": None, "saved_reason": None}
    from ...adapters.billing import get_billing
    billing, saved, currency = get_billing(), Decimal("0"), None
    for sku, tokens in cached.items():
        input_sku = sku.rsplit(".", 1)[0] + ".input_tokens"
        try:
            pin, pcached = billing.price_for(org_id, input_sku), billing.price_for(org_id, sku)
        except NotImplementedError:
            return {"saved": None, "currency": None, "saved_reason": "The billing platform is not connected, so no price is available"}
        if pin.unit_price <= 0 or pin.pricing_unit == "unit" or pcached.pricing_unit == "unit" or pin.currency != pcached.currency:
            return {"saved": None, "currency": None,
                    "saved_reason": f"No per-token input price for {input_sku} (billed another way, for example by GPU time)"}
        per_in = pin.unit_price / pin.units_per_pricing_unit
        per_cached = pcached.unit_price / pcached.units_per_pricing_unit
        saved += Decimal(tokens) * (per_in - per_cached)
        currency = pin.currency
    return {"saved": float(saved.quantize(Decimal("0.000001"))), "currency": currency, "saved_reason": None}
