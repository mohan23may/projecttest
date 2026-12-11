# Measurements

The measure that fits each AI workload, how the platform computes it, where the number comes from, and the target
band it is judged against. The same guidance table is in the console's Guide panel (`web/lib/measures.ts`) on the
pages that report these measures.

Each target band is one of two kinds:

- **Programme target.** Our own target. It comes from `perf/guidellm/targets.yaml`, the fleet targets in
  `api/app/config.py` or an insight threshold in `api/app/finetuning/measures.py`. Product signs these off, and
  several are placeholders until the first P1 run on staging GPUs.
- **Industry reference.** A published figure, given for comparison. **Verified** means it was checked against the
  publisher's text or a search result quoting it. **Unverified** means it is from memory or a secondary source and
  needs checking before anyone cites it.

None of these measures reads a prompt, a completion or a dataset row. Usage is read through the MeteringAdapter and
amounts through the BillingAdapter. The console only formats numbers the API returns.

## Guidance by workload

| Workload | Measure | Formula | Source | Target band | Kind |
|---|---|---|---|---|---|
| Interactive chat, agents | TTFT p95 | 95th percentile of (first token time − request time) | Gateway records; `vllm:time_to_first_token_seconds` | ≤ 2 s (placeholder) | Programme (`targets.yaml` defaults) |
| | TTFT p99 | 99th percentile of TTFT | MLPerf rule | ≤ 450 ms interactive; ≤ 2 s server | Industry, verified ([MLPerf Inference v5.0, Llama 2 70B](https://mlcommons.org/?p=2670)) |
| | ITL p95 | 95th percentile of the gaps between streamed tokens | Gateway records; `vllm:inter_token_latency_seconds` | ≤ 100 ms (placeholder) | Programme (`targets.yaml` defaults) |
| | TPOT | (e2e − TTFT) ÷ (output tokens − 1) | `vllm:request_time_per_output_token_seconds` | ≤ 40 ms interactive; ≤ 200 ms server | Industry, verified (MLPerf v5.0) |
| | Goodput | requests within the TTFT and TPOT objective ÷ all requests, refusals included | Gateway records and the objective in force | ≥ 99% (proposed) | Programme |
| RAG | TTFT p95 with retrieval | retrieval latency + TTFT, 95th percentile | Gateway records; retrieval search timing | ≤ 4 s (placeholder) | Programme (`targets.yaml` `p1-rag`) |
| | Prompt cache hit rate | cached prompt tokens ÷ all prompt tokens | Gateway records; vLLM prefix cache | Reported per workload, not gated | Programme (P4) |
| Batch, offline | Output tokens/s per GPU | output tokens ÷ seconds ÷ GPUs | Gateway records; GPU count from DCGM | ≥ 2,500 tok/s per endpoint (placeholder) | Programme (`p1-generation`) |
| | Cost per 1M tokens | billed amount ÷ (tokens ÷ 10⁶) | BillingAdapter rate card | Under the price floor at 50% utilisation | Programme (P2, `perf/economics/cost_per_mtok.py`) |
| | Completion window | time from submission to the last result | Batch job timestamps | Within 24 hours | Industry, unverified (common batch API service level) |
| Embeddings, rerank | Requests per second | requests ÷ seconds at the measured load | Gateway records | Sized per deployment; no target yet | Programme (gap) |
| | Latency p95 | 95th percentile end-to-end | Gateway records; `vllm:e2e_request_latency_seconds` | No target yet | Programme (gap) |
| Fine-tuning | MFU | k·N·tokens/s ÷ (GPUs × peak dense BF16) | Trainer logs; the GPU peak catalogue below | Insight below 35% full, 30% LoRA, 25% QLoRA | Programme (rule of thumb) |
| | MFU at scale | as above | Published pre-training runs | 38–43% BF16 on up to 16K H100 (Llama 3 405B) | Industry, verified ([arXiv 2407.21783](https://arxiv.org/abs/2407.21783)) |
| | MFU at scale | as above | Published pre-training runs | 46.2% (PaLM 540B on TPU v4) | Industry, unverified (from memory) |
| | Tokens/s per GPU | trained tokens ÷ productive seconds ÷ GPUs | Trainer logs | Compared across a project's runs | Programme |
| | Goodput | productive seconds ÷ wall seconds since submission | Trainer logs; job timestamps | Insight when checkpoints exceed 5% of running time, queueing 20% of wall time, or start-up 10% of running time | Programme |
| | Cost per run, per 1M training tokens | GPU-hours × rate card; ÷ (trained tokens ÷ 10⁶) | BillingAdapter | Within the launch estimate | Programme |
| | Eval win rate | judge wins ÷ all judged pairs, against the base model | Evaluation judge | At or above the run's minimum | Programme |
| GPU fleet | Allocation | GPU-hours held ÷ GPU-hours available | Platform allocation records | ≥ 85% | Programme (`FLEET_TARGET_ALLOCATION_PCT`) |
| | Utilisation | SM-active GPU-hours ÷ GPU-hours held | `DCGM_FI_PROF_SM_UTIL_RATIO` (dcgm-exporter 4.10.0; formerly `DCGM_FI_PROF_SM_ACTIVE`) | ≥ 70% | Programme (`FLEET_TARGET_UTILISATION_PCT`) |
| | Idle cost | (held − busy GPU-hours) × rate card | DCGM and BillingAdapter | Release below 5% busy; rightsize between 5% and 20% | Programme (docs/FLEET.md) |
| | Tokens and revenue per GPU-hour | tokens ÷ GPU-hours; token revenue ÷ GPU-hours | Gateway records; BillingAdapter | Above the GPU's rental price | Programme (section 14.6) |

## Training measures

`GET /v1/workloads/fine-tunes/{id}/measures?project_id=` serves one run. `GET /v1/workloads/fine-tuning/compare?project_id=&limit=`
serves a project's runs on the same measures. The code is `api/app/finetuning/measures.py`, mirrored in
`web/artifact/api/measures.ts`.

- **Tokens per second.** Trained tokens ÷ productive seconds.
  - Trained tokens = Σ(`tokens_per_second` × `step_time_s` × steps since the previous logged point).
  - Productive seconds = Σ(`step_time_s` × steps).
  - The per-GPU figure divides by the GPU count. The recent rate and the step time use the last 5 logged points.
- **MFU (model FLOPs utilisation).** MFU = k · N · tokens/s ÷ (GPUs × peak dense BF16 FLOP/s), where N is the base
  model's parameter count. The value of k depends on the method:
  - **Full fine-tuning, k = 6.** The forward pass is 2N per token and the backward pass 4N (Kaplan et al. 2020; the MFU
    definition is from the PaLM paper, Chowdhery et al. 2022).
  - **LoRA and QLoRA, k = 4.** The frozen base needs activation gradients but no weight gradients, so the backward pass
    is about 2N. The adapter's own FLOPs, under 1% of N, are ignored. This is an approximation.
  - **DPO, add 2.** This covers the frozen reference model's forward pass.
  - **QLoRA** dequantises 4-bit weights. That cost is overhead, so QLoRA's MFU reads lower for the same useful work.
  - **What is left out.** Attention FLOPs (about 12 · layers · hidden · sequence per token) and recomputation from
    gradient checkpointing are not counted. This is therefore model FLOPs utilisation, not hardware FLOPs
    utilisation, and it reads lower than tools that count attention.
  - **GRPO (RFT)** spends most of each step generating rollouts. Its MFU is low by design and raises a
    `rollout_bound` note rather than a warning.
- **Goodput.** Productive seconds ÷ wall seconds, where wall time runs from submission to the end, or to now for a
  live run. The rest of the wall time is broken out as:
  - queueing: submission to start;
  - start-up: the trainer's `startup_s`;
  - checkpoint saves: Σ `checkpoint_save_s`;
  - restarts: Σ `restart_s`, including steps repeated since the last checkpoint;
  - other: evaluation passes, data-loading stalls and logging.
- **GPU utilisation and memory.** These come from the TelemetryAdapter (DCGM) over the job's pods
  (`<job>-.*`) during the run's window:
  - SM active (`DCGM_FI_PROF_SM_UTIL_RATIO`);
  - GPU util (`DCGM_FI_DEV_GPU_UTIL_RATIO`);
  - tensor pipe active;
  - memory used;
  - per-GPU power and temperature.
- **ETA.** Remaining steps × recent step time + remaining checkpoint saves × mean save time.
- **Cost.** GPU-seconds × the organisation's `gpu.<type>.training` price from the BillingAdapter. Cost per 1M
  training tokens = cost so far ÷ (trained tokens ÷ 10⁶).
- **Insights.** Each insight carries the measured value that triggered it and the threshold it crossed. The
  thresholds are rules of thumb and programme targets, not standards.

  | Code | Fires when | Advice |
  |---|---|---|
  | `low_mfu` | MFU below 35% full, 30% LoRA or 25% QLoRA | Larger micro-batch; sequence packing; drop gradient checkpointing if memory allows |
  | `rollout_bound` | RFT run with MFU under the threshold | Fewer generations or shorter completions; compare reward per GPU-hour |
  | `checkpoint_overhead` | Saves over 5% of running time | Save every *n* steps, sized to bring saves to about 2% |
  | `memory_headroom` | DCGM memory used under 60% | Larger micro-batch or longer sequences |
  | `memory_pressure` | Memory used over 92% | Smaller micro-batch, gradient checkpointing or more GPUs |
  | `input_bound` | SM active under 60% while running | More dataloader workers, pre-tokenise, or stay on one node |
  | `queue_wait` | Queueing over 20% of wall time and over 10 minutes | Reservation, higher-priority queue or fewer GPUs |
  | `restarts` | Any restart | Check node health (Xid errors); checkpoint more often |
  | `startup` | Start-up over 10% of running time | Pre-pulled image and cached weights |

The trainer logs `step_time_s`, `tokens_per_second`, `startup_s`, `checkpoint_save_s` and `restart_s` as numbers,
alongside its loss and reward curves. The mock trainer simulates them consistently:
- start-up takes the smaller of 5% of the run and 10 minutes;
- a save takes its checkpoint size ÷ 1.5 GB/s, plus 4 s;
- one restart happens at about 60% of the way through runs on 8 or more GPUs;
- the step time fills the rest of the run.

The mock's variation (step-time jitter, loss noise, DCGM readings) is seeded from the run, not the job's random id:
`<project>/<output model>/<attempt>`. The same run gives the same throughput, MFU, goodput and telemetry on every read
and on every load of the in-browser demo, which reseeds with new ids each time; a training job's DCGM level is its own,
not the hour's, so it does not move between page loads either.

### GPU peak catalogue

There is one catalogue, `GPU_SPECS` in `api/app/adapters/telemetry.py`, mirrored in `web/artifact/api/gpus.ts`.
Sizing, MFU and fleet power all read it.

| GPU | Dense BF16 TFLOPS | Source | Status |
|---|---|---|---|
| H100 SXM | 989 | NVIDIA H100 datasheet: BF16 Tensor Core 1,979 TFLOPS with sparsity; dense is half | Verified (search result quoting the datasheet) |
| H200 SXM | 989 | NVIDIA H200 product page: BF16 Tensor Core 1,979 TFLOPS with sparsity; dense is half | Verified (search result quoting the page) |
| B200 | 2,250 | NVIDIA HGX B200: 36 PFLOPS FP16/BF16 per 8 GPUs, with sparsity not labelled. The 2.25 PFLOPS dense per GPU is from Lenovo Press LP2226 and secondary write-ups | Unverified |
| L40S | 181 | NVIDIA L40S data sheet: 362 TFLOPS with sparsity | Unverified (from memory) |

A GPU missing from the catalogue has no peak, so its MFU is `null` rather than a guess. The NVIDIA hosts
(`www.nvidia.com`, `images.nvidia.com`) were not reachable from the build environment, so the datasheet PDFs could
not be read directly. Check B200 and L40S against them before anyone quotes an MFU on those GPUs.

## Inference measures

The gateway measures each request itself. `GET /v1/gateway/analytics?project_id=&days=` returns these per day, model,
key and tier, and the AI gateway Overview shows them. The code is `api/app/products/gateway/analytics.py`, mirrored in
`web/artifact/api/analytics.ts`.

| Measure | Field | Formula | vLLM metric |
|---|---|---|---|
| Time to first token | `p50_ttft_ms`, `p95_ttft_ms` | first token time − request time | `vllm:time_to_first_token_seconds` |
| Inter-token latency | `p50_itl_ms`, `p95_itl_ms` | Quantile of the gaps between streamed tokens. Each request stores only a histogram of its gaps (buckets 2, 4, 6, 8, 10, 12, 14, 16, 20, 25, 30, 40, 50, 75, 100, 150, 200, 300, 500, 1000 ms and overflow), never the tokens. The quantile interpolates linearly inside a bucket, as Prometheus `histogram_quantile` does | `vllm:inter_token_latency_seconds` |
| Time per output token | `p50_tpot_ms`, `p95_tpot_ms` | (e2e − TTFT) ÷ (output tokens − 1), per request | `vllm:request_time_per_output_token_seconds` |
| End-to-end latency | `p50_latency_ms`, `p95_latency_ms` | response complete − request | `vllm:e2e_request_latency_seconds` |
| Output speed | `p50_output_tps` | output tokens ÷ e2e seconds, p50 over requests | – |
| Goodput | `goodput`, `slo_met` | requests with TTFT ≤ the objective and, when there are two or more output tokens, TPOT ≤ the ITL objective, ÷ all requests including refusals | – |
| Cost per 1M tokens | `by_model[].cost`, `cost_per_million_tokens`, `cost_basis` | BillingAdapter. Serverless uses token prices; dedicated deployments use GPU time over their window. `mixed` when a model has both | – |

Two further measures come from the engine and the ledger rather than the gateway:

| Measure | Where | Formula | Source |
|---|---|---|---|
| Speculative acceptance rate | `GET /v1/deployments/{id}/metrics` `speculative.acceptance_rate`, `mean_acceptance_length` (deployments with speculative decoding; null otherwise) | accepted draft tokens ÷ draft tokens over the window; mean acceptance length = 1 + accepted ÷ drafts | `vllm:spec_decode_num_accepted_tokens_total`, `vllm:spec_decode_num_draft_tokens_total`, `vllm:spec_decode_num_drafts_total` through the telemetry adapter (vLLM v0.35.0 `vllm/v1/spec_decode/metrics.py:200-208`) |
| Prompt-cache savings | `GET /v1/inference/cache-stats` `saved`, `currency`, `saved_reason` per resource | cached input tokens × (input price − cached input price), prices from the BillingAdapter for the same SKU | MeteringAdapter (`cache_read_input_tokens`); null with a reason when a SKU has no per-token price (dedicated endpoints are billed by GPU time) |

A low acceptance rate means speculative decoding costs more verification work than it saves; the optimiser turns it
off for batch and high concurrency (docs/INFERENCE-OPTIMISER.md).

The server-side vLLM gauges `vllm:kv_cache_usage_perc`, `vllm:num_requests_waiting` and `vllm:num_requests_running`
describe a deployment, not a request. They belong on deployment dashboards and in autoscaling, not in the gateway's
per-request analytics. vLLM's old names `vllm:time_per_output_token_seconds` and
`vllm:gpu_cache_usage_perc` no longer exist, so dashboards and alerts must use the names above.

### Service-level objectives

Goodput is measured against the objective in force for each request. `GET|PUT|DELETE /v1/gateway/slo?project_id=`
sets objectives at three scopes:
- `{"scope": "project", "ttft_ms": 1500, "itl_ms": 60}`;
- `scope: "tier"` with `ref` set to priority, standard, background or batch;
- `scope: "key"` with `ref` set to the API key's id.

Precedence is key, then tier, then project, then the default. The default is `perf/guidellm/targets.yaml`: TTFT
2,000 ms and ITL 100 ms, which are placeholders. Every change is audited (`gateway.slo.set`, `gateway.slo.delete`).
The data is organisation- and project-scoped, and another organisation reads a 404.

The mock data plane simulates each request consistently:
- TTFT;
- one gap per output token, with periodic 4× stalls;
- e2e latency = TTFT + Σ gaps;
- the gap histogram and TPOT derived from the same gaps.

The gateway's percentiles therefore agree with each other.
