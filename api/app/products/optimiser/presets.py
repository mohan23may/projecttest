"""Seven workload presets. Every value carries its basis (docs/INFERENCE-OPTIMISER.md, "Presets"):

- `engine-default`: what the pinned engine does when the flag is not passed (facts file, path:line);
- `engine-source`: a rule read in the engine's or tool's source (path:line), e.g. which plugin exists at a version;
- `paper`: a verified claim in papers.json (arXiv id, quote and page);
- `benchmark`: a published benchmark constraint (MLPerf Inference);
- `platform-choice`: our own choice, stated as such, to be replaced by measurement (GuideLLM, lm-eval) on the hardware.
"""
from . import facts

KINDS = ("engine-default", "engine-source", "paper", "benchmark", "platform-choice")
WORKLOADS = ("chat", "rag", "agents", "batch", "code", "long_context", "embeddings")
MLPERF_URL = "https://mlcommons.org/?p=2670"


def basis(kind: str, ref: str, note: str = "") -> dict:
    if kind not in KINDS:
        raise ValueError(kind)
    return {"kind": kind, "ref": ref, "note": note}


def v(value, kind: str, ref: str, note: str = "") -> dict:
    return {"value": value, "basis": basis(kind, ref, note)}


def _src(engine: str, arg: str) -> str:
    return f"{facts.ENGINES[engine]}.json args.{arg} ({facts.engine_arg(engine, arg)['source']})"


# --------------------------------------------------------------------------------------------- shared values

MLPERF_INTERACTIVE = basis("benchmark", MLPERF_URL,
                           "MLPerf Inference v5.0 Llama 2 70B interactive: TTFT 450 ms, TPOT 40 ms. MLPerf sets them at the "
                           "99th percentile; used here as the p95 target, which is looser.")
MLPERF_405B_SERVER = basis("benchmark", "MLPerf Inference v5.0 Llama 3.1 405B server scenario",
                           "TTFT 6 s, TPOT 175 ms latency constraints for the long-input 405B task (99th percentile in "
                           "MLPerf; used here as the p95 target). The source page was not re-fetched in this build.")
PLATFORM_SLO = basis("platform-choice", "api/app/products/gateway/analytics.py DEFAULT_SLO",
                     "The gateway's default objective (2 s TTFT, 100 ms ITL), a placeholder until product signs off targets.")

PREFIX_ON = v(True, "engine-default", _src("vllm", "enable_prefix_caching"),
              "On by default for models that support it; the chart still passes --enable-prefix-caching explicitly.")
CHUNKED_ON = v(True, "engine-default", _src("vllm", "enable_chunked_prefill"),
               "True for generative decoder models; the chart passes --enable-chunked-prefill and never turns it off.")
KV_FP8 = v("fp8", "platform-choice", "api/app/products/deploy/manifests.py KV_CACHE_DTYPE",
           "Every chart deployment renders --kv-cache-dtype fp8 (one byte per value, half of BF16; kv.py). Calibrated "
           "k/v scales come from an llm-compressor kv_cache_scheme (quantization.json kv_cache_fp8).")
MAX_SEQS_PLATFORM = v(256, "platform-choice", "deploy/charts/vllm-endpoint/values.yaml engine.maxNumSeqs",
                      "The chart's value, lower than vLLM's 1024 on 70 GiB+ GPUs so each sequence keeps KV room; capped at "
                      "what the KV budget holds.")
MAX_SEQS_ENGINE = v(1024, "engine-default", _src("vllm", "max_num_seqs"),
                    "vLLM's own value on GPUs with 70 GiB or more (H100, H200, B200); capped at what the KV budget holds.")
BATCHED_ENGINE = v(None, "engine-default", _src("vllm", "max_num_batched_tokens"),
                   "Not passed: vLLM picks 8192 (API server, 70 GiB+ GPUs) or 16384 (160 GiB+, so B200).")
CONTEXT_PLATFORM = v(32768, "platform-choice", "api/app/products/deploy/manifests.py MAX_MODEL_LEN",
                     "The console's context length for chart deployments, capped at the model's own maximum.")

SPEC_OFF_BATCH = basis("paper", "2503.01840",
                       "Off: EAGLE-3 measured only 1.38x throughput at batch 64 in SGLang (p1), against up to 6.5x at low "
                       "batch; the benefit shrinks as the batch grows, and batch traffic is throughput-bound.")
SPEC_NGRAM = basis("platform-choice", "vllm.json speculative_config (prompt_lookup_min/max: speculative.py:546-551)",
                   "N-gram prompt lookup needs no draft model and helps where outputs copy the input (retrieved passages, "
                   "code being edited, tool results). 3 tokens per step is the chart's default. Switched off by the "
                   "optimiser above 32 concurrent sequences (2503.01840: 1.38x at batch 64).")
SPEC_NONE = basis("platform-choice", "vllm.json speculative_methods",
                  "Off unless a draft head is registered: EAGLE-3 needs one (chart engine.speculative.draftModel); the "
                  "catalogue has none yet.")

# Gateway lanes: the existing service tiers (api/app/adapters/gateway_dataplane.py SHED_ORDER: batch, background,
# standard, priority shed first to last) and the InferenceObjective priority the llm-d pool gets for them. At GIE
# v1.0.0, a higher priority is served first and only priority < 0 is sheddable (gateway.json inference_objective).
LANES = {
    "priority": {"objective_priority": 10, "sheddable": False},
    "standard": {"objective_priority": 0, "sheddable": False},
    "background": {"objective_priority": -1, "sheddable": True},
    "batch": {"objective_priority": -2, "sheddable": True},
}
LANE_BASIS = basis("engine-source", "gateway.json inference_objective.v1.0.0 (pkg/epp/requestcontrol/director.go:166-180)",
                   "Priority >= 0 bypasses the saturation check; < 0 is dropped first when the pool is saturated. The "
                   "numbers themselves (10, 0, -1, -2) are platform choices; 10 is what manifests.llmd_objects already uses.")
_V030 = "gateway.json llm_d_plugins.v0.3.0"
_GIE = "gateway.json epp_config.v1.0.0.in_tree_plugins"


def _scorer(name: str, weight: int, note: str = "") -> dict:
    plugins = facts.load("gateway")
    v030 = plugins["llm_d_plugins"]["v0.3.0"]["plugins"]
    gie = plugins["epp_config"]["v1.0.0"]["in_tree_plugins"]["value"]
    if name in v030:
        src = f"{_V030}.plugins.{name} ({v030[name]['source']})"
    elif name in gie:
        src = f"{_GIE}.{name} ({gie[name]['source']})"
    else:
        raise KeyError(f"{name} is not a plugin at llm-d v0.3.0 / GIE v1.0.0")
    return {"plugin": name, "weight": weight, "basis": basis("platform-choice", src,
            note or "Plugin type exists at the pinned llm-d v0.3.0 / GIE v1.0.0; the weight is a platform choice "
                    "(the reference pool uses prefix 3, KV utilisation 2, queue 2).")}


def _lane(tier: str, scorers: list[dict] | None, note: str = "") -> dict:
    return {"tier": tier, **LANES[tier], "basis": LANE_BASIS, "scorers": scorers, "note": note}


REFERENCE_SCORERS = lambda: [_scorer("prefix-cache-scorer", 3), _scorer("kv-cache-utilization-scorer", 2), _scorer("queue-scorer", 2)]


def _quant(rule: str) -> dict:
    return {"rule": rule, "basis": basis("paper", "2411.02355",
            "W4A16 is the most cost-efficient for synchronous (one-at-a-time) serving; W8A8 dominates under continuous "
            "batching (p1). FP8 W8A8 is essentially lossless (p2); INT8 W8A8 loses 1-3% per task (p2). INT8 W8A8 "
            "(SmoothQuant 2211.10438) where the GPU has no FP8.")}


def _preset(key, title, description, prompt, output, rpm, ttft, itl, slo_basis, flags, lane, spec, model, engine_note=None,
            options=None):
    return {"workload": key, "title": title, "description": description,
            "load": {"prompt_tokens": prompt, "output_tokens": output, "requests_per_minute": rpm,
                     "basis": basis("platform-choice", "docs/INFERENCE-OPTIMISER.md", "Typical shape of the workload; "
                                    "override with the project's own numbers (gateway analytics).")},
            "slo": {"ttft_p95_ms": ttft, "itl_p95_ms": itl, "basis": slo_basis},
            "engine": {"value": "vllm", "basis": basis("platform-choice", "api/app/config.py VLLM_VERSION v0.35.0",
                       engine_note or "vLLM is the platform's pinned, deployable engine (vllm-endpoint chart)."),
                       "options": options or []},
            "precision_rule": _quant("continuous batching on Hopper/Blackwell -> FP8 W8A8 (FP8_DYNAMIC); expected "
                                     "concurrency <= 2 (synchronous) -> W4A16; no FP8 hardware -> INT8 W8A8 (SmoothQuant)"),
            "flags": flags, "speculative": spec, "gateway": lane, "default_model": model}


def presets() -> dict[str, dict]:
    """The seven presets (built from the facts on each call, so every reference is checked against them)."""
    long_ctx = v("model", "engine-default", _src("vllm", "max_model_len"),
                 "The model's own maximum context from its config (models.json max_context).")
    out = {
        "chat": _preset(
            "chat", "Interactive chat", "Assistants and chat UIs: short prompts, streamed answers, people waiting.",
            1000, 300, 60, 450, 40, MLPERF_INTERACTIVE,
            {"max_num_seqs": MAX_SEQS_PLATFORM, "max_num_batched_tokens": BATCHED_ENGINE, "enable_chunked_prefill": CHUNKED_ON,
             "enable_prefix_caching": PREFIX_ON, "kv_cache_dtype": KV_FP8, "max_model_len": CONTEXT_PLATFORM},
            _lane("standard", REFERENCE_SCORERS()),
            {"method": None, "basis": SPEC_NONE},
            v("llama-3.1-8b-instruct", "platform-choice", "api/app/catalogue.py", "General chat, 8B: the usual first model.")),
        "rag": _preset(
            "rag", "Retrieval-augmented generation", "Answers grounded in retrieved passages: long prompts, shared system "
            "prompt, answers that quote the context.",
            4000, 400, 60, 2000, 100, basis("platform-choice", "docs/MEASUREMENTS.md (RAG)", "Long prompts make the "
            "interactive 450 ms TTFT unrealistic; the gateway default objective (2 s TTFT, 100 ms ITL) applies."),
            {"max_num_seqs": MAX_SEQS_PLATFORM, "max_num_batched_tokens": BATCHED_ENGINE, "enable_chunked_prefill": CHUNKED_ON,
             "enable_prefix_caching": v(True, "paper", "2403.19708", "Reusing the KV of a shared prefix cuts TTFT (CachedAttention: "
                                        "up to 87% lower TTFT on multi-turn, p1); vLLM's prefix cache is on by default."),
             "kv_cache_dtype": KV_FP8, "max_model_len": CONTEXT_PLATFORM},
            _lane("standard", REFERENCE_SCORERS(), "Prefix-cache affinity first: requests sharing a system prompt and "
                  "documents land where their prefix is cached."),
            {"method": "ngram", "num_speculative_tokens": 3, "basis": SPEC_NGRAM},
            v("llama-3.1-8b-instruct", "platform-choice", "models.json llama-3.1-8b-instruct max_context 131072",
              "128K context for retrieved passages.")),
        "agents": _preset(
            "agents", "Agents and multi-turn tools", "Tool-calling loops: each turn resends a growing conversation, so "
            "the prefix is shared turn to turn.",
            6000, 250, 60, 450, 40, MLPERF_INTERACTIVE,
            {"max_num_seqs": MAX_SEQS_PLATFORM, "max_num_batched_tokens": BATCHED_ENGINE, "enable_chunked_prefill": CHUNKED_ON,
             "enable_prefix_caching": v(True, "paper", "2403.19708", "Multi-turn reuse of the conversation's KV: up to "
                                        "87% lower TTFT and 7.8x prefill throughput (CachedAttention, p1)."),
             "kv_cache_dtype": KV_FP8, "max_model_len": CONTEXT_PLATFORM},
            _lane("priority", REFERENCE_SCORERS() + [_scorer("session-affinity-scorer", 2,
                  "session-affinity-scorer exists at llm-d v0.3.0 (no parameters): keeps a session's turns on the replica "
                  "that holds its prefix. Weight 2 is a platform choice.")],
                  "Agents wait on each step, so the lane is priority (served first, never shed)."),
            {"method": "ngram", "num_speculative_tokens": 3, "basis": SPEC_NGRAM},
            v("llama-3.3-70b-instruct", "platform-choice", "api/app/catalogue.py", "Tool calling over long, multi-step "
              "conversations favours the larger model."),
            options=[{"engine": "sglang", "version": facts.engine_version("sglang")["version"],
                      "basis": basis("paper", "2312.07104", "RadixAttention reuses KV across shared prefixes automatically "
                                     "(SGLang: up to 6.4x throughput, p1); matching is per token at page_size 1 "
                                     "(sglang.json radix_cache_match)."),
                      "limits": "The chart runs SGLang with the core settings only (engine.runtime: sglang) and refuses "
                                "SGLang speculative decoding, LoRA, the streamer, multi-node and tracing; not offered in "
                                "the console wizard."}]),
        "batch": _preset(
            "batch", "Batch and offline", "Large jobs with a completion window, no one waiting on a token.",
            1000, 500, 600, None, None, basis("platform-choice", "docs/MEASUREMENTS.md (Batch, offline)",
                                              "No per-token objective: judged on tokens/s per GPU, cost per 1M tokens and "
                                              "the 24-hour completion window."),
            {"max_num_seqs": MAX_SEQS_ENGINE, "max_num_batched_tokens": v("2x engine default", "engine-source",
                 "vllm.json args.max_num_batched_tokens default_rule (arg_utils.py:3232-3297)",
                 "Twice vLLM's own value, which is what --performance-mode throughput does when the flag is unset: 16384 "
                 "on H100/H200, 32768 on B200."),
             "enable_chunked_prefill": CHUNKED_ON, "enable_prefix_caching": PREFIX_ON, "kv_cache_dtype": KV_FP8,
             "max_model_len": CONTEXT_PLATFORM},
            _lane("batch", [_scorer("queue-scorer", 1), _scorer("kv-cache-utilization-scorer", 1)],
                  "Sheddable (priority -2): interactive lanes win under saturation; the batch queue retries."),
            {"method": None, "basis": SPEC_OFF_BATCH},
            v("llama-3.3-70b-instruct", "platform-choice", "api/app/catalogue.py", "Quality per token matters more than "
              "latency; FP8 70B on one H200 is the cost sweet spot to check with GuideLLM.")),
        "code": _preset(
            "code", "Code assistants", "Completion and edit requests from IDEs: latency-sensitive, outputs copy the code "
            "being edited.",
            2000, 400, 60, 450, 40, MLPERF_INTERACTIVE,
            {"max_num_seqs": MAX_SEQS_PLATFORM, "max_num_batched_tokens": BATCHED_ENGINE, "enable_chunked_prefill": CHUNKED_ON,
             "enable_prefix_caching": PREFIX_ON, "kv_cache_dtype": KV_FP8, "max_model_len": CONTEXT_PLATFORM},
            _lane("priority", REFERENCE_SCORERS()),
            {"method": "ngram", "num_speculative_tokens": 3, "basis": SPEC_NGRAM},
            v("qwen2.5-7b-instruct", "platform-choice", "api/app/catalogue.py", "Catalogue description: general chat "
              "and code, 7B.")),
        "long_context": _preset(
            "long_context", "Long context", "Whole documents or repositories in the prompt (tens of thousands of tokens).",
            32000, 500, 10, 6000, 175, MLPERF_405B_SERVER,
            {"max_num_seqs": MAX_SEQS_PLATFORM, "max_num_batched_tokens": BATCHED_ENGINE, "enable_chunked_prefill": v(
                True, "paper", "2403.02310", "Chunked prefill keeps decodes flowing while a long prompt is prefilled "
                "(Sarathi-Serve: 2.6x serving capacity for Mistral-7B, p1); on by default in vLLM."),
             "enable_prefix_caching": PREFIX_ON, "kv_cache_dtype": KV_FP8, "max_model_len": long_ctx},
            _lane("standard", [_scorer("kv-cache-utilization-scorer", 3), _scorer("prefix-cache-scorer", 2), _scorer("queue-scorer", 1)],
                  "KV headroom first: one long sequence can fill a replica's cache."),
            {"method": None, "basis": basis("platform-choice", "vllm.json speculative_methods",
                                            "Off by default: decode is a small share of a long-prompt request.")},
            v("llama-3.1-8b-instruct", "platform-choice", "models.json max_context", "128K context in the catalogue at the "
              "lowest KV cost per token among the 128K models.")),
        "embeddings": _preset(
            "embeddings", "Embeddings and reranking", "Vectors for search and RAG: no generation, many short requests.",
            512, 0, 1200, None, None, basis("platform-choice", "docs/MEASUREMENTS.md (Embeddings, rerank)",
                                            "No target yet: measured as requests/s and end-to-end latency p95."),
            {"max_num_seqs": MAX_SEQS_PLATFORM, "max_num_batched_tokens": BATCHED_ENGINE,
             "enable_chunked_prefill": v(None, "engine-default", _src("vllm", "enable_chunked_prefill"),
                                         "Not passed: resolves to False for encoder-only pooling models."),
             "enable_prefix_caching": v(None, "engine-default", _src("vllm", "enable_prefix_caching"),
                                        "Not passed: follows the model's support (no KV cache for encoder-only models)."),
             "kv_cache_dtype": v(None, "engine-default", _src("vllm", "kv_cache_dtype"), "No KV cache."),
             "max_model_len": v(8192, "engine-source", "models.json bge-m3 max_context (model card: 8192 usable tokens)")},
            _lane("standard", None, "The shared llm-d tier serves chat models only; embeddings run on a dedicated "
                  "endpoint behind its Service."),
            {"method": None, "basis": basis("engine-source", "vllm.json speculative_config", "No decoding to speculate.")},
            v("bge-m3", "platform-choice", "api/app/products/inference/catalogue.py", "The catalogue's embedding model."),
            engine_note="vLLM serves encoder-only models with its pooling runner; the platform's serverless pool already "
                        "serves bge-m3."),
    }
    return out


def get(workload: str) -> dict:
    p = presets()
    if workload not in p:
        raise KeyError(workload)
    return p[workload]
