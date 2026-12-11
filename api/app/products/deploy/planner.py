"""Sizing and pricing for the four deployment tiers (docs/REDESIGN.md section 3).

The numbers are planning estimates, stated as such in every plan: weights need `params x bytes-per-parameter`, plus a
quarter again for the KV cache and activations; decode throughput falls with active parameters and rises with tensor
parallelism and newer GPUs. Prices come from the BillingAdapter's rate card, never from this module.
"""
import math
from decimal import Decimal

from ...adapters.billing import CURRENCY, get_billing

# GB per GPU: H100 SXM 80, H200 141 (NVIDIA product briefs); B200 180 as exposed in HGX/DGX B200 (DGX B200 datasheet:
# 1,440 GB across 8 GPUs). The optimiser (app/products/optimiser/sizing.py) and telemetry.GPU_SPECS use the same figures.
GPU_MEMORY_GB = {"H100": 80, "H200": 141, "B200": 180}
GPU_SPEED = {"H100": 1.0, "H200": 1.3, "B200": 2.2}          # relative decode throughput per GPU
BYTES = {"bf16": 2.0, "fp8": 1.0, "nvfp4": 0.5, "mxfp4": 0.55}   # mxfp4: gpt-oss ships its experts in MXFP4
TP_SIZES = (1, 2, 4, 8)
GPUS_PER_NODE = 8
# Multi-node replicas (dedicated tier): a LeaderWorkerSet of up to this many 8-GPU nodes, tensor parallel 8 inside each
# node and pipeline parallel across them (deploy/charts/vllm-endpoint `multiNode`). Beyond it the plan is refused.
MAX_NODES = 4
HOURS_PER_MONTH = 730
TIERS = ("serverless", "dedicated", "shared", "bare_metal")
LLM_TASKS = {"chat", "reasoning", "vision"}


def tensor_parallel(params_b: float, gpu: str, precision: str) -> int | None:
    need = params_b * BYTES[precision] * 1.25 + 4
    for tp in TP_SIZES:
        if need <= GPU_MEMORY_GB[gpu] * tp * 0.9:
            return tp
    return None


def nodes_needed(params_b: float, gpu: str, precision: str) -> int:
    """Whole 8-GPU nodes one replica needs when it does not fit one node (same memory rule as tensor_parallel)."""
    need = params_b * BYTES[precision] * 1.25 + 4
    return math.ceil(need / (GPU_MEMORY_GB[gpu] * GPUS_PER_NODE * 0.9))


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


SPECULATIVE_METHODS = ("ngram", "eagle3", "mtp")


def speculative_note(spec: dict) -> str:
    how = {"ngram": "n-gram lookup in the prompt (no draft model)", "eagle3": f"an EAGLE-3 draft head ({spec.get('draft_model')})",
           "mtp": "the model's own multi-token-prediction layers"}[spec["method"]]
    return (f"Speculative decoding: {how}, {spec['num_speculative_tokens']} tokens proposed per step. It lowers time per output "
            "token when drafts are accepted and costs some throughput when they are not; the GPU count and price do not "
            "change. Measure the acceptance rate (vllm:spec_decode_* metrics) before go-live.")


def plan(*, source: dict, tier: str, load: dict, org_id: str, gpu_type: str | None, precision: str | None,
         speculative: dict | None = None, engine_settings: dict | None = None) -> dict:
    """source: {kind, id, name, params_b, active_params_b, task, serverless_name}. speculative: {method,
    num_speculative_tokens, draft_model} for a dedicated vLLM deployment (chart engine.speculative)."""
    if speculative and (tier != "dedicated" or source.get("engine", "vllm") != "vllm"):
        raise ValueError("Speculative decoding is offered on the dedicated tier with vLLM only")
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
        return {"tier": tier, "engine": "pool", "gpu_type": None, "gpu_count": 0, "tensor_parallel": 0, "pipeline_parallel": 0,
                "nodes_per_replica": 0, "gpus_per_replica": 0, "replicas": 0, "precision": None, "monthly_cost": str(cost.quantize(Decimal("0.01"))), "currency": CURRENCY,
                "price_basis": f"{s['price_input']} input / {s['price_output']} output per million tokens",
                "throughput_tokens_per_second": None, "notes": notes}
    gpu = gpu_type or "H200"
    prec = precision or default_precision(params, gpu, source.get("native_precision"))
    tp, nodes = tensor_parallel(params, gpu, prec), 1
    # Dedicated vLLM: a model larger than one node keeps the chosen GPU and precision and spans nodes (multi-node mode).
    multi = tier == "dedicated" and source.get("engine", "vllm") == "vllm"
    if tp is None and multi and nodes_needed(params, gpu, prec) <= MAX_NODES:
        tp, nodes = GPUS_PER_NODE, nodes_needed(params, gpu, prec)
    if tp is None:
        for g in ("H200", "B200"):
            tp = tensor_parallel(params, g, "fp8")
            if tp is None and multi and nodes_needed(params, g, "fp8") <= MAX_NODES:
                tp, nodes = GPUS_PER_NODE, nodes_needed(params, g, "fp8")
            if tp:
                gpu, prec = g, "fp8"
                notes.append(f"The model does not fit {gpu_type or 'the chosen GPU'} at {precision or 'the default precision'}; "
                             f"planned on {g} at FP8 instead.")
                break
    if tp is None:
        if multi:
            raise ValueError(f"The model needs more than {MAX_NODES} nodes of {GPUS_PER_NODE} GPUs per replica, the multi-node limit")
        raise ValueError(f"The model needs more than {GPUS_PER_NODE} GPUs per replica; the dedicated tier serves it across "
                         f"up to {MAX_NODES} nodes")
    if nodes > 1:
        notes.append(f"Too large for one {GPUS_PER_NODE}-GPU {gpu} node at {prec.upper()}: each replica is a LeaderWorkerSet "
                     f"of {nodes} nodes, tensor parallel {tp} inside each node and pipeline parallel {nodes} across them "
                     "(vLLM multi-node serving).")
    per_replica = replica_tokens_per_second(active, gpu, tp)
    if tier == "shared":
        per_replica *= 1.3
        notes.append("llm-d routes by prefix-cache and load, which typically lifts throughput by about a third on chat "
                     "traffic with shared system prompts.")
    need = rpm * (o_tok + 0.1 * p_tok) / 60.0
    replicas = max(1, math.ceil(need / per_replica))
    gpus = replicas * tp * nodes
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
    layout = f"tensor parallel {tp}" + (f" x pipeline parallel {nodes}" if nodes > 1 else "")
    notes.append(f"Weights at {prec.upper()}: about {params * BYTES[prec]:.0f} GB, so {layout} on {gpu} "
                 f"({GPU_MEMORY_GB[gpu]} GB each). Estimate: confirm with the engine's profile list before go-live.")
    # KV-cache budget and concurrency (optimiser sizing, the vLLM v0.35.0 formula at the fraction and KV dtype the chart
    # renders). Additive: the GPU count above still comes from the memory rule in tensor_parallel.
    from ..optimiser.sizing import plan_kv
    if engine_settings and (tier not in ("dedicated", "shared") or source.get("engine", "vllm") != "vllm"):
        raise ValueError("Engine settings apply to dedicated and shared vLLM deployments only")
    engine_settings = {k: v for k, v in (engine_settings or {}).items() if v is not None}
    kv_plan = plan_kv(source, gpu=gpu, precision=prec, tp=tp, pp=nodes, load=load,
                      kv_dtype=engine_settings.get("kv_cache_dtype"))
    if kv_plan.get("available"):
        notes.append(f"KV cache: about {kv_plan['kv_budget_gb']:.0f} GB per replica at {kv_plan['kv_cache_dtype'].upper()}, "
                     f"{kv_plan['tokens_held']:,} tokens, about {kv_plan['max_concurrent']:,} sequences of "
                     f"{kv_plan['avg_context']:,} tokens at once.")
    out_spec = None
    if speculative:
        out_spec = {"method": speculative["method"], "num_speculative_tokens": speculative.get("num_speculative_tokens") or 3,
                    "draft_model": speculative.get("draft_model") if speculative["method"] != "ngram" else None}
        notes.append(speculative_note(out_spec))
    return {"tier": tier, "engine": source.get("engine", "vllm"), "gpu_type": gpu, "gpu_count": gpus, "tensor_parallel": tp,
            **({"speculative": out_spec} if out_spec else {}), "kv": kv_plan,
            **({"engine_settings": engine_settings} if engine_settings else {}),
            "pipeline_parallel": nodes, "nodes_per_replica": nodes, "gpus_per_replica": tp * nodes, "replicas": replicas, "precision": prec, "monthly_cost": str(Decimal(cost).quantize(Decimal("0.01"))),
            "currency": price.currency, "price_basis": basis, "throughput_tokens_per_second": round(per_replica * replicas),
            "notes": notes}
