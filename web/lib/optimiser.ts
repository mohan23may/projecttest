// Shapes of the inference optimiser routes (api/app/products/optimiser/routes.py, docs/INFERENCE-OPTIMISER.md). Every
// value carries its basis: what the engine does by default, a rule read in a pinned source, a paper, a benchmark, or a
// platform choice stated as such. Only the fields the console reads.
import type { Deployment } from "./deploy";

export type BasisKind = "engine-default" | "engine-source" | "paper" | "benchmark" | "platform-choice";
export type Basis = { kind: BasisKind; ref: string; note: string };
export type Valued<T> = { value: T; basis: Basis };
export type Scorer = { plugin: string; weight: number; basis: Basis };
export type Lane = { tier: string; objective_priority: number; sheddable: boolean; basis: Basis; scorers: Scorer[] | null; note: string };

export type Workload = {
  workload: string; title: string; description: string;
  load: { prompt_tokens: number; output_tokens: number; requests_per_minute: number; basis: Basis };
  slo: { ttft_p95_ms: number | null; itl_p95_ms: number | null; basis: Basis };
  engine: { value: string; basis: Basis; options: { engine: string; version: string; basis: Basis; limits: string }[] };
  precision_rule: { rule: string; basis: Basis };
  flags: Record<string, Valued<unknown>>;
  speculative: { method: string | null; num_speculative_tokens?: number; basis: Basis };
  gateway: Lane; default_model: Valued<string>;
};
export type Workloads = { items: Workload[]; basis_kinds: BasisKind[] };

export type Flag = { name: string; flag: string; value: unknown; rendered: boolean; basis: Basis };
export type Cost = { gpu_hour_rate: string | null; currency: string | null; monthly: string | null; cost_per_mtok: string | null;
  reason: string | null; sku?: string; utilisation?: number; basis?: string };
export type Sizing = { gpu: string; tp: number; replicas: number; gpu_count: number; weights_gb: number; kv_budget_gb: number;
  tokens_held: number | null; max_concurrent: number | null; kv_bytes_per_token: number | null; gpu_memory_utilization: number;
  activation_reserve_gb_per_gpu: number; avg_context: number; expected_concurrency: number; replicas_by_throughput: number;
  replicas_by_concurrency: number; throughput_tokens_per_second: number | null; throughput_basis: string; basis: Basis };
export type Recipe = { precision: string; recipe: string | null; reason?: string; scheme?: string; label?: string; tool?: string;
  calibration_data?: boolean; example?: { path: string; url: string; source: string }; notes?: string[] };
export type EvalPlan = { tool: string; tasks: { name: string; metric: string; tolerance: number; num_fewshot: number; model_type: string; command: string }[];
  max_divergence: number; divergence_applies_to: string[]; run: string; notes: string[] };
export type Alternative = { why: string; gpu: string; precision: string; tp: number; replicas: number; gpu_count: number;
  max_concurrent: number | null; kv_budget_gb: number; cost: Cost; gateway_tier?: string; quantization?: Recipe };
export type Candidate = { id: string; task: string; source: string; deployable_by_apply: boolean; attention: string | null;
  params_b: number | null; active_params_b: number | null; max_context: number | null; kv_bytes_per_token: number | null;
  fits: boolean; reason: string | null; precision?: string; tp?: number; replicas?: number; max_concurrent?: number | null };
export type Recommendation = {
  engine: { engine: string; version: string; commit: string; basis: Basis; options: Workload["engine"]["options"] };
  model: { id: string; source: string; basis: Basis };
  gpu: Valued<string>; precision: Valued<string>; flags: Flag[];
  speculative: { method: string | null; num_speculative_tokens?: number; basis: Basis };
  sizing: Sizing; cost: Cost; gateway: Lane;
  quantization: { precision: string; basis: Basis; recipe: Recipe | null; eval_plan: EvalPlan | null; onboarding?: string; serving_note?: string };
  trtllm_export: { status: string; engine: { engine: string; version: string; commit: string }; yaml: string; command: string; notes: string[] } | null;
};
export type RecommendOut = { project_id: string; workload: string;
  load: { requests_per_minute: number; prompt_tokens: number; output_tokens: number };
  slo: { ttft_p95_ms: number | null; itl_p95_ms: number | null; basis: Basis };
  candidates: Candidate[]; recommended: Recommendation;
  alternatives: { latency_optimised: Alternative | null; cost_optimised: Alternative | null };
  warnings: string[]; verified_against: { repo: string; tag: string; commit: string; url: string | null }[] };
export type ApplyOut = { deployment: Deployment; recommendation: Recommendation };

export const BASIS_LABEL: Record<BasisKind, string> = {
  "engine-default": "Engine default", "engine-source": "Engine source", paper: "Paper", benchmark: "Benchmark", "platform-choice": "Platform choice",
};
// A paper reference (arXiv id) as a link; anything else is shown as written.
export const arxivUrl = (ref: string) => (/^\d{4}\.\d{4,5}$/.test(ref) ? `https://arxiv.org/abs/${ref}` : null);
