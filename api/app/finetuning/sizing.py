"""GPU sizing and run-time estimate for a fine-tune: parameters x method x precision -> memory -> GPUs -> GPU-hours.

Memory per GPU (GB, 1e9 bytes), training in bf16 with AdamW and gradient checkpointing:

- full: 16 bytes per parameter (2 weights + 2 gradients + 12 fp32 master weights and two Adam moments), sharded over
  all GPUs with DeepSpeed ZeRO-3; DPO adds a frozen bf16 reference model (2 bytes per parameter).
- LoRA: 2 bytes per parameter for the frozen bf16 base (also sharded with ZeRO-3 when it does not fit on one GPU).
- QLoRA: 0.55 bytes per parameter (4-bit NF4 weights plus quantisation constants, double quantisation).
- RFT (GRPO) adds a colocated vLLM rollout engine: another bf16 copy of the weights and a KV-cache budget.
- Activations: checkpointed layer inputs (micro-batch x sequence x hidden x layers x 2 bytes) plus the logits
  (micro-batch x sequence x vocabulary x 4 bytes). Vision models add 15 percent for the vision tower.

A GPU is planned at 85 percent of its memory. GPUs per node are 1, 2, 4 or 8; past 8, whole 8-GPU nodes (numNodes).

Throughput: 6 x parameters FLOPs per trained token for full fine-tuning and 4 x for LoRA (no weight gradients), at a
model FLOPs utilisation of 35 percent of dense bf16 peak; QLoRA is 30 percent slower (dequantisation), DPO runs a
chosen and a rejected sequence plus a reference forward pass, and RFT generates `num_generations` completions per
prompt (generation is about 3 x slower per token than training). These are planning figures, not a guarantee.
"""
import math

from ..adapters.telemetry import GPU_SPECS
from .methods import BaseSpec

GPU_MEMORY_GB = {"H100": 80, "H200": 141, "B200": 180}
GPU_BF16_TFLOPS = {g: GPU_SPECS[g]["bf16_dense_tflops"] for g in GPU_MEMORY_GB}   # dense bf16 peak: one catalogue
USABLE = 0.85
MFU = 0.35
MAX_GPUS_PER_NODE = 8
MAX_NODES = 8
STARTUP_HOURS = 1 / 6        # image pull, weights download and load, per GPU


class SizingError(ValueError):
    pass


def memory_gb(spec: BaseSpec, objective: str, method: str, hp: dict) -> dict:
    p = spec.params_b
    weights = {"full": 16.0, "lora": 2.0, "qlora": 0.55}[method] * p
    if objective == "dpo" and method == "full":
        weights += 2.0 * p
    lora = 0.0
    if method in ("lora", "qlora"):
        modules = 7 if hp.get("target_modules", ["all"]) == ["all"] else len(hp["target_modules"])
        lora_params = 2 * hp.get("lora_rank", 16) * spec.hidden * spec.layers * modules / 1e9   # billions
        lora = lora_params * 16                                                                  # trained like full weights
    rollout = 0.0
    if objective == "rft":
        rollout = 2.0 * p + 0.2 * GPU_MEMORY_GB["H100"]
    micro = 1 if objective in ("dpo", "rft") else 2
    seq = hp.get("max_seq_length", 2048) * (2 if objective == "dpo" else 1)
    act = (micro * seq * spec.hidden * spec.layers * 2 + micro * seq * spec.vocab * 4) / 1e9
    if spec.modality == "vision":
        act *= 1.15
    return {"weights_and_optimizer": round(weights + lora, 2), "rollout_engine": round(rollout, 2),
            "activations": round(act, 2), "total": round(weights + lora + rollout + act, 2)}


def _round_gpus(n: int) -> int:
    for g in (1, 2, 4, 8):
        if n <= g:
            return g
    return math.ceil(n / MAX_GPUS_PER_NODE) * MAX_GPUS_PER_NODE


def plan(spec: BaseSpec, objective: str, method: str, hp: dict, gpu_type: str) -> dict:
    """GPUs, nodes and the distribution strategy. Raises SizingError when it would need more than MAX_NODES nodes."""
    if gpu_type not in GPU_MEMORY_GB:
        raise SizingError(f"Unknown GPU type {gpu_type}; choose one of {', '.join(GPU_MEMORY_GB)}")
    mem = memory_gb(spec, objective, method, hp)
    usable = GPU_MEMORY_GB[gpu_type] * USABLE
    # Activations and the rollout engine are per GPU; weights and optimizer state shard with ZeRO-3.
    per_gpu_fixed = mem["activations"] + mem["rollout_engine"]
    if per_gpu_fixed >= usable:
        raise SizingError(f"Activations alone need {per_gpu_fixed:.0f} GB per GPU; lower max_seq_length")
    need = max(1, math.ceil(mem["weights_and_optimizer"] / (usable - per_gpu_fixed)))
    gpus = _round_gpus(need)
    nodes = max(1, gpus // MAX_GPUS_PER_NODE) if gpus > MAX_GPUS_PER_NODE else 1
    if nodes > MAX_NODES:
        raise SizingError(f"{spec.name} with {method} needs {gpus} {gpu_type} GPUs, more than {MAX_NODES} nodes of {MAX_GPUS_PER_NODE}")
    return {"gpu_type": gpu_type, "gpu_memory_gb": GPU_MEMORY_GB[gpu_type], "memory_gb": mem, "min_gpus": gpus,
            "num_nodes": nodes, "gpus_per_node": min(gpus, MAX_GPUS_PER_NODE),
            "strategy": "deepspeed_zero3" if gpus > 1 else "single_gpu",
            "precision": "nf4 base, bf16 compute" if method == "qlora" else "bf16"}


def layout(gpus: int) -> tuple[int, int]:
    """(numNodes, GPUs per node) for a GPU count the caller chose."""
    if gpus <= MAX_GPUS_PER_NODE:
        return 1, gpus
    if gpus % MAX_GPUS_PER_NODE:
        raise SizingError(f"More than {MAX_GPUS_PER_NODE} GPUs must be whole nodes of {MAX_GPUS_PER_NODE}")
    return gpus // MAX_GPUS_PER_NODE, MAX_GPUS_PER_NODE


def training_tokens(objective: str, hp: dict, rows: int, avg_tokens: float) -> int:
    """Tokens the trainer processes over all epochs (what the per-million-token figure is per)."""
    if objective == "rft":
        per_row = hp["num_generations"] * (avg_tokens + hp["max_completion_length"] / 2)
    elif objective == "distillation":
        per_row = avg_tokens + hp["teacher_max_tokens"] / 2
    elif objective == "dpo":
        per_row = avg_tokens * 1.0           # chosen + rejected are both counted in the row's estimate
    else:
        per_row = avg_tokens
    per_row = min(per_row, hp["max_seq_length"] * (2 if objective == "dpo" else 1) * (hp.get("num_generations", 1)))
    total = rows * per_row * hp["epochs"]
    if hp.get("max_steps"):
        total = min(total, hp["max_steps"] * hp["batch_size"] * per_row)
    return int(total)


def total_steps(objective: str, hp: dict, rows: int) -> int:
    per_step = hp["batch_size"] // hp["num_generations"] if objective == "rft" else hp["batch_size"]
    steps = math.ceil(max(rows, 1) / max(per_step, 1)) * hp["epochs"]
    return min(steps, hp["max_steps"]) if hp.get("max_steps") else steps


def tokens_per_second_per_gpu(spec: BaseSpec, objective: str, method: str, gpu_type: str) -> float:
    flops_per_token = (6 if method == "full" else 4) * spec.params_b * 1e9
    tps = GPU_BF16_TFLOPS[gpu_type] * 1e12 * MFU / flops_per_token
    if method == "qlora":
        tps *= 0.7
    if objective == "dpo":
        tps /= 1.5                  # reference forward pass on top of the policy's forward and backward
    if objective == "rft":
        tps /= 3.0
    return tps


def gpu_hours(spec: BaseSpec, objective: str, method: str, gpu_type: str, gpus: int, tokens: int) -> float:
    tps = tokens_per_second_per_gpu(spec, objective, method, gpu_type) * gpus * (0.9 if gpus > 8 else 1.0)  # inter-node cost
    hours = tokens / tps / 3600
    return round(hours * gpus + STARTUP_HOURS * gpus, 4)
