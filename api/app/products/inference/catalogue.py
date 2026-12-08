"""Model catalogue gate (A1.6) and the serverless shared pool's published list (A1.8).

Licence and provenance per catalogue model. `revision` and `sha256` stay empty until the model is mirrored to the
private store and pinned: no hash is invented here. Licences are those published by the model owners; the approved
list (`config.INFERENCE_APPROVED_LICENCES`) is Legal's decision (SPEC.md 14).

The gate, in order:
1. A provenance record the project wrote for its own model (PUT /v1/inference/models/{id}/provenance).
2. A catalogue model: its catalogue entry below.
3. A fine-tuned or uploaded model with a base model: the base model's catalogue entry. An unknown base is refused.
4. An uploaded model with no base model and no record is the customer's own weights; the customer attests the
   licence when uploading, so it is allowed and reported as `customer_attested`.

Prices and rate limits below are placeholders for the mock, not Sharon AI prices.
"""
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ... import config, models
from .tables import ModelProvenance

# name -> provenance (the catalogue models of app/catalogue.py, plus the embedding and rerank models of the pool)
CATALOGUE_PROVENANCE = {
    "llama-3.1-8b-instruct": {"licence_id": "Llama 3.1 Community License", "source_repo": "meta-llama/Llama-3.1-8B-Instruct",
                              "card": {"parameters": "8B", "task": "chat", "languages": ["en", "de", "fr", "it", "pt", "hi", "es", "th"]}},
    "llama-3.3-70b-instruct": {"licence_id": "Llama 3.3 Community License", "source_repo": "meta-llama/Llama-3.3-70B-Instruct",
                               "card": {"parameters": "70B", "task": "chat"}},
    "qwen2.5-0.5b-instruct": {"licence_id": "Apache-2.0", "source_repo": "Qwen/Qwen2.5-0.5B-Instruct",
                              "card": {"parameters": "0.5B", "task": "chat"}},
    "qwen2.5-1.5b-instruct": {"licence_id": "Apache-2.0", "source_repo": "Qwen/Qwen2.5-1.5B-Instruct",
                              "card": {"parameters": "1.5B", "task": "chat"}},
    "qwen2.5-7b-instruct": {"licence_id": "Apache-2.0", "source_repo": "Qwen/Qwen2.5-7B-Instruct",
                            "card": {"parameters": "7B", "task": "chat"}},
    "mistral-7b-instruct-v0.3": {"licence_id": "Apache-2.0", "source_repo": "mistralai/Mistral-7B-Instruct-v0.3",
                                 "card": {"parameters": "7B", "task": "chat"}},
    "gpt-oss-20b": {"licence_id": "Apache-2.0", "source_repo": "openai/gpt-oss-20b",
                    "card": {"parameters": "21B (mixture of experts)", "task": "chat"}},
    "qwen2.5-vl-7b-instruct": {"licence_id": "Apache-2.0", "source_repo": "Qwen/Qwen2.5-VL-7B-Instruct",
                               "card": {"parameters": "8B", "task": "chat", "modalities": ["text", "image"]}},
    "bge-m3": {"licence_id": "MIT", "source_repo": "BAAI/bge-m3", "card": {"parameters": "568M", "task": "embedding"}},
    "bge-reranker-v2-m3": {"licence_id": "Apache-2.0", "source_repo": "BAAI/bge-reranker-v2-m3",
                           "card": {"parameters": "568M", "task": "rerank"}},
}

# The serverless shared pool (A1.8): published per-model rate limits per project, pool capacity (mock), and per-token
# prices in USD per million tokens. Cached input is priced at a quarter of input (A1.14).
SERVERLESS = {
    "llama-3.1-8b-instruct": {"type": "chat", "rpm": 600, "tpm": 200_000, "pool_tpm": 2_000_000,
                              "price_input": Decimal("0.10"), "price_output": Decimal("0.20")},
    "llama-3.3-70b-instruct": {"type": "chat", "rpm": 300, "tpm": 100_000, "pool_tpm": 1_000_000,
                               "price_input": Decimal("0.60"), "price_output": Decimal("0.80")},
    "qwen2.5-7b-instruct": {"type": "chat", "rpm": 600, "tpm": 200_000, "pool_tpm": 2_000_000,
                            "price_input": Decimal("0.10"), "price_output": Decimal("0.20")},
    "mistral-7b-instruct-v0.3": {"type": "chat", "rpm": 600, "tpm": 200_000, "pool_tpm": 2_000_000,
                                 "price_input": Decimal("0.10"), "price_output": Decimal("0.20")},
    "gpt-oss-20b": {"type": "chat", "rpm": 300, "tpm": 150_000, "pool_tpm": 1_500_000,
                    "price_input": Decimal("0.07"), "price_output": Decimal("0.30")},
    "bge-m3": {"type": "embedding", "rpm": 1200, "tpm": 500_000, "pool_tpm": 5_000_000, "dimensions": 1024,
               "price_input": Decimal("0.02"), "price_output": Decimal("0")},
    "bge-reranker-v2-m3": {"type": "rerank", "rpm": 1200, "tpm": 500_000, "pool_tpm": 5_000_000,
                           "price_input": Decimal("0.02"), "price_output": Decimal("0")},
}

# Price multipliers on the standard serverless rate (programme document 14.1: Priority about 1.5x, Background about
# a quarter, batch at half). Reserved throughput is priced per 1,000 tokens per minute per hour.
TIER_MULTIPLIER = {"standard": Decimal("1"), "priority": Decimal("1.5"), "background": Decimal("0.25")}
BATCH_MULTIPLIER = Decimal("0.5")
CACHED_FRACTION = Decimal("0.25")
RESERVED_PER_KTPM_HOUR = Decimal("0.05")


def approved_licence(licence_id: str | None) -> bool:
    return licence_id is not None and licence_id in config.INFERENCE_APPROVED_LICENCES


def catalogue_entry(name: str) -> dict:
    p = CATALOGUE_PROVENANCE[name]
    return {"name": name, "licence_id": p["licence_id"], "licence_approved": approved_licence(p["licence_id"]),
            "source_repo": p["source_repo"], "revision": None, "sha256": None, "mirrored": False,
            "model_card": p["card"], "serverless": serverless_entry(name) if name in SERVERLESS else None}


def serverless_entry(name: str) -> dict:
    s = SERVERLESS[name]
    return {"model": name, "type": s["type"],
            "rate_limits": {"requests_per_minute": s["rpm"], "tokens_per_minute": s["tpm"]},
            "prices_per_million_tokens": {
                "input": float(s["price_input"]), "cached_input": float(s["price_input"] * CACHED_FRACTION),
                "output": float(s["price_output"]),
                "priority_multiplier": float(TIER_MULTIPLIER["priority"]),
                "background_multiplier": float(TIER_MULTIPLIER["background"]),
                "batch_multiplier": float(BATCH_MULTIPLIER)},
            "reserved_throughput_per_1k_tpm_hour": float(RESERVED_PER_KTPM_HOUR)}


def published_serverless() -> dict[str, dict]:
    """What the gateway is configured with: approved models only (a model without an approved licence is not served)."""
    out = {}
    for name, s in SERVERLESS.items():
        if not approved_licence(CATALOGUE_PROVENANCE[name]["licence_id"]):
            continue
        out[name] = {"type": s["type"], "rpm": s["rpm"], "tpm": s["tpm"], "pool_tpm": s["pool_tpm"],
                     "price_output": float(s["price_output"]), "dimensions": s.get("dimensions", 1024)}
    return out


def _by_repo(repo: str) -> str | None:
    return next((n for n, p in CATALOGUE_PROVENANCE.items() if p["source_repo"] == repo), None)


def licence_status(db: Session, model: models.Model) -> dict:
    """{"approved", "licence_id", "basis"} for a model, following the order in the module docstring."""
    if model.organisation_id is not None:
        rec = db.scalar(select(ModelProvenance).where(ModelProvenance.model_id == model.id,
                                                      ModelProvenance.organisation_id == model.organisation_id))
        if rec is not None:
            return {"approved": approved_licence(rec.licence_id), "licence_id": rec.licence_id, "basis": "provenance_record"}
    if model.source == "catalogue":
        p = CATALOGUE_PROVENANCE.get(model.name)
        licence = p["licence_id"] if p else model.license
        return {"approved": approved_licence(licence), "licence_id": licence, "basis": "catalogue"}
    if model.base_model:
        name = _by_repo(model.base_model)
        if name is None:
            return {"approved": False, "licence_id": None, "basis": "unknown_base_model"}
        licence = CATALOGUE_PROVENANCE[name]["licence_id"]
        return {"approved": approved_licence(licence), "licence_id": licence, "basis": f"base_model:{name}"}
    return {"approved": True, "licence_id": None, "basis": "customer_attested"}


def check_deployable(db: Session, model: models.Model) -> None:
    """Raises LifecycleError when the model may not be deployed or served (A1.6)."""
    from ...services.lifecycle import LifecycleError
    st = licence_status(db, model)
    if not st["approved"]:
        why = "an unknown base model" if st["basis"] == "unknown_base_model" else f"licence {st['licence_id']!r}"
        raise LifecycleError(409, "licence_not_approved", f"{model.name} has {why}, which is not on the approved list")
