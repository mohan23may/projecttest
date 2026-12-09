// The right measure for each AI workload (docs/MEASUREMENTS.md, the same table). Shown in the guide panel on the
// pages that report them. Target bands are either the programme's own (perf/guidellm/targets.yaml, fleet targets,
// rule thresholds), which product signs off, or industry references, marked verified when checked against the
// publisher's own text and unverified otherwise.
export type Basis = "programme" | "industry";
export type Measure = { name: string; formula: string; source: string; target: string; basis: Basis; verified?: boolean; ref?: string };
export type Workload = { key: string; title: string; pages: string[]; measures: Measure[] };

const MLPERF = "MLPerf Inference v5.0, Llama 2 70B";

export const WORKLOADS: Workload[] = [
  { key: "interactive", title: "Interactive chat and agents", pages: ["/gateway", "/playground"], measures: [
    { name: "TTFT p95", formula: "95th percentile of first-token time minus request time", source: "Gateway records; vllm:time_to_first_token_seconds",
      target: "≤ 2 s (placeholder until the first P1 run)", basis: "programme", ref: "perf/guidellm/targets.yaml" },
    { name: "TTFT p99 (reference)", formula: "99th percentile of TTFT", source: "Benchmark rule", target: "≤ 450 ms interactive; ≤ 2 s server",
      basis: "industry", verified: true, ref: MLPERF },
    { name: "ITL p95", formula: "95th percentile of gaps between streamed tokens (histogram quantile)", source: "Gateway records; vllm:inter_token_latency_seconds",
      target: "≤ 100 ms (placeholder)", basis: "programme", ref: "perf/guidellm/targets.yaml" },
    { name: "TPOT (reference)", formula: "(end-to-end − TTFT) ÷ (output tokens − 1)", source: "vllm:request_time_per_output_token_seconds",
      target: "≤ 40 ms interactive; ≤ 200 ms server", basis: "industry", verified: true, ref: MLPERF },
    { name: "Goodput", formula: "requests within the TTFT and TPOT objective ÷ all requests, refusals included", source: "Gateway records and the objective in force",
      target: "≥ 99% (proposed)", basis: "programme" },
  ] },
  { key: "rag", title: "Retrieval-augmented generation", pages: ["/gateway", "/data"], measures: [
    { name: "TTFT p95 with retrieval", formula: "retrieval latency + TTFT, 95th percentile", source: "Gateway records; retrieval search timing",
      target: "≤ 4 s (placeholder)", basis: "programme", ref: "perf/guidellm/targets.yaml p1-rag" },
    { name: "Prompt cache hit rate", formula: "cached prompt tokens ÷ all prompt tokens", source: "Gateway records; vllm prefix cache",
      target: "Reported per workload (P4), not gated", basis: "programme", ref: "perf/README.md P4" },
  ] },
  { key: "batch", title: "Batch and offline generation", pages: ["/gateway", "/deployments"], measures: [
    { name: "Output tokens/s per GPU", formula: "output tokens ÷ seconds ÷ GPUs", source: "Gateway records; DCGM for the GPU count",
      target: "≥ 2,500 tok/s per endpoint (placeholder)", basis: "programme", ref: "perf/guidellm/targets.yaml p1-generation" },
    { name: "Cost per 1M tokens", formula: "billed amount ÷ (tokens ÷ 1,000,000)", source: "BillingAdapter rate card",
      target: "Under the price floor at 50% utilisation", basis: "programme", ref: "perf/economics/cost_per_mtok.py (P2)" },
    { name: "Completion window", formula: "time from submission to the last result", source: "Batch job timestamps",
      target: "Within 24 hours", basis: "industry", verified: false, ref: "Common batch API service level" },
  ] },
  { key: "embeddings", title: "Embeddings and rerank", pages: ["/gateway", "/data"], measures: [
    { name: "Requests per second", formula: "requests ÷ seconds at the measured load", source: "Gateway records",
      target: "Sized per deployment; no programme target yet", basis: "programme" },
    { name: "Latency p95", formula: "95th percentile end-to-end latency", source: "Gateway records; vllm:e2e_request_latency_seconds",
      target: "No programme target yet", basis: "programme" },
  ] },
  { key: "fine-tuning", title: "Fine-tuning", pages: ["/fine-tune", "/evaluate"], measures: [
    { name: "MFU", formula: "k·N·tokens/s ÷ (GPUs × peak dense BF16); k = 6 full, 4 LoRA/QLoRA, +2 DPO", source: "Trainer logs; GPU peak catalogue",
      target: "Insight below 35% full, 30% LoRA, 25% QLoRA", basis: "programme", ref: "api/app/finetuning/measures.py" },
    { name: "MFU (reference)", formula: "As above, pre-training at scale", source: "Published runs", target: "38–43% BF16 on H100 (Llama 3 405B)",
      basis: "industry", verified: true, ref: "Llama 3 Herd of Models, arXiv 2407.21783" },
    { name: "Tokens/s per GPU", formula: "trained tokens ÷ productive seconds ÷ GPUs", source: "Trainer logs", target: "Compared across runs", basis: "programme" },
    { name: "Goodput", formula: "productive seconds ÷ wall seconds since submission", source: "Trainer logs; job timestamps",
      target: "Insight when checkpoints exceed 5%, queueing 20% or start-up 10% of wall time", basis: "programme", ref: "api/app/finetuning/measures.py" },
    { name: "Cost per run", formula: "GPU-hours × rate card; per 1M training tokens", source: "BillingAdapter", target: "Within the launch estimate", basis: "programme" },
    { name: "Eval win rate", formula: "judge wins ÷ (wins + losses + ties) against the base", source: "Evaluation judge", target: "At or above the run's minimum", basis: "programme" },
  ] },
  { key: "fleet", title: "GPU fleet", pages: ["/utilisation", "/capacity", "/usage"], measures: [
    { name: "Allocation", formula: "GPU-hours held ÷ GPU-hours available", source: "Platform allocation records", target: "≥ 85%", basis: "programme", ref: "FLEET_TARGET_ALLOCATION_PCT" },
    { name: "Utilisation", formula: "SM-active GPU-hours ÷ GPU-hours held", source: "DCGM_FI_PROF_SM_ACTIVE", target: "≥ 70%", basis: "programme", ref: "FLEET_TARGET_UTILISATION_PCT" },
    { name: "Idle cost", formula: "(held − busy GPU-hours) × rate card", source: "DCGM and BillingAdapter", target: "Insight on allocations busy below 20%", basis: "programme", ref: "docs/FLEET.md" },
    { name: "Tokens and revenue per GPU-hour", formula: "tokens ÷ GPU-hours; token revenue ÷ GPU-hours", source: "Gateway records; BillingAdapter",
      target: "Above the GPU's rental price (serve tokens, else rent GPUs)", basis: "programme", ref: "section 14.6" },
  ] },
];

export const measuresFor = (href: string) => WORKLOADS.filter((w) => w.pages.includes(href));
