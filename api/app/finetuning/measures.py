"""Training measures for one fine-tune, and the rule-based insights drawn from them (docs/MEASUREMENTS.md).

Everything here is computed from numbers the platform already has: the trainer's logged points (tokens per second,
step time, and the seconds spent on start-up, checkpoint saves and restarts), the job's queue, start and end times
from the TrainingAdapter, GPU readings from the TelemetryAdapter (DCGM), and the GPU price from the BillingAdapter. No
prompt, completion or dataset row is read.

Formulas:

- tokens per second = trained tokens / productive seconds, where trained tokens = sum(tokens_per_second x step_time_s x
  steps since the previous logged point) and productive seconds = sum(step_time_s x steps since the previous point).
  Per GPU: divided by the GPU count.
- MFU = achieved FLOP/s / (GPUs x peak dense BF16 FLOP/s), achieved FLOP/s = k x N x tokens per second, N the base
  model's parameters. k = 6 for full fine-tuning (forward 2N, backward 4N; Kaplan et al. 2020, PaLM appendix B); k = 4
  for LoRA and QLoRA (the frozen weights need no weight gradients, so the backward pass is about 2N; the adapter's own
  FLOPs, under 1% of N, are ignored); DPO adds 2N for the frozen reference model's forward pass. Attention FLOPs
  (12 x layers x hidden x sequence per token) and recomputation from gradient checkpointing are not counted, so this is
  model FLOPs, not hardware FLOPs. QLoRA's dequantisation is overhead, so its MFU reads lower for the same work.
- goodput = productive seconds / wall seconds, wall = from submission to the end (or now); the rest is broken into
  queueing, start-up, checkpoint saves, restarts and other (evaluation passes, data loading stalls, logging).
- ETA = remaining steps x recent step time + remaining checkpoint saves x mean save time.
- cost so far = GPU-seconds x the organisation's `gpu.<type>.training` price (BillingAdapter); cost per 1M training
  tokens = cost so far / (trained tokens / 1,000,000).
"""
import math

from ..adapters.telemetry import GpuTarget, TelemetryAdapter, spec as gpu_spec

# Thresholds of the insights. Rules of thumb, not standards: see docs/MEASUREMENTS.md for where each comes from.
LOW_MFU = {"full": 0.35, "lora": 0.30, "qlora": 0.25}
CHECKPOINT_SHARE = 0.05          # checkpoint saves over this share of running time: lengthen the interval
CHECKPOINT_TARGET = 0.02         # ... to bring it to about this share
MEMORY_HEADROOM = 0.60           # GPU memory used under this share: room for a larger micro-batch
MEMORY_PRESSURE = 0.92           # over this: close to out-of-memory
SM_ACTIVE_LOW = 0.60             # DCGM SM active under this while training: the GPUs wait on input or communication
QUEUE_SHARE = 0.20               # queueing over this share of wall time (and over 10 minutes)
STARTUP_SHARE = 0.10             # start-up over this share of running time
RECENT_POINTS = 5


def flops_factor(objective: str, method: str) -> int:
    """k in FLOPs per trained token = k x N (see the module docstring)."""
    return (6 if method == "full" else 4) + (2 if objective == "dpo" else 0)


def _r(x: float | None, d: int) -> float | None:
    return None if x is None else round(x, d)


def from_points(points: list[dict], first_step: int) -> dict:
    """Throughput and time spent, from the trainer's logged points (sorted by step)."""
    prev = first_step
    productive = tokens = startup = ckpt = restart = 0.0
    saves = restarts = 0
    spans = []                                   # (seconds, tokens, steps) per logged point
    for p in points:
        d = max(p["step"] - prev, 0)
        prev = p["step"]
        st, tps = p.get("step_time_s"), p.get("tokens_per_second")
        if st is not None:
            secs = st * d
            tok = (tps or 0) * secs
            productive += secs
            tokens += tok
            spans.append((secs, tok, d))
        startup += p.get("startup_s") or 0
        if p.get("checkpoint_save_s") is not None:
            ckpt += p["checkpoint_save_s"]
            saves += 1
        if p.get("restart_s") is not None:
            restart += p["restart_s"]
            restarts += 1
    recent = spans[-RECENT_POINTS:]
    r_secs, r_tok, r_steps = (sum(x[i] for x in recent) for i in range(3))
    return {"productive_s": productive, "tokens": tokens, "startup_s": startup, "checkpoint_s": ckpt, "saves": saves,
            "restart_s": restart, "restarts": restarts, "last_step": prev,
            "tokens_per_second": tokens / productive if productive else None,
            "recent_tokens_per_second": r_tok / r_secs if r_secs else None,
            "step_time_s": r_secs / r_steps if r_steps else None}


def telemetry_for(tel: TelemetryAdapter, job_id: str, pod_prefix: str, gpu_type: str, gpus: int, start: float | None,
                  end: float, running: bool, seed: str = "") -> dict:
    """Mean DCGM readings over the run (SM active, GPU utilisation, memory), and per-GPU memory now or at the end."""
    if start is None:
        return {"available": False, "reason": "The job has not started"}
    target = GpuTarget("training_job", job_id, gpu_type, gpus, "training", None, [],
                       {"pod": f"{pod_prefix}-.*"}, seed=seed)
    try:
        series = tel.series(target, start, end)
        at = end - 1 if not running else end
        samples = tel.gpus(target, at)
    except Exception as e:                       # Prometheus unreachable or no selector: report it, do not fail
        return {"available": False, "reason": f"Telemetry unavailable: {type(e).__name__}"}
    if not series:
        return {"available": False, "reason": "No DCGM samples for this job's pods in its window"}
    n = len(series)
    mean = lambda f: sum(f(p) for p in series.values()) / n
    total = gpu_spec(gpu_type)["memory_gb"]
    used = sum(s.mem_used_gb for s in samples) / len(samples) if samples else None
    return {"available": True, "source": "dcgm", "hours": n,
            "sm_active": _r(mean(lambda p: p.sm), 4), "gpu_util": _r(mean(lambda p: p.util), 4),
            "tensor_active": _r(mean(lambda p: p.tensor), 4), "memory_used": _r(mean(lambda p: p.mem), 4),
            "memory_used_gb": _r(used, 1), "memory_total_gb": total,
            "gpus": [{"index": s.index, "host": s.host, "sm_active_pct": s.sm_active_pct, "mem_used_gb": s.mem_used_gb,
                      "mem_total_gb": s.mem_total_gb, "power_w": s.power_w, "temp_c": s.temp_c} for s in samples]}


def _nice(n: float) -> int:
    """A round checkpoint interval at or above n."""
    if n <= 10:
        return max(10, math.ceil(n))
    p = 10 ** math.floor(math.log10(n))
    for m in (1, 2, 2.5, 5, 10):
        if n <= m * p:
            return int(m * p)
    return int(10 * p)


def insights(m: dict, objective: str, method: str, every: int | None, state: str) -> list[dict]:
    """Rule-based recommendations, each with the measured value that triggered it and the threshold it crossed."""
    out = []

    def add(code, severity, title, detail, key, label, value, unit, op, threshold):
        out.append({"code": code, "severity": severity, "title": title, "detail": detail,
                    "measure": {"key": key, "label": label, "value": value, "unit": unit},
                    "threshold": {"op": op, "value": threshold}})

    g, t, mfu = m["goodput"], m["telemetry"], m["mfu"]["value"]
    running_s = g["running_s"] or 0
    if mfu is not None:
        low = LOW_MFU.get(method, 0.3)
        if objective == "rft" and mfu < low:
            add("rollout_bound", "info", "Rollouts dominate this run",
                "GRPO spends most of each step generating completions, so MFU of the policy update is low by design. Fewer "
                "num_generations or a shorter max_completion_length cut rollout time; compare runs on reward per GPU-hour.",
                "mfu", "MFU", mfu, "ratio", "<", low)
        elif mfu < low:
            headroom = t.get("available") and t.get("memory_used") is not None and t["memory_used"] < MEMORY_HEADROOM
            add("low_mfu", "warn", "Model FLOPs utilisation is low",
                "Raise the micro-batch (per-device batch) so each kernel does more work"
                + (", and memory has room for it" if headroom else "")
                + "; turn on sequence packing (LLaMA-Factory `packing` / `neat_packing`) so short rows do not waste padded tokens; "
                "and keep gradient checkpointing only if memory needs it, since recomputing activations costs about a third more "
                "compute per step." + (" QLoRA's 4-bit dequantisation also lowers MFU; LoRA on bf16 weights is faster if the "
                                       "base fits." if method == "qlora" else ""),
                "mfu", "MFU", mfu, "ratio", "<", low)
    if running_s and g["checkpoint_s"] / running_s > CHECKPOINT_SHARE and every:
        share = g["checkpoint_s"] / running_s
        better = _nice(every * share / CHECKPOINT_TARGET)
        total = m["throughput"]["total_steps"]
        advice = (f"Saving every {better} steps instead of every {every} brings saves to about {CHECKPOINT_TARGET:.0%} of the run"
                  if not total or better < total else
                  f"This run has only {total} steps: saving once at the end instead of every {every} steps removes most of it")
        add("checkpoint_overhead", "warn", "Checkpoint saves take a large share of the run",
            f"Each save took about {g['checkpoint_s'] / max(g['saves'], 1):.0f} s. {advice}; a crash then repeats more steps.",
            "checkpoint_share", "Checkpoint share of running time", round(share, 4), "ratio", ">", CHECKPOINT_SHARE)
    if t.get("available") and t.get("memory_used") is not None:
        if t["memory_used"] < MEMORY_HEADROOM:
            add("memory_headroom", "info", "GPU memory has headroom",
                "Use it for a larger micro-batch (fewer gradient-accumulation steps, higher MFU), a longer max_seq_length, or "
                "turn gradient checkpointing off for about a quarter more speed.",
                "memory_used", "GPU memory used (DCGM)", t["memory_used"], "ratio", "<", MEMORY_HEADROOM)
        elif t["memory_used"] > MEMORY_PRESSURE:
            add("memory_pressure", "warn", "GPU memory is nearly full",
                "The run is close to out-of-memory: lower the micro-batch, turn on gradient checkpointing, or use more GPUs.",
                "memory_used", "GPU memory used (DCGM)", t["memory_used"], "ratio", ">", MEMORY_PRESSURE)
    if t.get("available") and t.get("sm_active") is not None and t["sm_active"] < SM_ACTIVE_LOW and state == "running":
        add("input_bound", "warn", "GPUs are often idle while training",
            "SM active is low: the GPUs wait on data loading or on communication between nodes. Raise dataloader workers, "
            "pre-tokenise the dataset, or keep the job on one node.",
            "sm_active", "SM active (DCGM)", t["sm_active"], "ratio", "<", SM_ACTIVE_LOW)
    wall = g["wall_s"] or 0
    if wall and g["queued_s"] > 600 and g["queued_s"] / wall > QUEUE_SHARE:
        add("queue_wait", "info", "Much of the wall time was spent queueing",
            "The project's queue had no free GPUs. A reservation, a higher-priority queue or a smaller GPU count starts sooner.",
            "queue_share", "Queueing share of wall time", round(g["queued_s"] / wall, 4), "ratio", ">", QUEUE_SHARE)
    if g["restarts"]:
        add("restarts", "warn", "The run restarted",
            f"{g['restarts']} restart(s) cost {g['restart_s'] / 60:.0f} min, including steps repeated since the last checkpoint. "
            "Check the nodes' health (Xid errors) in Fleet; on unreliable nodes, checkpoint more often.",
            "restart_s", "Time lost to restarts", round(g["restart_s"], 1), "s", ">", 0)
    if running_s and g["startup_s"] / running_s > STARTUP_SHARE:
        add("startup", "info", "Start-up takes a large share of the run",
            "Image pull and weights download dominate; a pre-pulled image and weights cached on the node shorten it.",
            "startup_share", "Start-up share of running time", round(g["startup_s"] / running_s, 4), "ratio", ">", STARTUP_SHARE)
    return out


def compute(*, objective: str, method: str, params_b: float, gpu_type: str, gpus: int, state: str, points: list[dict],
            first_step: int, total_steps: int, checkpoint_every: int | None, submitted: float | None, started: float | None,
            finished: float | None, now: float, telemetry: dict, cost_now: dict, estimate: dict | None) -> dict:
    p = from_points(points, first_step)
    s = gpu_spec(gpu_type)
    peak = s.get("bf16_dense_tflops")
    k = flops_factor(objective, method)
    tps = p["tokens_per_second"]
    achieved = k * params_b * 1e9 * tps if tps is not None and params_b else None
    mfu = achieved / (gpus * peak * 1e12) if achieved is not None and peak and gpus else None
    end = finished if finished is not None else now
    wall = end - submitted if submitted is not None else None
    queued = ((started if started is not None else end) - submitted) if submitted is not None else 0.0
    running_s = end - started if started is not None else 0.0
    other = max(0.0, running_s - p["productive_s"] - p["startup_s"] - p["checkpoint_s"] - p["restart_s"])
    goodput = min(1.0, p["productive_s"] / wall) if wall else None
    eta = None
    if state == "running" and p["step_time_s"] is not None:
        remaining = max(total_steps - p["last_step"], 0)
        saves_left = (total_steps // checkpoint_every - p["last_step"] // checkpoint_every) if checkpoint_every else 0
        mean_save = p["checkpoint_s"] / p["saves"] if p["saves"] else 0.0
        eta = remaining * p["step_time_s"] + max(saves_left, 0) * mean_save
    elif state in ("succeeded", "failed", "cancelled"):
        eta = 0.0
    amount = cost_now.get("amount") or 0.0
    per_m = amount / (p["tokens"] / 1e6) if p["tokens"] else None
    m = {
        "state": state,
        "gpu": {"type": gpu_type, "count": gpus, "peak_bf16_dense_tflops": peak, "peak_source": s.get("peak_source"),
                "peak_verified": s.get("peak_verified", False)},
        "throughput": {"tokens_per_second": _r(tps, 1), "tokens_per_second_per_gpu": _r(tps / gpus, 1) if tps and gpus else None,
                       "recent_tokens_per_second": _r(p["recent_tokens_per_second"], 1), "step_time_s": _r(p["step_time_s"], 3),
                       "trained_tokens": int(round(p["tokens"])), "steps": p["last_step"], "total_steps": total_steps},
        "mfu": {"value": _r(mfu, 4), "achieved_tflops_per_gpu": _r(achieved / gpus / 1e12, 1) if achieved and gpus else None,
                "flops_per_token": f"{k}N", "k": k, "params_b": params_b,
                "formula": f"{k} x N x tokens/s / (GPUs x peak dense BF16)"},
        "goodput": {"value": _r(goodput, 4), "wall_s": _r(wall, 1), "running_s": _r(running_s, 1), "productive_s": _r(p["productive_s"], 1),
                    "queued_s": _r(queued, 1), "startup_s": _r(p["startup_s"], 1), "checkpoint_s": _r(p["checkpoint_s"], 1),
                    "saves": p["saves"], "restart_s": _r(p["restart_s"], 1), "restarts": p["restarts"], "other_s": _r(other, 1)},
        "telemetry": telemetry,
        "eta": {"seconds": _r(eta, 0)},
        "cost": {"currency": cost_now.get("currency"), "so_far": amount, "gpu_hours": cost_now.get("gpu_hours"),
                 "per_million_training_tokens": _r(per_m, 4),
                 "estimate_total": (estimate or {}).get("total"), "estimate_per_million": (estimate or {}).get("per_million_training_tokens"),
                 "source": "billing rate card"},
    }
    m["insights"] = insights(m, objective, method, checkpoint_every, state)
    return m
