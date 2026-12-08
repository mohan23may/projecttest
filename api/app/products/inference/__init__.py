"""Project A, part 1: inference products (programme document section 7 and 14.3).

Work packages: A1.3 gateway policy, A1.5 token metering and reconciliation, A1.6 catalogue licence gate, A1.7
dedicated endpoints (the existing endpoints router plus the licence gate), A1.8 serverless, A1.9 batch, A1.14 prompt
caching, A1.17 service tiers, A1.18 reserved throughput, A1.19 model routing, A1.20 API breadth, A1.21 multi-LoRA
serving, A1.22 onboarding pipeline.

- `dataplane.py`: API-key routes under `/v1/inference` (OpenAI and Anthropic formats, embeddings, rerank, files,
  batches). Enforcement and metering happen in the gateway adapter (`adapters/gateway_dataplane.py`).
- `control.py`: console routes (policies, catalogue, serverless sign-up, reservations, routes, adapters, onboarding,
  cache statistics, reconciliation).
- `usage.py`: the token and reservation usage sources registered with the mock metering system, and the SKUs added to
  the mock billing platform's rate card.
"""
from . import batch, control, dataplane, onboarding, tables  # noqa: F401  (tables registers its models with Base)

RESOURCE_NAMES = [(tables.Reservation, "reserved_throughput"), (tables.LoraAdapter, "lora_adapter"),
                  (tables.BatchJob, "batch_job")]

routers = [dataplane.router, control.router, control.internal]


def reset() -> None:
    batch.reset()
    onboarding.reset()


def register_usage() -> None:
    from ...adapters.metering import register_compute_source, register_token_source
    from . import usage
    register_token_source(usage.token_source)
    register_compute_source(usage.reservation_source)
    usage.register_prices()
