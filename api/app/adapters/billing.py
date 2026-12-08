"""BillingAdapter (SPEC.md 17.6). The billing platform owns prices, rating and invoices; the console only displays them.

The mock rates usage as quantity x unit price (SPEC.md 16.6) from a small invented price list. The prices are
placeholders for local development, not Sharon AI prices.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from .. import config
from .metering import UsageLine, get_metering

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
CURRENCY = "USD"


@dataclass(frozen=True)
class Price:
    sku: str
    pricing_unit: str
    unit_price: Decimal          # per pricing unit
    units_per_pricing_unit: int  # meter units in one pricing unit, e.g. 3600 GPU-seconds in a GPU-hour
    currency: str
    organisation_id: str | None  # set for a contract price that applies to one organisation only


@dataclass(frozen=True)
class RatedLine:
    line: UsageLine
    pricing_quantity: Decimal
    price: Price
    amount: Decimal


class BillingAdapter(Protocol):
    def price_for(self, org_id: str, sku: str) -> Price: ...
    def rated_lines(self, org_id: str, start: datetime, end: datetime) -> list[RatedLine]: ...
    def invoices(self, org_id: str) -> list[dict]: ...


class MockBilling:
    def __init__(self) -> None:
        self.contract_prices: dict[tuple[str, str], Decimal] = {}   # (organisation_id, sku) -> price per pricing unit

    def _list_price(self, sku: str) -> Price:
        if sku in MOCK_PRICES:
            unit, price, per = MOCK_PRICES[sku]
            return Price(sku, unit, price, per, CURRENCY, None)
        if sku.startswith("gpu."):
            gpu = sku.split(".")[1]
            return Price(sku, "GPU-hour", MOCK_GPU_HOUR.get(gpu, DEFAULT_GPU_HOUR), 3600, CURRENCY, None)
        return Price(sku, "unit", Decimal("0"), 1, CURRENCY, None)

    def price_for(self, org_id, sku):
        base = self._list_price(sku)
        override = self.contract_prices.get((org_id, sku))
        if override is None:
            return base
        return Price(sku, base.pricing_unit, override, base.units_per_pricing_unit, base.currency, org_id)

    def rated_lines(self, org_id, start, end):
        metering = get_metering()
        lines = metering.compute_usage(org_id, start, end).lines + metering.token_usage(org_id, start, end).lines
        out = []
        for line in lines:
            price = self.price_for(org_id, line.sku)
            qty = Decimal(str(line.quantity)) / price.units_per_pricing_unit
            out.append(RatedLine(line, qty, price, (qty * price.unit_price).quantize(Decimal("0.000001"))))
        return out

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
