"""BillingAdapter (SPEC.md 17.6). The billing platform owns prices, rating and invoices; the console only displays them.

The mock rates usage as quantity x unit price (SPEC.md 16.6) from a small invented price list. The prices are
placeholders for local development, not Sharon AI prices.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Protocol

from .. import config
from .metering import UsageLine, event_key, get_metering

# sku -> (pricing unit, price per pricing unit in USD, meter units per pricing unit)
MOCK_PRICES = {
    "serverless.input_tokens": ("1M tokens", Decimal("0.20"), 1_000_000),
    "serverless.cache_read_input_tokens": ("1M tokens", Decimal("0.05"), 1_000_000),
    "serverless.output_tokens": ("1M tokens", Decimal("0.60"), 1_000_000),
    "dedicated.input_tokens": ("1M tokens", Decimal("0"), 1_000_000),        # dedicated endpoints are billed on GPU time
    "dedicated.cache_read_input_tokens": ("1M tokens", Decimal("0"), 1_000_000),
    "dedicated.output_tokens": ("1M tokens", Decimal("0"), 1_000_000),
}
MOCK_GPU_HOUR = {"H200": Decimal("3.50"), "H100": Decimal("2.60"), "B200": Decimal("5.00")}
DEFAULT_GPU_HOUR = Decimal("3.00")
MOCK_NODE_HOUR = {"H200": Decimal("26.00"), "H100": Decimal("19.00"), "B200": Decimal("38.00")}   # 8-GPU servers
DEFAULT_NODE_HOUR = Decimal("22.00")
GPU_TYPES = ("H200", "H100", "B200")
CURRENCY = "USD"


@dataclass(frozen=True)
class Price:
    sku: str
    pricing_unit: str
    unit_price: Decimal          # per pricing unit
    units_per_pricing_unit: int  # meter units in one pricing unit, e.g. 3600 GPU-seconds in a GPU-hour
    currency: str
    organisation_id: str | None  # set for a contract price that applies to one organisation only
    meter: str = ""
    valid_from: datetime | None = None
    valid_to: datetime | None = None


@dataclass(frozen=True)
class RatedLine:
    line: UsageLine
    pricing_quantity: Decimal
    price: Price
    amount: Decimal
    event_id: str = ""


def meter_of(sku: str) -> str:
    if sku.startswith("gpu."):
        return "gpu_seconds"
    if sku.startswith("node."):
        return "node_seconds"
    return sku.split(".", 1)[1] if "." in sku else sku


class BillingAdapter(Protocol):
    def prices(self, org_id: str | None) -> list[Price]: ...
    def price_for(self, org_id: str, sku: str) -> Price: ...
    def rated_lines(self, org_id: str, start: datetime, end: datetime) -> list[RatedLine]: ...
    def invoices(self, org_id: str) -> list[dict]: ...


class MockBilling:
    """Plays the billing platform: it holds the rate card, reads usage from the same metering feed (as a billing
    platform integrated with Rafay does) and rates each usage event once, by its `event_id`."""

    def __init__(self) -> None:
        self.contract_prices: dict[tuple[str, str], Decimal] = {}   # (organisation_id, sku) -> price per pricing unit
        self.contract_valid_from: dict[tuple[str, str], datetime] = {}

    def set_contract_price(self, org_id: str, sku: str, price: Decimal, valid_from: datetime | None = None) -> None:
        self.contract_prices[(org_id, sku)] = price
        self.contract_valid_from[(org_id, sku)] = valid_from or datetime.now(timezone.utc)

    def prices(self, org_id):
        """The list rate card (org_id None) or one organisation's contract prices (SPEC.md 17.6)."""
        if org_id is None:
            skus = list(MOCK_PRICES) + [f"gpu.{g}.{use}" for g in GPU_TYPES for use in ("serving", "training")] \
                + [f"node.{g}.bare_metal" for g in GPU_TYPES]
            return [self._list_price(s) for s in skus]
        return [self.price_for(o, s) for (o, s) in self.contract_prices if o == org_id]

    def _list_price(self, sku: str) -> Price:
        meter = meter_of(sku)
        if sku in MOCK_PRICES:
            unit, price, per = MOCK_PRICES[sku]
            return Price(sku, unit, price, per, CURRENCY, None, meter)
        if sku.startswith("gpu."):
            gpu = sku.split(".")[1]
            return Price(sku, "GPU-hour", MOCK_GPU_HOUR.get(gpu, DEFAULT_GPU_HOUR), 3600, CURRENCY, None, meter)
        if sku.startswith("node."):
            gpu = sku.split(".")[1]
            return Price(sku, "node-hour", MOCK_NODE_HOUR.get(gpu, DEFAULT_NODE_HOUR), 3600, CURRENCY, None, meter)
        return Price(sku, "unit", Decimal("0"), 1, CURRENCY, None, meter)

    def price_for(self, org_id, sku):
        base = self._list_price(sku)
        override = self.contract_prices.get((org_id, sku))
        if override is None:
            return base
        return Price(sku, base.pricing_unit, override, base.units_per_pricing_unit, base.currency, org_id, base.meter,
                     self.contract_valid_from.get((org_id, sku)))

    def rated_lines(self, org_id, start, end):
        metering = get_metering()
        lines = metering.compute_usage(org_id, start, end).lines + metering.token_usage(org_id, start, end).lines
        out: dict[str, RatedLine] = {}
        for line in lines:                          # a usage event seen twice is rated once (SPEC.md 16.9 test 18)
            price = self.price_for(org_id, line.sku)
            qty = Decimal(str(line.quantity)) / price.units_per_pricing_unit
            key = event_key(line)
            out[key] = RatedLine(line, qty, price, (qty * price.unit_price).quantize(Decimal("0.000001")), key)
        return list(out.values())

    def invoices(self, org_id):
        return []


class NotBuiltBilling:
    def __getattr__(self, name):
        raise NotImplementedError("Billing platform adapter waits on Sharon AI naming its platform (SPEC.md 17.7)")


_instance = None


def get_billing() -> BillingAdapter:
    global _instance
    if _instance is None:
        _instance = MockBilling() if config.BILLING_ADAPTER == "mock" else NotBuiltBilling()
    return _instance
