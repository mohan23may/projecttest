// Fine-tuning types and labels (docs/FINE-TUNING.md). Prices and costs always come from the API, which reads them from
// the billing adapter's rate card; the console only formats them.
import type { RegistryVersion } from "./platform";

export type Support = Record<string, Record<string, { supported: boolean; reason: string | null }>>;
export type Objective = { key: string; name: string; dataset_format: string; trainer: string; stage: string; for: string; base_models: string[] };
export type Method = { key: string; name: string; for: string; result_kind: string };
export type BaseModel = { name: string; hf_id: string; architecture: string; params_b: number; modality: string; moe: boolean; max_seq: number; support: Support };
export type Methods = { objectives: Objective[]; methods: Method[]; base_models: BaseModel[]; dataset_kinds: string[]; presets: string[];
  judge_models: string[]; teacher_models: string[]; default_judge: string; gpu_types: string[] };
export type HpField = { key: string; type: string; min?: number; max?: number; label: string; choices?: string[] };
export type Hyperparameters = { base_model: string; objective: string; method: string; supported: boolean; reason: string | null; support: Support;
  fields: HpField[]; presets: Record<string, Record<string, unknown>> };
export type CostLine = { sku: string; quantity: number; pricing_unit: string; unit_price: number; amount: number; contract: boolean };
export type Estimate = { currency: string; gpu_hours: number; hours: number; training_tokens: number; lines: CostLine[]; total: number;
  per_million_training_tokens: number; source: string };
export type Sizing = { gpu_type: string; gpu_memory_gb: number; memory_gb: { weights_and_optimizer: number; rollout_engine: number; activations: number; total: number };
  min_gpus: number; num_nodes: number; gpus_per_node: number; strategy: string; precision: string; gpu_count: number };
export type Plan = { objective: string; method: string; preset: string; base_model: { name: string; params_b: number; architecture: string };
  hyperparams: Record<string, unknown>; sizing: Sizing; train_rows: number; total_steps: number; judge_model: string | null; teacher_model: string | null;
  estimate: Estimate };
export type Grader = { type: string; weight: number; name?: string; [k: string]: unknown };
export type JudgeRun = { id: string; judge_model: string; status: string; message: string | null; created_at: string; finished_at: string | null;
  results: { n: number; wins: number; losses: number; ties: number; win_rate: number; judge_model: string; position_swapped: boolean } | null };
export type FtSpec = { objective: string; method: string; preset: string; hyperparams: Record<string, unknown>; validation_dataset_id: string | null;
  validation_split: number; reward: { graders: Grader[] } | null; teacher_model: string | null; judge_model: string | null; min_win_rate: number | null;
  sizing: Sizing; estimate: Estimate; total_steps: number; resumed_from_checkpoint_id: string | null };
export type FineTuneDetail = { id: string; project_id: string; objective: string; method: string; status: string; output_model_name: string | null;
  base_model: string; dataset_id: string; eval_suite: string; endpoint_id: string | null; created_at: string; created_by: string;
  training_job: { id: string; status: string; gpu_type: string; gpu_count: number; gpu_seconds: number; message: string | null; started_at: string | null; finished_at: string | null };
  progress: { step: number; total_steps: number; percent: number | null; latest: Record<string, number> | null };
  spec: FtSpec | null; cost: { currency: string; gpu_hours: number; amount: number };
  model_version: (RegistryVersion & { evaluation: { status: string; suite: string; gate_passed: boolean | null; results?: { tasks: Record<string, { candidate: number; baseline: number; delta: number; passed: boolean }> } | null } | null }) | null;
  evaluation: { held_out_loss: number | null; judge: JudgeRun | null; min_win_rate: number | null }; checkpoints: number };
export type Checkpoint = { id: string; fine_tune_id: string; step: number; eval_loss: number | null; uri: string; size_bytes: number; model_version_id: string | null; created_at: string };
export type Metrics = { fine_tune_id: string; objective: string; total_steps: number; keys: string[]; series: Record<string, [number, number][]> };
export type WeightsCheck = { check: string; passed: boolean; detail: string };
export type WeightsImport = { id: string; name: string; source: string; uri: string; revision: string | null; kind: string; licence_id: string; status: string;
  checks: WeightsCheck[]; files: { path: string; size: number | null; sha256: string | null; pinned: boolean }[]; architecture: string | null;
  params_b: number | null; base_model: string | null; model_id: string | null; model_version_id: string | null; created_at: string; created_by: string };

export const OBJECTIVE_SHORT: Record<string, string> = { sft: "SFT", dpo: "DPO", rft: "RFT (GRPO)", distillation: "Distillation", pretrain: "Pre-training",
  vision_sft: "Vision SFT" };
export const METHOD_SHORT: Record<string, string> = { lora: "LoRA", qlora: "QLoRA", full: "Full" };
export const KIND_LABEL: Record<string, string> = { chat: "chat conversations", preference: "preference pairs", prompts: "prompts", text: "raw text",
  multimodal: "image and text conversations" };
// The dataset format to create for each kind (POST /v1/datasets format).
export const KIND_FORMAT: Record<string, string> = { chat: "jsonl", preference: "preference", prompts: "prompts", text: "text", multimodal: "multimodal" };
export const FORMAT_KIND: Record<string, string> = { jsonl: "chat", documents: "chat", preference: "preference", prompts: "prompts", text: "text", multimodal: "multimodal" };

// What each objective is for, in the method cards. The API's `for` text is the first line; these add the data it needs.
export const OBJECTIVE_DATA: Record<string, string> = {
  sft: "Conversations with the answers you want",
  dpo: "A prompt with a chosen and a rejected reply",
  rft: "Prompts, optionally with a reference answer, plus graders",
  distillation: "Prompts; a larger teacher writes the answers",
  pretrain: "Raw domain text",
  vision_sft: "Conversations with images in project storage",
};

// Metric keys as chart titles; a chart has one unit and one axis.
export const METRIC_LABEL: Record<string, string> = { loss: "Training loss", eval_loss: "Held-out loss", learning_rate: "Learning rate",
  grad_norm: "Gradient norm", tokens_per_second: "Tokens per second", reward_mean: "Mean reward", reward_std: "Reward spread (std)",
  reward_margin: "DPO reward margin", reward_accuracy: "DPO preference accuracy", kl: "KL to the reference model", epoch: "Epoch",
  step_time_s: "Step time (s)" };

export const bytes = (n: number) => n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : n >= 1e6 ? `${(n / 1e6).toFixed(0)} MB` : n >= 1e3 ? `${Math.round(n / 1e3)} kB` : `${n} B`;
export const sci = (v: number) => (v !== 0 && Math.abs(v) < 0.001 ? v.toExponential(1) : Number.isInteger(v) ? String(v) : Number(v.toPrecision(4)).toString());
export const strategyLabel = (s: string) => ({ single_gpu: "one GPU", deepspeed_zero3: "DeepSpeed ZeRO-3" } as Record<string, string>)[s] ?? s.replaceAll("_", " ");

// Training measures (GET /v1/workloads/fine-tunes/{id}/measures, docs/MEASUREMENTS.md).
export type Insight = { code: string; severity: "warn" | "info"; title: string; detail: string;
  measure: { key: string; label: string; value: number; unit: string }; threshold: { op: string; value: number } };
export type TrainingMeasures = { state: string;
  gpu: { type: string; count: number; peak_bf16_dense_tflops: number | null; peak_source: string | null; peak_verified: boolean };
  throughput: { tokens_per_second: number | null; tokens_per_second_per_gpu: number | null; recent_tokens_per_second: number | null;
    step_time_s: number | null; trained_tokens: number; steps: number; total_steps: number };
  mfu: { value: number | null; achieved_tflops_per_gpu: number | null; flops_per_token: string; k: number; params_b: number; formula: string };
  goodput: { value: number | null; wall_s: number | null; running_s: number | null; productive_s: number | null; queued_s: number | null;
    startup_s: number | null; checkpoint_s: number | null; saves: number; restart_s: number | null; restarts: number; other_s: number | null };
  telemetry: { available: boolean; reason?: string; source?: string; sm_active?: number | null; gpu_util?: number | null; tensor_active?: number | null;
    memory_used?: number | null; memory_used_gb?: number | null; memory_total_gb?: number;
    gpus?: { index: number; host: string; sm_active_pct: number; mem_used_gb: number; mem_total_gb: number; power_w: number; temp_c: number }[] };
  eta: { seconds: number | null };
  cost: { currency: string | null; so_far: number; gpu_hours: number | null; per_million_training_tokens: number | null; estimate_total: number | null;
    estimate_per_million: number | null; source: string };
  insights: Insight[] };
export type CompareRow = { id: string; output_model_name: string | null; objective: string; method: string; base_model: string; status: string;
  gpu_type: string; gpu_count: number; created_at: string; steps: number; total_steps: number; trained_tokens: number;
  tokens_per_second_per_gpu: number | null; step_time_s: number | null; mfu: number | null; goodput: number | null; sm_active: number | null;
  memory_used: number | null; cost_so_far: number; currency: string | null; cost_per_million_training_tokens: number | null;
  held_out_loss: number | null; judge_win_rate: number | null; insights: string[] };
// Logged timing keys that feed the measures rather than a curve of their own.
export const TIMING_KEYS = ["startup_s", "checkpoint_save_s", "restart_s"];
export const duration = (s: number | null | undefined) => s === null || s === undefined ? "–"
  : s < 90 ? `${Math.round(s)} s` : s < 5400 ? `${Math.round(s / 60)} min` : s < 172800 ? `${(s / 3600).toFixed(1)} h` : `${(s / 86400).toFixed(1)} d`;
