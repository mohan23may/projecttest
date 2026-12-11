"""The recommendation: workload -> model, engine, precision, flags, sizing, price, gateway lane, quantisation and the
quality gate, with a TensorRT-LLM export and two alternatives. No database access and no prompt: inputs are numbers
and names, prices come from the BillingAdapter.
"""
import math
from decimal import Decimal

from ...adapters.billing import get_billing
from ..deploy import manifests, planner
from ..gateway.analytics import DEFAULT_SLO
from . import facts, kv, presets, quantize, sizing

SPEC_MAX_CONCURRENCY = 32          # above it speculative decoding is off (2503.01840: 1.38x at batch 64)
SYNCHRONOUS_CONCURRENCY = 2        # at or below it the workload is "synchronous" in 2411.02355's sense (platform choice)
PLANNING_UTILISATION = 0.5         # perf/economics/cost_per_mtok.py: P2 plans at 50% utilisation
GENERATIVE_TASKS = {"chat", "reasoning", "vision"}


class OptimiserError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


# ------------------------------------------------------------------------------------------------- catalogue

def _task_of(model_id: str) -> tuple[str, str]:
    """(task, source) of a catalogue model: the model library (api/app/catalogue.py), the inference catalogue's
    embedding models, or the NIM catalogue."""
    from ... import catalogue as lib
    from ..deploy.nim_catalogue import _RAW
    from ..inference.catalogue import CATALOGUE_PROVENANCE
    for name, *_ in lib.CATALOGUE:
        if name == model_id:
            return ("reasoning" if "reasoning" in _[2].lower() else "vision" if "image" in _[2].lower() else "chat"), "library"
    if model_id in CATALOGUE_PROVENANCE:
        return CATALOGUE_PROVENANCE[model_id]["card"].get("task", "chat"), "catalogue"
    for row in _RAW:
        if row[0] == model_id:
            return row[3], "nim"
    return "unknown", "unknown"


def catalogue_models() -> list[dict]:
    """Every model in models.json with its task, without NIM duplicates of library models."""
    from ... import catalogue as lib
    library = {n for n, *_ in lib.CATALOGUE}
    out = []
    for mid, m in facts.load("models")["models"].items():
        if "/" in mid and mid.split("/", 1)[1] in library:
            continue
        task, src = _task_of(mid)
        out.append({"id": mid, "task": task, "source": src, "deployable_by_apply": src == "library", **m})
    return out


def _wants(workload: str, task: str) -> bool:
    if workload == "embeddings":
        return task in ("embedding", "embeddings", "rerank", "reranking")
    return task in GENERATIVE_TASKS


# ------------------------------------------------------------------------------------------------- rules

def precision_for(arch: dict, gpu: str, concurrency: float, workload: str) -> tuple[str, dict]:
    if workload == "embeddings":
        return "bf16", presets.basis("platform-choice", "2411.02355 covers generative LLMs only",
                                     "Embedding models are small; served as shipped.")
    q = arch.get("quantization") or {}
    if q.get("quant_method") == "mxfp4":
        return "mxfp4", presets.basis("engine-source", f"models.json {arch['id']} quantization",
                                      "Ships its MoE experts in MXFP4; served as shipped (vLLM quantization mxfp4).")
    if gpu not in sizing.FP8_GPUS:
        return "w8a8_int8", presets.basis("paper", "2411.02355", "No FP8 Tensor Cores: INT8 W8A8 (SmoothQuant, "
                                          "2211.10438) keeps continuous-batching throughput at 1-3% per-task loss.")
    if concurrency <= SYNCHRONOUS_CONCURRENCY:
        return "w4a16", presets.basis("paper", "2411.02355", f"Expected concurrency {concurrency:.1f} is near-"
                                      "synchronous: W4A16 is the most cost-efficient there (p1); recovery >= 96.9% "
                                      "(TruthfulQA, 8B, p5).")
    return "fp8", presets.basis("paper", "2411.02355", f"Continuous batching (about {concurrency:.0f} requests in "
                                "flight) on Hopper/Blackwell: W8A8 dominates (p1) and FP8 W8A8 is essentially lossless (p2).")


def _engine_batched_default(gpu: str) -> int:
    """vLLM v0.35.0 API-server max_num_batched_tokens when unset (get_batch_defaults, arg_utils.py:3006-3105):
    16384 on GPUs with 160 GiB or more, 8192 on 70 GiB or more (not A100)."""
    gib = sizing.GPU_MEMORY_GB[gpu] * 1e9 / 2 ** 30
    return 16384 if gib >= 160 else 8192 if gib >= 70 else 2048


def resolve_flags(p: dict, arch: dict, gpu: str, sized: dict, context: int | None) -> list[dict]:
    out = []
    f = p["flags"]
    vf = facts.load("vllm")["args"]

    def add(name, value, basis, rendered=True, note=None):
        out.append({"name": name, "flag": vf[name]["flag"].split(" ")[0], "value": value, "rendered": rendered,
                    "basis": basis if note is None else {**basis, "note": f"{basis['note']} {note}".strip()}})

    seqs = f["max_num_seqs"]["value"]
    cap = sized.get("max_concurrent")
    if cap is not None and cap < seqs:
        add("max_num_seqs", max(1, cap), f["max_num_seqs"]["basis"], note=f"Capped from {seqs} at the {cap} sequences "
            f"of {sized['avg_context']} tokens the KV budget holds.")
    else:
        add("max_num_seqs", seqs, f["max_num_seqs"]["basis"])
    bt = f["max_num_batched_tokens"]
    if bt["value"] is None:
        add("max_num_batched_tokens", _engine_batched_default(gpu), bt["basis"], rendered=False)
    else:
        add("max_num_batched_tokens", 2 * _engine_batched_default(gpu), bt["basis"])
    for key in ("enable_chunked_prefill", "enable_prefix_caching"):
        add(key, f[key]["value"], f[key]["basis"], rendered=f[key]["value"] is not None)
    kvd = f["kv_cache_dtype"]
    add("kv_cache_dtype", kvd["value"], kvd["basis"], rendered=kvd["value"] is not None)
    ml = f["max_model_len"]
    model_max = arch.get("max_context") or 32768
    want = context or (model_max if ml["value"] == "model" else ml["value"])
    add("max_model_len", min(int(want), int(model_max)), ml["basis"] if not context else presets.basis(
        "platform-choice", "request context", "The context asked for, capped at the model's maximum."),
        note=(f"Capped at the model's {model_max}." if int(want) > int(model_max) else None))
    return out


def flag_value(flags: list[dict], name: str):
    return next(x["value"] for x in flags if x["name"] == name)


def trtllm_export(*, model: str, tp: int, flags: list[dict], prefix_caching: bool, spec: dict | None, workload: str) -> dict:
    """TensorRT-LLM v1.3.0 (PyTorch backend) settings matching the recommendation: an extra_llm_api_options YAML and the
    trtllm-serve command. Export only."""
    t = facts.load("trtllm")
    a = t["args"]
    kv_dtype = flag_value(flags, "kv_cache_dtype")
    policy = "MAX_UTILIZATION" if workload == "batch" else t["capacity_scheduler_policies_default"]
    cfg = {"max_batch_size": flag_value(flags, "max_num_seqs"), "max_num_tokens": flag_value(flags, "max_num_batched_tokens"),
           "max_seq_len": flag_value(flags, "max_model_len"), "tensor_parallel_size": tp,
           "enable_chunked_prefill": True,
           "kv_cache_config": {"free_gpu_memory_fraction": a["kv_cache_config.free_gpu_memory_fraction"]["default"],
                               "enable_block_reuse": bool(prefix_caching),
                               "dtype": kv_dtype if kv_dtype in a["kv_cache_config.dtype"]["choices"] else "auto"},
           "scheduler_config": {"capacity_scheduler_policy": policy}}
    if spec and spec.get("method") == "ngram":
        cfg["speculative_config"] = {"decoding_type": "NGram", "max_draft_len": spec["num_speculative_tokens"]}
    elif spec and spec.get("method") == "eagle3":
        cfg["speculative_config"] = {"decoding_type": "Eagle3", "max_draft_len": spec["num_speculative_tokens"],
                                     "speculative_model": spec.get("draft_model") or "<eagle3 draft head>"}
    import yaml
    text = yaml.safe_dump(cfg, sort_keys=False)
    cmd = (f"trtllm-serve {model} --backend pytorch --tp_size {tp} --max_batch_size {cfg['max_batch_size']} "
           f"--max_num_tokens {cfg['max_num_tokens']} --max_seq_len {cfg['max_seq_len']} "
           f"--kv_cache_free_gpu_memory_fraction {cfg['kv_cache_config']['free_gpu_memory_fraction']} "
           "--extra_llm_api_options extra_llm_api_options.yaml")
    src = {k: a[k]["source"] for k in ("max_batch_size", "max_num_tokens", "max_seq_len", "tensor_parallel_size",
                                       "enable_chunked_prefill", "kv_cache_config.free_gpu_memory_fraction",
                                       "kv_cache_config.enable_block_reuse", "kv_cache_config.dtype",
                                       "scheduler_config.capacity_scheduler_policy", "speculative_config",
                                       "extra_llm_api_options", "backend")}
    return {"status": "export only — not deployable by this platform yet (NIM objects hardcode engine vllm)",
            "engine": facts.engine_version("trtllm"), "extra_llm_api_options": cfg, "yaml": text, "command": cmd,
            "sources": src,
            "notes": ["free_gpu_memory_fraction is TensorRT-LLM's default 0.9 of the memory free after the weights load, "
                      "not vLLM's share of the whole GPU: the KV budget differs from the vLLM sizing above.",
                      "enable_chunked_prefill is off by default in TensorRT-LLM (llm_args.py:4994); set on to match vLLM.",
                      f"capacity_scheduler_policy {policy}: " + ("MAX_UTILIZATION packs more requests and may pause some "
                      "(batch)." if policy == "MAX_UTILIZATION" else "the engine default, which never evicts a started request."),
                      "Medusa and Lookahead decoding are removed at v1.3.0; NGram, Eagle3, MTP and draft-target remain.",
                      "Reading a compressed-tensors checkpoint with TensorRT-LLM is not verified here."]}


# ------------------------------------------------------------------------------------------------- price

def price(org_id: str, gpu: str, gpus: int, tokens_per_second: float | None) -> dict:
    try:
        p = get_billing().price_for(org_id, f"gpu.{gpu}.serving")
    except NotImplementedError as e:
        return {"gpu_hour_rate": None, "currency": None, "monthly": None, "cost_per_mtok": None, "reason": str(e)}
    if p.pricing_unit != "GPU-hour" or p.unit_price <= 0:
        return {"gpu_hour_rate": None, "currency": p.currency, "monthly": None, "cost_per_mtok": None,
                "reason": f"The rate card has no GPU-hour price for {gpu} serving"}
    out = {"gpu_hour_rate": str(p.unit_price), "currency": p.currency, "sku": p.sku,
           "monthly": str((p.unit_price * gpus * planner.HOURS_PER_MONTH).quantize(Decimal("0.01"))),
           "cost_per_mtok": None, "reason": None, "utilisation": PLANNING_UTILISATION}
    if not tokens_per_second:
        out["reason"] = "No output-token throughput to divide by (embeddings generate no tokens)"
        return out
    per_m = p.unit_price * gpus / Decimal(str(tokens_per_second * 3600 * PLANNING_UTILISATION / 1_000_000))
    out["cost_per_mtok"] = str(per_m.quantize(Decimal("0.0001")))
    out["basis"] = ("GPU-hour rate (BillingAdapter) x GPUs / (estimated output tokens per second x 3600 x 50% "
                    "utilisation / 10^6), as perf/economics/cost_per_mtok.py; estimate until GuideLLM run")
    return out


# ------------------------------------------------------------------------------------------------- one option

def _option(org_id: str, arch: dict, *, gpu: str, precision: str, load: dict, slo: dict, workload: str,
            concurrency: float, max_num_seqs: int, min_tp: int = 1) -> dict | None:
    ctx = load["prompt_tokens"] + load["output_tokens"]
    if kv.encoder_only(arch):
        s = sizing.size(arch, gpu=gpu, precision=precision, tp=1, avg_context=ctx)
        if not s["fits"] and s["kv_bytes_per_token"] is None and s["weights_gb"] > sizing.GPU_MEMORY_GB[gpu]:
            return None
    else:
        s = sizing.choose(arch, gpu=gpu, precision=precision, avg_context=ctx, target_concurrency=min(math.ceil(concurrency), max_num_seqs))
        if s is None:
            return None
        if s["tp"] < min_tp:
            bigger = [sizing.size(arch, gpu=gpu, precision=precision, tp=t, avg_context=ctx) for t in sizing.tp_order(arch) if t >= min_tp]
            bigger = [b for b in bigger if b["fits"]]
            if bigger:
                s = bigger[0]
    r = sizing.replicas(arch=arch, sized=s, gpu=gpu, rpm=load["requests_per_minute"], prompt_tokens=load["prompt_tokens"],
                        output_tokens=load["output_tokens"], concurrency=concurrency, max_num_seqs=max_num_seqs)
    gpus = r["replicas"] * s["gpus"]
    tput = r["throughput_tokens_per_second"] if load["output_tokens"] > 0 else None
    return {"gpu": gpu, "precision": precision, "sizing": {**s, **r, "gpu_count": gpus}, "cost": price(org_id, gpu, gpus, tput)}


def _summary(o: dict, why: str) -> dict:
    s = o["sizing"]
    return {"why": why, "gpu": o["gpu"], "precision": o["precision"], "tp": s["tp"], "replicas": s["replicas"],
            "gpu_count": s["gpu_count"], "max_concurrent": s["max_concurrent"], "kv_budget_gb": s["kv_budget_gb"],
            "cost": o["cost"]}


def _cheaper(a: dict, b: dict) -> bool:
    ca, cb = a["cost"].get("cost_per_mtok") or a["cost"].get("monthly"), b["cost"].get("cost_per_mtok") or b["cost"].get("monthly")
    if ca is None or cb is None:
        return a["sizing"]["gpu_count"] < b["sizing"]["gpu_count"]
    return Decimal(ca) < Decimal(cb)


# ------------------------------------------------------------------------------------------------- recommend

def recommend(org_id: str, body: dict) -> dict:
    workload = body["workload"]
    p = presets.get(workload)
    load = {"requests_per_minute": body.get("rpm") or p["load"]["requests_per_minute"],
            "prompt_tokens": body.get("prompt_tokens") or p["load"]["prompt_tokens"],
            "output_tokens": body["output_tokens"] if body.get("output_tokens") is not None else p["load"]["output_tokens"]}
    over = body.get("slo") or {}
    slo = {"ttft_p95_ms": over.get("ttft_p95_ms") or p["slo"]["ttft_p95_ms"], "itl_p95_ms": over.get("itl_p95_ms") or p["slo"]["itl_p95_ms"],
           "basis": p["slo"]["basis"] if not over else presets.basis("platform-choice", "request", "Objective given by the caller.")}
    concurrency = sizing.expected_concurrency(load["requests_per_minute"], load["output_tokens"],
                                              slo["ttft_p95_ms"] or DEFAULT_SLO["ttft_ms"], slo["itl_p95_ms"] or DEFAULT_SLO["itl_ms"])
    warnings: list[str] = []
    model_id = body.get("model") or p["default_model"]["value"]
    arch = facts.model_arch(model_id)
    if arch is None:
        raise OptimiserError("unknown_model", f"{model_id} is not in the optimiser's model facts (models.json)")
    if not kv.known(arch):
        raise OptimiserError("unknown_model", f"{arch['id']}: attention shape not recorded (no config.json), so it cannot be sized")
    task, src = _task_of(arch["id"])
    if not _wants(workload, task):
        raise OptimiserError("model_not_for_workload", f"{arch['id']} is a {task} model; the {workload} workload needs "
                             + ("an embedding model" if workload == "embeddings" else "a generative (chat) model"))
    gpus = [body["gpu"]] if body.get("gpu") else list(sizing.GPUS)
    max_seqs_preset = p["flags"]["max_num_seqs"]["value"]
    options = []
    for g in gpus:
        prec, prec_basis = precision_for(arch, g, concurrency, workload)
        o = _option(org_id, arch, gpu=g, precision=prec, load=load, slo=slo, workload=workload, concurrency=concurrency,
                    max_num_seqs=max_seqs_preset)
        if o:
            o["precision_basis"] = prec_basis
            options.append(o)
    if not options:
        raise OptimiserError("does_not_fit", f"{arch['id']} does not fit {', '.join(gpus)} with up to 8 GPUs per replica")
    best = options[0]
    for o in options[1:]:
        if _cheaper(o, best):
            best = o
    gpu, prec, s = best["gpu"], best["precision"], best["sizing"]
    gpu_basis = presets.basis("platform-choice", "request" if body.get("gpu") else "BillingAdapter rate card",
                              "The GPU asked for." if body.get("gpu") else
                              "The GPU type with the lowest estimated cost per million output tokens among "
                              f"{', '.join(o['gpu'] for o in options)} (rates from the BillingAdapter).")
    flags = resolve_flags(p, arch, gpu, s, body.get("context"))
    if flag_value(flags, "max_model_len") < s["avg_context"]:
        warnings.append(f"max_model_len {flag_value(flags, 'max_model_len')} is below the average request "
                        f"({s['avg_context']} tokens).")
    spec = None
    if p["speculative"]["method"] and not kv.encoder_only(arch):
        if concurrency > SPEC_MAX_CONCURRENCY:
            spec = {"method": None, "basis": presets.basis("paper", "2503.01840", f"Off: about {concurrency:.0f} requests "
                    f"in flight is above {SPEC_MAX_CONCURRENCY}; EAGLE-3 measured 1.38x at batch 64 against up to 6.5x at "
                    "low batch (p1), so the benefit shrinks with batch size.")}
        else:
            spec = {"method": p["speculative"]["method"], "num_speculative_tokens": p["speculative"]["num_speculative_tokens"],
                    "prompt_lookup_min": 2, "prompt_lookup_max": 5, "basis": p["speculative"]["basis"]}
    else:
        spec = {"method": None, "basis": p["speculative"]["basis"]}
    native = prec in ("bf16", "mxfp4")
    q = {"precision": prec, "basis": best["precision_basis"],
         "recipe": quantize.recipe(prec, arch.get("hf_repo") or arch["id"]) if not native else None,
         "eval_plan": quantize.eval_plan() if not native and workload != "embeddings" else None}
    if not native and src == "library":
        q["onboarding"] = ("Run it through the onboarding pipeline (POST /v1/inference/onboarding, quantisation "
                           f"{ {v: k for k, v in quantize.ONBOARDING.items()}.get(prec, 'fp8') })" if prec in quantize.ONBOARDING.values()
                           else "No onboarding choice runs this recipe yet")
    if prec == "fp8":
        q["serving_note"] = ("The chart can also quantise BF16 weights to FP8 at load (--quantization fp8, no "
                             "calibration); a calibrated FP8_DYNAMIC checkpoint from the recipe needs no flag.")
    lane = p["gateway"]
    for n in kv.describe(arch, s["tp"], flag_value(flags, "kv_cache_dtype") or "bf16")["notes"]:
        warnings.append(n)
    if arch.get("params_active_b"):
        warnings.append(f"Mixture of experts: memory sized on all {arch['params_total_b']}B parameters, speed estimated on "
                        f"the {arch['params_active_b']}B active.")
    if src != "library":
        warnings.append(f"{arch['id']} is not in the model library, so POST /v1/optimiser/apply cannot deploy it "
                        f"({'NIM catalogue: deploy it as a NIM' if src == 'nim' else 'serverless catalogue'}).")
    if prec not in ("bf16", "fp8", "mxfp4"):
        warnings.append(f"{prec.upper()} needs a quantised checkpoint first (recipe below, then the lm-eval gate).")
    if best["cost"]["cost_per_mtok"] is None and best["cost"]["reason"]:
        warnings.append(f"Price: {best['cost']['reason']}.")
    warnings.append("Throughput and replica counts are estimates until a GuideLLM run on the hardware (perf/guidellm).")
    rec = {"engine": {**facts.engine_version("vllm"), "basis": p["engine"]["basis"], "options": p["engine"]["options"]},
           "model": {"id": arch["id"], "source": src, "basis": p["default_model"]["basis"] if not body.get("model")
                     else presets.basis("platform-choice", "request", "The model asked for.")},
           "gpu": {"value": gpu, "basis": gpu_basis}, "precision": {"value": prec, "basis": best["precision_basis"]},
           "flags": flags, "speculative": spec,
           "sizing": {"gpu": gpu, "tp": s["tp"], "replicas": s["replicas"], "gpu_count": s["gpu_count"],
                      "weights_gb": s["weights_gb"], "kv_budget_gb": s["kv_budget_gb"], "tokens_held": s["tokens_held"],
                      "max_concurrent": s["max_concurrent"], "kv_bytes_per_token": s["kv_bytes_per_token"],
                      "gpu_memory_utilization": s["gpu_memory_utilization"],
                      "activation_reserve_gb_per_gpu": s["activation_reserve_gb_per_gpu"], "avg_context": s["avg_context"],
                      "expected_concurrency": round(concurrency, 1), "replicas_by_throughput": s["by_throughput"],
                      "replicas_by_concurrency": s["by_concurrency"],
                      "throughput_tokens_per_second": s["throughput_tokens_per_second"] if load["output_tokens"] else None,
                      "throughput_basis": s["throughput_basis"],
                      "basis": presets.basis("engine-source", "vllm.json kv_bytes_formula; vllm/v1/worker/gpu_worker.py:837-849",
                                             f"KV budget at the chart's gpu_memory_utilization {s['gpu_memory_utilization']} "
                                             f"less a {sizing.ACTIVATION_RESERVE_GB:g} GB per-GPU reserve (platform assumption); "
                                             "concurrency by Little's law at the objective (platform estimate).")},
           "cost": best["cost"], "gateway": lane, "quantization": q,
           "trtllm_export": None if kv.encoder_only(arch) else trtllm_export(
               model=arch.get("hf_repo") or arch["id"], tp=s["tp"], flags=flags,
               prefix_caching=bool(flag_value(flags, "enable_prefix_caching")), spec=spec, workload=workload)}
    # Alternatives: more GPUs per replica for latency, fewer bits for cost.
    alts = {"latency_optimised": None, "cost_optimised": None}
    if not kv.encoder_only(arch) and s["tp"] < 8:
        lat_prec = "fp8" if gpu in sizing.FP8_GPUS and prec not in ("mxfp4",) else prec
        o = _option(org_id, arch, gpu=gpu, precision=lat_prec, load=load, slo=slo, workload=workload, concurrency=concurrency,
                    max_num_seqs=max_seqs_preset, min_tp=s["tp"] * 2)
        if o and o["sizing"]["tp"] > s["tp"]:
            alts["latency_optimised"] = _summary(o, f"Tensor parallel {o['sizing']['tp']} instead of {s['tp']}: each token's "
                                                    "matrix work is split across more GPUs, lowering ITL; costs more GPUs "
                                                    "(estimate until GuideLLM run).")
    if not kv.encoder_only(arch) and prec not in ("mxfp4",):
        cheap = []
        for g in sizing.GPUS:
            cp = "nvfp4" if g in sizing.FP4_GPUS else "w4a16"
            o = _option(org_id, arch, gpu=g, precision=cp, load=load, slo=slo, workload=workload, concurrency=concurrency,
                        max_num_seqs=max_seqs_preset)
            if o:
                cheap.append(o)
        if cheap:
            c = cheap[0]
            for o in cheap[1:]:
                if _cheaper(o, c):
                    c = o
            note = ("NVFP4 (Blackwell FP4): accuracy is not covered by 2411.02355; gate it with lm-eval."
                    if c["precision"] == "nvfp4" else "W4A16: rivals 8-bit quality (2411.02355 p1) but loses to W8A8 "
                    "under heavy continuous batching.")
            alt = _summary(c, f"4-bit weights on {c['gpu']}: {note}")
            alt["gateway_tier"] = "background" if workload != "batch" else "batch"
            alt["quantization"] = quantize.recipe(c["precision"], arch.get("hf_repo") or arch["id"])
            alts["cost_optimised"] = alt
    candidates = []
    for m in catalogue_models():
        if not _wants(workload, m["task"]):
            continue
        entry = {"id": m["id"], "task": m["task"], "source": m["source"], "deployable_by_apply": m["deployable_by_apply"],
                 "attention": m.get("attention"), "params_b": m.get("params_total_b"), "active_params_b": m.get("params_active_b"),
                 "max_context": m.get("max_context"), "kv_bytes_per_token": None, "fits": False, "reason": None}
        if not kv.known(m):
            entry["reason"] = "Attention shape not recorded (no config.json)"
            candidates.append(entry)
            continue
        mp, _ = precision_for(m, gpu, concurrency, workload)
        o = _option(org_id, m, gpu=gpu, precision=mp, load=load, slo=slo, workload=workload, concurrency=concurrency,
                    max_num_seqs=max_seqs_preset)
        entry["kv_bytes_per_token"] = None if kv.encoder_only(m) else kv.kv_bytes_per_token(m, 1, manifests.KV_CACHE_DTYPE)
        entry["kv_cache_dtype"] = None if kv.encoder_only(m) else manifests.KV_CACHE_DTYPE
        if o is None:
            entry["reason"] = f"Does not fit 8 {gpu} GPUs at {mp.upper()} with a {load['prompt_tokens'] + load['output_tokens']}-token sequence"
        else:
            entry |= {"fits": True, "precision": mp, "tp": o["sizing"]["tp"], "replicas": o["sizing"]["replicas"],
                      "max_concurrent": o["sizing"]["max_concurrent"],
                      "reason": f"Fits at {mp.upper()}, tensor parallel {o['sizing']['tp']}"}
        if (m.get("max_context") or 0) and m["max_context"] < load["prompt_tokens"] + load["output_tokens"]:
            entry |= {"fits": False, "reason": f"Context {m['max_context']} is shorter than the request"}
        candidates.append(entry)
    return {"workload": workload, "load": load, "slo": slo, "candidates": candidates, "recommended": rec,
            "alternatives": alts, "warnings": warnings,
            "verified_against": [*facts.sources("vllm"), *facts.sources("sglang"), *facts.sources("trtllm"),
                                 *facts.sources("quantization"), *facts.sources("evaluation"), *facts.sources("gateway")[:3]]}
