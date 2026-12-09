"""The reservation rule, shared by the assistant's capacity options (assistant/planner.py) and the capacity forecast
(forecast.py), so both recommend a reservation on the same test (docs/FORECAST.md, docs/ASSISTANT.md).

    Reserve when the use you expect would cost more on demand than the reservation commits you to.

A reservation of G GPUs for M months holds G x 730 h x M GPU-hours and commits you to all of them at the reserved
rate. On demand you pay the on-demand rate for the hours you expect to use, up to what the reservation would hold.
Both rates come from the BillingAdapter's rate card; nothing here invents a price.
"""
from decimal import ROUND_HALF_UP, Decimal

HOURS_PER_MONTH = 730
RULE = "Rule: reserve when the use you expect would cost more on demand than the reservation commits you to; otherwise stay on demand."
RESERVED_PRODUCTS = ("gpu_instance", "vm_instance")
ON_DEMAND_PRODUCTS = ("managed_kubernetes", "gpu_instance")


def sku_of(catalogue: dict | None, *, pricing: str, gpu: str, products: tuple[str, ...]) -> dict | None:
    """The first active catalogue SKU for a GPU type, pricing model and product family (the SKU the rate is read for)."""
    if not catalogue:
        return None
    return next((s for s in catalogue["skus"] if s["pricing"] == pricing and s.get("gpu_type") == gpu and s["product"] in products
                 and s["status"] == "active"), None)


def reserved_sku(catalogue: dict | None, gpu: str) -> dict | None:
    return sku_of(catalogue, pricing="reserved", gpu=gpu, products=RESERVED_PRODUCTS)


def on_demand_sku(catalogue: dict | None, gpu: str) -> dict | None:
    return sku_of(catalogue, pricing="on_demand", gpu=gpu, products=ON_DEMAND_PRODUCTS)


def decide(gpus: int, months: int, expected_gpu_hours: int, reserved_rate, on_demand_rate) -> dict:
    """The rule's numbers for one reservation: GPU-hours held, the committed cost, the on-demand cost of the expected
    use (capped at what the reservation holds), whether reserving costs less, and the break-even GPU-hours."""
    r_res, r_on = Decimal(str(reserved_rate)), Decimal(str(on_demand_rate))
    held = gpus * HOURS_PER_MONTH * months
    committed = r_res * held
    on_demand = r_on * min(expected_gpu_hours, held)
    return {"held_hours": held, "committed": committed, "on_demand": on_demand, "reserve_cheaper": committed < on_demand,
            "breakeven_hours": int((Decimal(held) * r_res / r_on).quantize(Decimal(1), ROUND_HALF_UP)),
            "rate_share": r_res / r_on}
