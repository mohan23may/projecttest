"""Sizing and pricing for the four deployment tiers (docs/REDESIGN.md section 3).

The numbers are planning estimates, stated as such in every plan: weights need `params x bytes-per-parameter`, plus a
quarter again for the KV cache and activations; decode throughput falls with active parameters and rises with tensor
parallelism and newer GPUs. Prices come from the BillingAdapter's rate card, never from this module.
"""
import math
from decimal import Decimal

from ...adapters.billing import CURRENCY, get_billing

GPU_MEMORY_GB = {"H100": 80, "H200": 141, "B200": 180}
GPU_SPEED = {"H100": 1.0, "H200": 1.3, "B200": 2.2}          # relative decode throughput per GPU
BYTES = {"bf16": 2.0, "fp8": 1.0, "nvfp4": 0.5, "mxfp4": 0.55}   # mxfp4: gpt-oss ships its experts in MXFP4
TP_SIZES = (1, 2, 4, 8)
HOURS_PER_MONTH = 730
TIERS = ("serverless", "dedicated", "shared", "bare_metal")
LLM_TASKS = {"chat", "reasoning", "vision"}


def tensor_parallel(params_b: float, gpu: str, precision: str) -> int | None:
    need = params_b * BYTES[precision] * 1.25 + 4
    for tp in TP_SIZES:
        if need <= GPU_MEMORY_GB[gpu] * tp * 0.9:
            return tp
    return None


def gpu_options(params_b: float, task: str, native: str | None = None) -> list[dict]:
    """Every GPU and precision the model fits, fewest GPUs first."""
    out = []
    for gpu in GPU_MEMORY_GB:
        for precision in ((native,) if native else ("bf16", "fp8") + (("nvfp4",) if gpu == "B200" else ())):
            tp = tensor_parallel(params_b, gpu, precision)
            if tp:
                out.append({"gpu_type": gpu, "count": tp, "precision": precision,
                            "engine": "vllm" if task in LLM_TASKS else "nim"})
    order = {g: i for i, g in enumerate(GPU_MEMORY_GB)}
    return sorted(out, key=lambda o: (o["count"], order[o["gpu_type"]], BYTES[o["precision"]] * -1))


def tiers_for(model_name: str, task: str) -> list[str]:
    from ..inference.catalogue import SERVERLESS
    tiers = ["serverless"] if model_name in SERVERLESS else []
    tiers.append("dedicated")
    if task in LLM_TASKS:
        tiers.append("shared")
    tiers.append("bare_metal")
    return tiers


def default_precision(params_b: float, gpu: str, native: str | None = None) -> str:
    return native or ("fp8" if params_b >= 30 else "bf16")


def replica_tokens_per_second(active_b: float, gpu: str, tp: int) -> float:
    """Output tokens per second one replica sustains under load (planning estimate)."""
    return 2500.0 * (8.0 / max(active_b, 0.5)) ** 0.8 * GPU_SPEED[gpu] * (0.8 * tp if tp > 1 else 1.0)


def plan(*, source: dict, tier: str, load: dict, org_id: str, gpu_type: str | None, precision: str | None) -> dict:
    """source: {kind, id, name, params_b, active_params_b, task, serverless_name}."""
    billing = get_billing()
    params, active, task = source["params_b"], source.get("active_params_b") or source["params_b"], source["task"]
    rpm, p_tok, o_tok = load.get("requests_per_minute", 60), load.get("prompt_tokens", 500), load.get("output_tokens", 200)
    notes: list[str] = []
    if tier == "serverless":
        name = source.get("serverless_name")
        from ..inference.catalogue import SERVERLESS
        s = SERVERLESS[name]
        month_requests = rpm * 60 * HOURS_PER_MONTH
        cost = (Decimal(month_requests * p_tok) * s["price_input"] + Decimal(month_requests * o_tok) * s["price_output"]) / Decimal(1_000_000)
        if rpm > s["rpm"]:
            notes.append(f"{rpm} requests a minute is above the published limit of {s['rpm']}: reserve throughput or go dedicated.")
        notes.append("Billed per token on a shared pool run by the platform; nothing to size.")
        return {"tier": tier, "engine": "pool", "gpu_type": None, "gpu_count": 0, "tensor_parallel": 0, "replicas": 0,
                "precision": None, "monthly_cost": str(cost.quantize(Decimal("0.01"))), "currency": CURRENCY,
                "price_basis": f"{s['price_input']} input / {s['price_output']} output per million tokens",
                "throughput_tokens_per_second": None, "notes": notes}
    gpu = gpu_type or "H200"
    prec = precision or default_precision(params, gpu, source.get("native_precision"))
    tp = tensor_parallel(params, gpu, prec)
    if tp is None:
        for g in ("H200", "B200"):
            tp = tensor_parallel(params, g, "fp8")
            if tp:
                gpu, prec = g, "fp8"
                notes.append(f"The model does not fit {gpu_type or 'the chosen GPU'} at {precision or 'the default precision'}; "
                             f"planned on {g} at FP8 instead.")
                break
    if tp is None:
        raise ValueError("The model needs more than 8 GPUs per replica; use multi-node serving on bare metal")
    per_replica = replica_tokens_per_second(active, gpu, tp)
    if tier == "shared":
        per_replica *= 1.3
        notes.append("llm-d routes by prefix-cache and load, which typically lifts throughput by about a third on chat "
                     "traffic with shared system prompts.")
    need = rpm * (o_tok + 0.1 * p_tok) / 60.0
    replicas = max(1, math.ceil(need / per_replica))
    gpus = replicas * tp
    if tier == "bare_metal":
        nodes = math.ceil(gpus / 8)
        price = billing.price_for(org_id, f"node.{gpu}.bare_metal")
        cost = price.unit_price * nodes * HOURS_PER_MONTH
        notes.append(f"{nodes} whole {gpu} server{'s' if nodes > 1 else ''} (8 GPUs each); you run the serving stack with the "
                     "manifests below.")
        basis = f"{price.unit_price} per node-hour"
    else:
        price = billing.price_for(org_id, f"gpu.{gpu}.serving")
        cost = price.unit_price * gpus * HOURS_PER_MONTH
        basis = f"{price.unit_price} per GPU-hour"
    if tier == "dedicated":
        notes.append("Single tenant: the replicas serve only this project. vLLM with --enable-lora serves your adapters on the same GPUs.")
    notes.append(f"Weights at {prec.upper()}: about {params * BYTES[prec]:.0f} GB, so tensor parallel {tp} on {gpu} "
                 f"({GPU_MEMORY_GB[gpu]} GB each). Estimate: confirm with the engine's profile list before go-live.")
    return {"tier": tier, "engine": source.get("engine", "vllm"), "gpu_type": gpu, "gpu_count": gpus, "tensor_parallel": tp,
            "replicas": replicas, "precision": prec, "monthly_cost": str(Decimal(cost).quantize(Decimal("0.01"))),
            "currency": price.currency, "price_basis": basis, "throughput_tokens_per_second": round(per_replica * replicas),
            "notes": notes}
