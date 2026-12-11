"""Memory sizing: weights, the KV-cache budget, tokens held and concurrent sequences, per GPU type and tensor parallel.

    weights_gb      = parameters x bytes per parameter (MoE: total parameters, every expert is resident)
    per-GPU budget  = HBM x gpu_memory_utilization - weights / (tp x pp) - ACTIVATION_RESERVE_GB
    kv_budget_gb    = per-GPU budget x tp x pp
    tokens_held     = per-GPU budget / KV bytes per token per rank (past any sliding window)
    max_concurrent  = per-GPU budget / KV bytes of one sequence of the average context (kv.kv_bytes_for_sequence)

This mirrors how vLLM v0.35.0 sizes its cache: available KV memory = requested memory (gpu_memory_utilization x total)
minus the non-KV memory it profiles at start (weights, peak activations, CUDA graphs) (vllm/v1/worker/gpu_worker.py
837-849). The fraction is the one the chart renders (manifests.gpu_memory_utilization) and the KV dtype the one it
renders (manifests.KV_CACHE_DTYPE) unless the caller passes others. Speed is not memory: MoE throughput follows the
active parameters (planner.replica_tokens_per_second), labelled an estimate until a GuideLLM run on the hardware.

GB here is 10^9 bytes, as GPU memory is specified; the driver reports a little less usable memory than the label.
"""
import math

from ..deploy import manifests, planner
from . import kv

# Board memory per GPU (GB), shared with the planner (planner.GPU_MEMORY_GB). H100 SXM 80 GB and H200 141 GB: NVIDIA
# H100 / H200 product briefs. B200: 180 GB per GPU as NVIDIA sells it in HGX/DGX B200 (DGX B200 datasheet: 1,440 GB of
# GPU memory across 8 GPUs); the 192 GB sometimes quoted is the full package, not what these systems expose.
GPU_MEMORY_GB = planner.GPU_MEMORY_GB
GPUS = tuple(GPU_MEMORY_GB)
TP_SIZES = planner.TP_SIZES

# Platform assumption, not an engine value: memory per GPU for peak activations, CUDA graphs and the non-torch runtime
# that vLLM profiles at start-up and keeps out of the KV cache. 4 GB per GPU is the planning figure until a profile run
# on the hardware replaces it (the engine logs the exact KV memory it got).
ACTIVATION_RESERVE_GB = 4.0

# Bytes per parameter by precision. bf16/fp8/nvfp4/mxfp4 are the planner's (planner.BYTES). w4a16: 4-bit weights plus
# one 16-bit scale per group of 128 (compressed-tensors W4A16 preset: group strategy, group_size 128). w8a8_int8: 8-bit
# weights with per-channel scales (W8A8 preset), about one byte.
BYTES = {**planner.BYTES, "w4a16": 0.5 + 2 / 128, "w8a8_int8": 1.0}
PRECISIONS = tuple(BYTES)
# GPUs with FP8 Tensor Cores (Hopper, Blackwell) and with FP4 (Blackwell).
FP8_GPUS = {"H100", "H200", "B200"}
FP4_GPUS = {"B200"}


def size(arch: dict, *, gpu: str, precision: str, tp: int, avg_context: int, pp: int = 1, kv_dtype: str | None = None,
         mem_fraction: float | None = None, params_b: float | None = None, engine: str = "vllm") -> dict:
    """One replica's memory at this GPU, precision and parallel layout."""
    kv_dtype = kv_dtype or manifests.KV_CACHE_DTYPE
    frac = mem_fraction if mem_fraction is not None else manifests.gpu_memory_utilization(tp * pp)
    params = params_b if params_b is not None else arch["params_total_b"]
    gpus = tp * pp
    weights_gb = params * BYTES[precision]
    per_gpu = GPU_MEMORY_GB[gpu] * frac - weights_gb / gpus - ACTIVATION_RESERVE_GB
    out = {"gpu": gpu, "precision": precision, "tp": tp, "pp": pp, "gpus": gpus, "hbm_gb_per_gpu": GPU_MEMORY_GB[gpu],
           "gpu_memory_utilization": frac, "activation_reserve_gb_per_gpu": ACTIVATION_RESERVE_GB,
           "weights_gb": round(weights_gb, 2), "kv_cache_dtype": kv_dtype, "avg_context": avg_context,
           "kv_budget_gb": round(max(per_gpu, 0.0) * gpus, 2), "tokens_held": None, "max_concurrent": None,
           "kv_bytes_per_token": None, "fits": per_gpu > 0, "reason": None}
    if per_gpu <= 0:
        out["reason"] = (f"Weights ({weights_gb:.1f} GB at {precision}) and the {ACTIVATION_RESERVE_GB:g} GB per-GPU reserve "
                         f"exceed {frac:g} of {gpus} x {GPU_MEMORY_GB[gpu]} GB")
        return out
    if kv.encoder_only(arch):
        out["reason"] = "Encoder-only model: no KV cache; concurrency is bounded by the batch settings, not memory."
        return out
    per_token = kv.marginal_bytes_per_token(arch, tp, kv_dtype, engine, pp)
    seq = kv.kv_bytes_for_sequence(arch, avg_context, tp, kv_dtype, engine, pp)
    budget = per_gpu * 1e9
    out |= {"kv_bytes_per_token": kv.kv_bytes_per_token(arch, tp, kv_dtype, engine, pp),
            "tokens_held": math.floor(budget / per_token), "max_concurrent": math.floor(budget / seq)}
    if out["max_concurrent"] < 1:
        out["fits"], out["reason"] = False, f"The KV budget holds no sequence of {avg_context} tokens"
    return out


def tp_order(arch: dict) -> list[int]:
    """Tensor-parallel sizes to try, smallest first, preferring TP <= KV heads (beyond it vLLM replicates heads and
    the KV cost per GPU stops falling)."""
    if kv.encoder_only(arch) or kv.is_mla(arch) or not arch.get("kv_heads"):
        return list(TP_SIZES)
    return [t for t in TP_SIZES if t <= arch["kv_heads"]] + [t for t in TP_SIZES if t > arch["kv_heads"]]


def choose(arch: dict, *, gpu: str, precision: str, avg_context: int, target_concurrency: int, kv_dtype: str | None = None,
           params_b: float | None = None) -> dict | None:
    """The smallest tensor parallel in (1, 2, 4, 8), TP <= KV heads first, whose replica holds the target concurrency;
    failing that, the smallest that holds at least one sequence (more replicas then carry the rest). None if none fits."""
    sized = [size(arch, gpu=gpu, precision=precision, tp=t, avg_context=avg_context, kv_dtype=kv_dtype, params_b=params_b)
             for t in tp_order(arch)]
    fitting = [s for s in sized if s["fits"]]
    for s in fitting:
        if s["max_concurrent"] is None or s["max_concurrent"] >= target_concurrency:
            return s
    return fitting[0] if fitting else None


def expected_concurrency(rpm: float, output_tokens: int, ttft_ms: float, itl_ms: float) -> float:
    """Little's law: requests in flight = arrival rate x time in the system, with the time at the latency objective
    (TTFT + output tokens x inter-token latency). Planning estimate."""
    return rpm / 60.0 * (ttft_ms + output_tokens * itl_ms) / 1000.0


def replicas(*, arch: dict, sized: dict, gpu: str, rpm: float, prompt_tokens: int, output_tokens: int,
             concurrency: float, max_num_seqs: int) -> dict:
    """Replicas for throughput (the planner's model, an estimate until a GuideLLM run) and for concurrency (what the
    KV budget and max_num_seqs let one replica hold): the larger wins."""
    active = arch.get("params_active_b") or arch["params_total_b"]
    per_replica = planner.replica_tokens_per_second(active, gpu, sized["tp"])
    need = rpm * (output_tokens + 0.1 * prompt_tokens) / 60.0
    by_tput = max(1, math.ceil(need / per_replica))
    hold = min(sized["max_concurrent"] or max_num_seqs, max_num_seqs)
    by_conc = max(1, math.ceil(concurrency / max(hold, 1)))
    n = max(by_tput, by_conc)
    return {"replicas": n, "by_throughput": by_tput, "by_concurrency": by_conc,
            "throughput_tokens_per_second": round(per_replica * n), "per_replica_tokens_per_second": round(per_replica),
            "throughput_basis": "estimate until GuideLLM run (planner.replica_tokens_per_second: active parameters, "
                                "GPU type and tensor parallel)"}


def plan_kv(source: dict, *, gpu: str, precision: str, tp: int, pp: int, load: dict, kv_dtype: str | None = None) -> dict:
    """The KV budget and concurrency of a deploy plan (additive fields on POST /v1/deployments/plan)."""
    from . import facts
    if source.get("engine", "vllm") != "vllm":
        return {"available": False, "reason": "NIM containers size their own KV cache"}
    arch = facts.model_arch(source.get("library_model") or source.get("id") or "") or facts.model_arch(source.get("name") or "")
    if arch is None and source.get("name"):
        arch = facts.model_arch(source["name"].rsplit("-v", 1)[0])
    if arch is None or not kv.known(arch):
        return {"available": False, "reason": "The model's attention shape is not in the optimiser's facts (models.json)"}
    ctx = int(load.get("prompt_tokens", 500)) + int(load.get("output_tokens", 200))
    if kv_dtype is not None and kv_dtype != "auto" and kv_dtype not in kv.DTYPE_BYTES:
        return {"available": False, "reason": f"KV cache dtype {kv_dtype} is not modelled by the optimiser"}
    s = size(arch, gpu=gpu, precision=precision if precision in BYTES else "bf16", tp=tp, pp=pp, avg_context=ctx,
             params_b=source.get("params_b"), kv_dtype=kv_dtype)
    return {"available": True, "model": arch["id"], "gpu_memory_utilization": s["gpu_memory_utilization"],
            "kv_cache_dtype": s["kv_cache_dtype"], "kv_budget_gb": s["kv_budget_gb"], "kv_bytes_per_token": s["kv_bytes_per_token"],
            "tokens_held": s["tokens_held"], "max_concurrent": s["max_concurrent"], "avg_context": ctx,
            "basis": "kv.py (vLLM v0.35.0 KV formula) x the chart's gpu_memory_utilization and KV dtype; "
                     f"{ACTIVATION_RESERVE_GB:g} GB per GPU activation reserve is a platform assumption"}
