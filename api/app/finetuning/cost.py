"""Cost estimate for a fine-tune, priced by the BillingAdapter's rate card (the console never invents a price).

GPU time is priced at the organisation's `gpu.<type>.training` price (contract price if it has one, else list). A
distillation also pays for the teacher's tokens at the `serverless.input_tokens` and `serverless.output_tokens`
prices. The per-million-training-tokens figure is the GPU amount divided by the tokens the trainer processes, so it
can be compared with providers that price fine-tuning per token. Actual GPU-seconds are reported by the training
system to the MeteringAdapter and rated by the billing platform like any other usage.
"""
from decimal import Decimal, ROUND_HALF_UP

from ..adapters.billing import BillingAdapter


def _money(x: Decimal) -> float:
    return float(x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def estimate(billing: BillingAdapter, org_id: str, gpu_type: str, gpu_hours: float, training_tokens: int,
             teacher_tokens: tuple[int, int] | None = None) -> dict:
    sku = f"gpu.{gpu_type}.training"
    price = billing.price_for(org_id, sku)
    gpu_seconds = Decimal(str(gpu_hours)) * 3600
    gpu_amount = gpu_seconds / price.units_per_pricing_unit * price.unit_price
    lines = [{"sku": sku, "quantity": round(gpu_hours, 2), "pricing_unit": price.pricing_unit,
              "unit_price": float(price.unit_price), "amount": _money(gpu_amount), "contract": price.organisation_id is not None}]
    total = gpu_amount
    if teacher_tokens:
        for meter, qty in zip(("input_tokens", "output_tokens"), teacher_tokens):
            p = billing.price_for(org_id, f"serverless.{meter}")
            amount = Decimal(qty) / p.units_per_pricing_unit * p.unit_price
            total += amount
            lines.append({"sku": p.sku, "quantity": qty, "pricing_unit": p.pricing_unit, "unit_price": float(p.unit_price),
                          "amount": _money(amount), "contract": p.organisation_id is not None})
    per_million = gpu_amount / (Decimal(training_tokens) / 1_000_000) if training_tokens else Decimal(0)
    return {"currency": price.currency, "gpu_hours": round(gpu_hours, 2), "training_tokens": training_tokens,
            "lines": lines, "total": _money(total), "per_million_training_tokens": float(per_million.quantize(Decimal("0.0001"))),
            "source": "billing rate card"}


def actual(billing: BillingAdapter, org_id: str, gpu_type: str, gpu_seconds: int) -> dict:
    """GPU time used so far, priced the same way (the invoice comes from the billing platform's rating)."""
    price = billing.price_for(org_id, f"gpu.{gpu_type}.training")
    return {"currency": price.currency, "gpu_hours": round(gpu_seconds / 3600, 2),
            "amount": _money(Decimal(gpu_seconds) / price.units_per_pricing_unit * price.unit_price)}
