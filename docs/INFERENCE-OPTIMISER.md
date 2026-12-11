# Inference optimiser (stage 1: API)

The optimiser turns a workload description into a deployable serving configuration for AI Cloud: model, engine,
precision, engine flags, KV-cache sizing, replicas, price, gateway lane, quantisation recipe and quality gate. Every
number it returns carries a **basis**, one of:

| Kind | Meaning |
|---|---|
| `engine-default` | The pinned engine's own default (vLLM v0.35.0, SGLang v1.0.0); the platform leaves it as is or passes the same value. |
| `engine-source` | Derived from the engine's or gateway's source at the pinned tag (file and line in the `ref`). |
| `paper` | A published result; `ref` is the arXiv id, and `facts/papers.json` holds the quote and page. |
| `benchmark` | A public benchmark's rule (MLPerf Inference). |
| `platform-choice` | A decision of this platform, labelled as such, with the reason in `note`. |

Code: `api/app/products/optimiser/` (`facts.py`, `kv.py`, `sizing.py`, `presets.py`, `quantize.py`, `recommend.py`,
`routes.py`). Facts: `api/app/products/optimiser/facts/*.json`. Tests: `api/tests/test_optimiser.py`. The console
screens are a later stage.

## Workflow

```
workload ─► recommend ─► size & price ─► quantize & gate ─► deploy & route ─► measure & tune
   ▲                                                                              │
   └──────────────── loop 2: workload shape changes (gateway analytics) ──────────┤
                     loop 1: flags and replicas (engine metrics, GuideLLM) ◄──────┘
```

1. **Workload.** Pick one of seven presets (`GET /v1/optimiser/workloads`) and override load, SLO, model or GPU.
2. **Recommend.** `POST /v1/optimiser/recommend?project_id=` chooses a model (preset default or the one asked for),
   GPU (the lowest estimated cost per million output tokens among H100, H200, B200 unless given), precision, engine and
   flags.
3. **Size and price.** KV budget, tokens held and concurrent sequences per replica (formula below); replicas from
   the planner's throughput model and from expected concurrency (Little's law); cost from the BillingAdapter rate
   (`gpu.<GPU>.serving`). No rate: `cost_per_mtok` is null with a reason. Throughput is an estimate until a GuideLLM
   run replaces it (`perf/guidellm`).
4. **Quantize and gate.** For FP8, INT8 or INT4 the response holds the exact llm-compressor 0.15.0 recipe and the
   lm-eval v0.4.9 commands of the quality gate (`perf/lm_eval/tasks.yaml`). Onboarding's quantise step records the
   same recipe (`inference/onboarding.py`).
5. **Deploy and route.** `POST /v1/optimiser/apply?project_id=` creates the deployment through `POST /v1/deployments`
   with the recommended `engine_settings` (rendered through the vllm-endpoint chart) and speculative decoding; the
   gateway lane and scorers come with the recommendation.
6. **Measure and tune.** Two loops. **Loop 1** (fast, per deployment): engine metrics through the telemetry adapter:
   inter-token latency, speculative acceptance rate (`GET /v1/deployments/{id}/metrics`), cache hit rate and cache
   savings (`GET /v1/inference/cache-stats`); adjust flags and replicas, then a GuideLLM run confirms the throughput.
   **Loop 2** (slow, per workload): the gateway's analytics (`GET /v1/gateway/analytics`) show the real prompt and
   output lengths, rate and goodput; when they drift from the preset, re-run recommend with the measured numbers.

## Presets

| Workload | Load (prompt / output / rpm) | SLO p95 TTFT / ITL | Engine | Precision | Key flags | Speculative | Lane and scorers | Default model |
|---|---|---|---|---|---|---|---|---|
| chat | 1000 / 300 / 60 (P) | 450 / 40 ms (B: MLPerf interactive) | vLLM (P) | rule (paper 2411.02355) | max_num_seqs 256 (P), chunked prefill on (ED), prefix caching on (ED), KV fp8 (P), max_model_len 32768 (P), max_num_batched_tokens unset (ED) | off (P: no registered draft head) | standard, priority 0 (ES); prefix 3, KV 2, queue 2 (plugins ES, weights P) | Llama 3.1 8B Instruct (P) |
| rag | 4000 / 400 / 60 (P) | 2000 / 100 ms (P: platform default) | vLLM (P) | rule | as chat; prefix caching on (paper 2403.19708) | ngram 2..5 (P) | standard, 0 | Llama 3.1 8B Instruct |
| agents | 6000 / 250 / 60 (P) | 450 / 40 ms (B) | vLLM (P); SGLang option (paper 2312.07104) | rule | as rag | ngram (P) | priority, 10 (ES rule, value P); + session-affinity-scorer 2 | Llama 3.3 70B Instruct |
| batch | 1000 / 500 / 600 (P) | none (P: judged on tokens/s, cost, 24 h window) | vLLM (P) | rule | max_num_seqs 1024 (ED on 70 GiB+), max_num_batched_tokens 2x vLLM's default (ES: what `--performance-mode throughput` does) | off (paper 2503.01840: speculation pays at low batch) | batch, -2, sheddable (ES); queue 1, KV 1 | Llama 3.3 70B Instruct |
| code | 2000 / 400 / 60 (P) | 450 / 40 ms (B) | vLLM (P) | rule | as chat | ngram (P) | priority, 10 | Qwen2.5 7B Instruct |
| long_context | 32000 / 500 / 10 (P) | 6000 / 175 ms (B: MLPerf Llama 3.1 405B server) | vLLM (P) | rule | chunked prefill on (paper 2403.02310), max_model_len = model's (ED) | off (P) | standard, 0; KV 3, prefix 2, queue 1 | Llama 3.1 8B Instruct |
| embeddings | 512 / 0 / 1200 (P) | none (P) | vLLM (P) | BF16 as shipped (P) | engine defaults (ED); max_model_len 8192 (ES: model's context) | n/a | standard, 0; no scorers | BGE-M3 |

P platform-choice, ED engine-default, ES engine-source, B benchmark. The full value, `ref` and `note` of each entry is
in the `/v1/optimiser/workloads` response.

Rules that apply on top of a preset (`recommend.py`):
- **Speculative decoding** is off for batch and when expected concurrency exceeds 32 (EAGLE-3, arXiv 2503.01840:
  the speed-up falls as batch size grows). The chart refuses speculative decoding with SGLang.
- **Precision** (arXiv 2411.02355): continuous batching on Hopper/Blackwell -> FP8 W8A8 (`FP8_DYNAMIC`, essentially
  lossless); expected concurrency <= 2 -> W4A16 (most cost-efficient for synchronous serving); no FP8 Tensor Cores
  -> INT8 W8A8 (SmoothQuant, arXiv 2211.10438). Models shipped in MXFP4 (gpt-oss) stay MXFP4. Embedding models stay BF16.
- **Engine**: vLLM by default (the platform's pinned, deployable engine). SGLang is offered as an option for agents
  (RadixAttention, arXiv 2312.07104), within the chart's SGLang limits (no LoRA, speculative, multi-node).
  TensorRT-LLM gets an `extra_llm_api_options` YAML and a `trtllm-serve` command, labelled **"export only — not
  deployable by this platform yet (NIM objects hardcode engine vllm)"**.
- **SLO lanes**: priority 10, standard 0, background -1, batch -2. At GIE v1.0.0 only priority < 0 can be shed under
  saturation; 0 is never shed (`pkg/epp/requestcontrol/director.go:168-172`). The numbers are platform choices.
- **Scorers** are validated against the plugins registered at llm-d v0.3.0 and GIE v1.0.0 (`facts/gateway.json`).

## KV-cache formula

Per token, per attention layer, per tensor-parallel rank (vLLM v0.35.0):

```
bytes = max(1, kv_heads // TP) x 2 (K and V) x head_dim x dtype bytes          # GQA/MHA (config/model.py:1919-1929)
bytes = (kv_lora_rank + qk_rope_head_dim) x dtype bytes                         # MLA, not split by TP
```

- Above TP = KV heads, vLLM replicates heads, so the per-GPU cost stops falling; the TP choice prefers TP <= KV heads.
- Sliding-window layers hold at most the window (`v1/core/single_type_kv_cache_manager.py:1106-1135`): gpt-oss holds
  128 tokens in its 12 sliding layers, so each further token costs only the 12 full-attention layers.
- Encoder-only models (embeddings, rerankers) have no KV cache.
- FP8 KV halves BF16. NVFP4 KV is modelled for TensorRT-LLM only: ceil(e/2) + ceil(e/16) bytes for e elements.
- `kv.py` reproduces `kv_bytes_per_token_bf16` for every model in `facts/models.json` (tested).

## Sizing rule

```
weights_gb        = parameters x bytes per parameter (bf16 2, fp8 1, w8a8_int8 1, w4a16 0.5 + 2/128, nvfp4 0.5, mxfp4 0.55)
kv_per_gpu_gb     = HBM x gpu_memory_utilization - weights_gb / (TP x PP) - 4 GB activation reserve
kv_budget_gb      = kv_per_gpu_gb x TP x PP
tokens_held       = kv_per_gpu_gb x 1e9 / (full-attention layers x per-layer bytes)
max_concurrent    = kv_per_gpu_gb x 1e9 / KV bytes of one sequence of prompt + output tokens
TP                = smallest of 1, 2, 4, 8 (TP <= KV heads first) whose replica holds the target concurrency
replicas          = max(throughput replicas, ceil(expected concurrency / min(max_concurrent, max_num_seqs)))
expected concurrency = rpm / 60 x (TTFT + output tokens x ITL)                  # Little's law at the objective
```

- HBM: H100 80 GB, H200 141 GB (NVIDIA product briefs), B200 180 GB (DGX B200 datasheet: 1,440 GB across 8 GPUs).
- `gpu_memory_utilization` is the chart's: 0.90, 0.92 at TP >= 4 (a headroom choice; vLLM's own default is 1.0 or
  0.92, `vllm/config/cache.py`). vLLM gives the KV cache what is left of that fraction after profiling
  (`v1/worker/gpu_worker.py:837-849`).
- The 4 GB per-GPU activation reserve (activations, CUDA graphs, non-torch memory) is a **platform assumption** until a
  profile run replaces it; the engine logs the exact KV memory it got.
- Throughput replicas use the planner's model (`planner.replica_tokens_per_second`), an **estimate until a GuideLLM
  run**.
- `POST /v1/deployments/plan` returns the same calculation as `kv` for vLLM deployments of models in `models.json`.

## API

| Route | Roles | Request | Response |
|---|---|---|---|
| `GET /v1/optimiser/workloads` | any signed-in user | – | `items`: the seven presets with every basis; `basis_kinds` |
| `POST /v1/optimiser/recommend?project_id=` | project_admin, developer (create on inference); viewer and inference_user 403 | `workload`, optional `model`, `gpu` (H100/H200/B200), `slo{ttft_p95_ms, itl_p95_ms}`, `rpm`, `prompt_tokens`, `output_tokens`, `context` | `load`, `slo`, `candidates`, `recommended{engine, model, gpu, precision, flags[], speculative, sizing, cost, gateway, quantization{recipe, eval_plan}, trtllm_export}`, `alternatives`, `warnings`, `verified_against` |
| `POST /v1/optimiser/apply?project_id=` | as recommend | recommend's fields plus `name`, `tier` (dedicated/shared) | 201 `{deployment, recommendation}`; 422 `quantise_first` for INT8/INT4/NVFP4, `not_deployable` outside the model library |

Recommend stores nothing. Apply recomputes the recommendation server-side (never trusts a client's flags), creates
the deployment through the deploy route and audits `optimiser.apply` with names and numbers only. Engine settings
(`max_num_seqs`, `max_num_batched_tokens`, `kv_cache_dtype`, `max_model_len`) are also accepted directly by
`POST /v1/deployments/plan` and `POST /v1/deployments` for dedicated and shared vLLM deployments, validated against
vLLM's choices and the model's context.

## Mock and real

| Piece | Mock (AUTH_MODE=mock, tests) | Real |
|---|---|---|
| Prices | MockBilling rate card (GPU-hour H100 2.60, H200 3.50, B200 5.00 USD) | The billing platform through the BillingAdapter; not connected -> null with a reason |
| Throughput | Planner model | GuideLLM run (`perf/guidellm`) |
| Engine metrics | MockTelemetry, deterministic per deployment | Prometheus: `vllm:inter_token_latency_seconds`, `vllm:spec_decode_*_total` |
| Quantisation | Onboarding records the recipe | The recipe runs as a job on the GPU staging cluster |
| Quality gate | Onboarding's mock gate | `lm_eval` commands from `eval_plan`, compared by `perf/lm_eval/compare.py` |

## Verified against

| Repository | Tag | Commit |
|---|---|---|
| vllm-project/vllm | v0.35.0 | 4cc0dd4cb95e |
| sgl-project/sglang | v1.0.0 | 168f85b3a1d8 |
| NVIDIA/TensorRT-LLM | v1.3.0 | c66df86d8aab |
| vllm-project/llm-compressor | 0.15.0 | 04546e051252 |
| vllm-project/compressed-tensors | 0.20.1 | 1e87f83c5447 |
| EleutherAI/lm-evaluation-harness | v0.4.9 | 452749513f81 |
| kubernetes-sigs/gateway-api-inference-extension | v1.0.0 (platform pin); v1.6.2 (latest seen) | ffea26329a16; 50872e0605d8 |
| llm-d/llm-d-inference-scheduler | v0.3.0 (platform pin); v1.1.0 (latest seen) | 18890197903e; 16d145f30786 |
| LMCache/LMCache | v0.5.9 | 1f3b3a4732d9 |

Model shapes come from each model's `config.json` on Hugging Face (`facts/models.json`, URL per model). Full commits
are in the facts files; `api/tests/test_optimiser.py` checks every facts file names its tag and commit and every fact
its source.

## Papers

| arXiv | Title | Used for |
|---|---|---|
| 2309.06180 | Efficient Memory Management for LLM Serving with PagedAttention | KV-cache blocks |
| 2305.13245 | GQA | KV heads |
| 1911.02150 | Fast Transformer Decoding: One Write-Head is All You Need | MQA |
| 2405.04434 | DeepSeek-V2 | MLA latent KV |
| 2411.02355 | "Give Me BF16 or Give Me Death"? Accuracy-Performance Trade-Offs in LLM Quantization | precision rule |
| 2211.10438 | SmoothQuant | INT8 W8A8 |
| 2210.17323 | GPTQ | W4A16, W8A8 weights |
| 2306.00978 | AWQ | W4A16 alternative |
| 2403.02310 | Sarathi-Serve | chunked prefill |
| 2403.19708 | CachedAttention | prefix caching for multi-turn |
| 2312.07104 | SGLang | RadixAttention option for agents |
| 2503.01840 | EAGLE-3 | speculative decoding off at large batch |
| 2401.10774 | Medusa | speculative decoding background |
| 2401.09670 | DistServe | P/D disaggregation background |
| 2407.00079 | Mooncake | KV-centric disaggregation background |
| 2406.18665 | RouteLLM | model routing background |
| 2412.19437 | DeepSeek-V3 | MLA, MTP background |
| 2501.01005 | FlashInfer | attention backends |
| 2407.08608 | FlashAttention-3 | attention backends |

## Console

**Build › Model registry › Inference optimiser** (`/p/<project>/registry?tab=optimiser`, also `/optimiser`). The nav
keeps its 16 entries (docs/REDESIGN.md), so the optimiser is a tab beside onboarding runs, which run its quantisation
recipe. Six steps: workload preset, objectives and load, recommendation, quantise and gate, apply (developers and
project admins only, as the API requires), measure on the deployment page (speculative acceptance, TTFT, ITL, cache
hit rate). Test ids: `opt-workload-<key>`, `opt-recommend`, `opt-recommendation`, `opt-engine`, `opt-flags`,
`opt-sizing`, `opt-cost`, `opt-lane`, `opt-alternatives`, `opt-candidates`, `opt-recipe`, `opt-eval-plan`,
`opt-trtllm`, `opt-apply-name`, `opt-apply`, `opt-apply-link`, `opt-measure-link`. Walked in
docs/TEST-SCENARIO.md D3 18b-18e.

The InferenceObjective the llm-d pool renders is `inference.networking.x-k8s.io/v1alpha2`, GIE v1.0.0's own
(apix/v1alpha2/zz_generated.register.go:31,34).

## Not yet

- Real throughput: replicas and cost per million tokens are estimates until a GuideLLM run on the hardware.
- SGLang and TensorRT-LLM deployments through apply (SGLang is a chart values option; TensorRT-LLM is export only).
