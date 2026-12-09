// app/finetuning (methods, hyperparameters, sizing, reward, cost, trainer manifests, weights checks) and
// products/workloads/finetuning.py + finetune_routes.py: fine-tuning objectives and methods, estimates priced by the
// billing rate card, numeric metrics and checkpoints, resume, LLM-as-judge and weights import (docs/FINE-TUNING.md).
/* eslint-disable @typescript-eslint/no-explicit-any */
import * as A from "./adapters";
import { def, deny, dict, HttpError, int, iso, list, MAX_LIMIT, num, obj, opt, page, Req, Router, Row, round, str, uuid } from "./core";
import { FORMAT_KIND, KINDS } from "./documents";
import { sha256, utf8 } from "./hash";
import { publishedServerless } from "./infcatalogue";
import { loadAdapterFor } from "./inference";
import * as P from "./perm";
import { projectPrefix } from "./routes_core";
import * as Sv from "./services";
import { trainingTelemetry } from "./fleet";
import { GPU_SPECS } from "./gpus";
import * as M from "./measures";
import { byId, find, insert, mclock, where } from "./state";
import { stamp } from "./time";
import { ftOut, ftAdvance, NewEndpointIn, toYaml, wlVersionOut } from "./workloads";

// ------------------------------------------------------------------ methods.py

// finetuning.py run_key: a stable name for one run (project / output model / which run of that model), so the mock's
// variation, and with it the run's measures, is the same on every load.
export function runKey(job: Row): string {
  const project = byId("projects", job.project_id);
  const model = byId("models", job.model_id);
  const ids = where("training_jobs", (j) => j.organisation_id === job.organisation_id && j.model_id === job.model_id)
    .sort((a, b) => (a.created_at - b.created_at) || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0)).map((j) => j.id);
  const n = ids.includes(job.id) ? ids.indexOf(job.id) + 1 : ids.length + 1;
  return `${project ? project.name : job.project_id}/${model ? model.name : job.model_id}/${n}`;
}

export const OBJECTIVES: Record<string, Row> = {
  sft: { name: "Supervised fine-tuning", dataset_format: "chat", trainer: "llamafactory", stage: "sft",
    for: "Teach a format, tone or task from example conversations." },
  dpo: { name: "Preference tuning (DPO)", dataset_format: "preference", trainer: "llamafactory", stage: "dpo",
    for: "Prefer one answer over another, from pairs of chosen and rejected replies." },
  rft: { name: "Reinforcement fine-tuning (GRPO)", dataset_format: "prompts", trainer: "trl-grpo", stage: "grpo",
    for: "Improve on tasks with a checkable answer, scored by graders instead of written examples." },
  distillation: { name: "Distillation", dataset_format: "prompts", trainer: "llamafactory", stage: "sft",
    for: "A larger teacher model answers your prompts, then a smaller student learns from its answers." },
  pretrain: { name: "Continued pre-training", dataset_format: "text", trainer: "llamafactory", stage: "pt",
    for: "Absorb a domain's vocabulary and facts from raw text before any instruction tuning." },
  vision_sft: { name: "Vision-language fine-tuning", dataset_format: "multimodal", trainer: "llamafactory", stage: "sft",
    for: "Teach an image-and-text model from conversations that include images." },
};
export const METHODS: Record<string, Row> = {
  lora: { name: "LoRA", for: "Small adapter weights on a frozen base. Fast and cheap; hot-loads onto a running base deployment.", result_kind: "lora" },
  qlora: { name: "QLoRA", for: "LoRA on a 4-bit (NF4) base: the least GPU memory. The adapter is merged into the bf16 base.", result_kind: "full" },
  full: { name: "Full parameter", for: "Every weight changes (DeepSpeed ZeRO-3 across GPUs). Most capacity; its own deployment.", result_kind: "full" },
};
export type BaseSpec = { name: string; hf_id: string; architecture: string; params_b: number; hidden: number; layers: number; vocab: number;
  modality: string; moe: boolean; template: string; max_seq: number };
const spec = (name: string, hf_id: string, architecture: string, params_b: number, hidden: number, layers: number, vocab: number,
  o: Partial<BaseSpec> = {}): BaseSpec => ({ name, hf_id, architecture, params_b, hidden, layers, vocab, modality: "text", moe: false, template: "default",
  max_seq: 32768, ...o });
export const BASE_MODELS: Record<string, BaseSpec> = Object.fromEntries([
  spec("llama-3.1-8b-instruct", "meta-llama/Llama-3.1-8B-Instruct", "LlamaForCausalLM", 8.03, 4096, 32, 128256, { template: "llama3", max_seq: 131072 }),
  spec("llama-3.3-70b-instruct", "meta-llama/Llama-3.3-70B-Instruct", "LlamaForCausalLM", 70.6, 8192, 80, 128256, { template: "llama3", max_seq: 131072 }),
  spec("qwen2.5-0.5b-instruct", "Qwen/Qwen2.5-0.5B-Instruct", "Qwen2ForCausalLM", 0.49, 896, 24, 151936, { template: "qwen" }),
  spec("qwen2.5-1.5b-instruct", "Qwen/Qwen2.5-1.5B-Instruct", "Qwen2ForCausalLM", 1.54, 1536, 28, 151936, { template: "qwen" }),
  spec("qwen2.5-7b-instruct", "Qwen/Qwen2.5-7B-Instruct", "Qwen2ForCausalLM", 7.62, 3584, 28, 152064, { template: "qwen" }),
  spec("mistral-7b-instruct-v0.3", "mistralai/Mistral-7B-Instruct-v0.3", "MistralForCausalLM", 7.25, 4096, 32, 32768, { template: "mistral" }),
  spec("gpt-oss-20b", "openai/gpt-oss-20b", "GptOssForCausalLM", 20.9, 2880, 24, 201088, { moe: true, template: "gpt", max_seq: 131072 }),
  spec("qwen2.5-vl-7b-instruct", "Qwen/Qwen2.5-VL-7B-Instruct", "Qwen2_5_VLForConditionalGeneration", 8.29, 3584, 28, 152064,
    { modality: "vision", template: "qwen2_vl", max_seq: 32768 }),
].map((s) => [s.name, s]));
const TEXT_ARCHITECTURES = ["LlamaForCausalLM", "Qwen2ForCausalLM", "Qwen3ForCausalLM", "MistralForCausalLM", "GptOssForCausalLM"];
export const SUPPORTED_ARCHITECTURES = [...TEXT_ARCHITECTURES, "Qwen2_5_VLForConditionalGeneration"];
const TEMPLATES: Row = { LlamaForCausalLM: "llama3", Qwen2ForCausalLM: "qwen", Qwen3ForCausalLM: "qwen3", MistralForCausalLM: "mistral",
  GptOssForCausalLM: "gpt", Qwen2_5_VLForConditionalGeneration: "qwen2_vl" };
const RFT_FULL_MAX_B = 34, RFT_MAX_B = 72, DISTILL_STUDENT_MAX_B = 15;

// Python's `:g` format, for messages.
export function g(x: number): string {
  if (x === 0) return "0";
  const e = Math.floor(Math.log10(Math.abs(x)));
  if (e < -4 || e >= 6) {
    const [m, ex] = x.toExponential(5).split("e");
    const exp = Number(ex);
    return `${String(Number(m))}e${exp < 0 ? "-" : "+"}${String(Math.abs(exp)).padStart(2, "0")}`;
  }
  return String(Number(x.toPrecision(6)));
}

export const byHfId = (hf: string | null | undefined) => Object.values(BASE_MODELS).find((s) => s.hf_id === (hf ?? "").replace(/^hf:\/\//, ""));

export function support(s: BaseSpec, objective: string, method: string): string | null {
  if (!(objective in OBJECTIVES)) return `unknown objective ${objective}`;
  if (!(method in METHODS)) return `unknown method ${method}`;
  if (!SUPPORTED_ARCHITECTURES.includes(s.architecture)) return `architecture ${s.architecture} is not supported by the trainer`;
  const vision = s.modality === "vision";
  if (objective === "vision_sft" && !vision) return "vision-language fine-tuning needs an image-and-text base model";
  if (vision && !["vision_sft", "sft"].includes(objective)) return "image-and-text models support SFT and vision-language SFT only";
  if (s.moe && method !== "lora") return "mixture-of-experts models support LoRA only";
  if (s.moe && !["sft", "dpo"].includes(objective)) return "mixture-of-experts models support SFT and DPO only";
  if (objective === "rft") {
    if (method === "qlora") return "RFT rollouts need bf16 weights; use LoRA or full";
    if (s.params_b > RFT_MAX_B) return `RFT is offered up to ${RFT_MAX_B}B parameters`;
    if (method === "full" && s.params_b > RFT_FULL_MAX_B) return `full-parameter RFT is offered up to ${RFT_FULL_MAX_B}B parameters; use LoRA`;
  }
  if (objective === "distillation" && s.params_b > DISTILL_STUDENT_MAX_B) return `a distillation student has at most ${DISTILL_STUDENT_MAX_B}B parameters`;
  if (objective === "pretrain" && method === "qlora") return "continued pre-training uses LoRA or full";
  return null;
}
export const matrix = (s: BaseSpec) => Object.fromEntries(Object.keys(OBJECTIVES).map((o) => [o, Object.fromEntries(Object.keys(METHODS)
  .map((m) => [m, { supported: support(s, o, m) === null, reason: support(s, o, m) }]))]));
export const catalogue = () => ({
  objectives: Object.entries(OBJECTIVES).map(([k, v]) => ({ key: k, ...v,
    base_models: Object.values(BASE_MODELS).filter((s) => Object.keys(METHODS).some((m) => support(s, k, m) === null)).map((s) => s.name) })),
  methods: Object.entries(METHODS).map(([k, v]) => ({ key: k, ...v })),
  base_models: Object.values(BASE_MODELS).map((s) => ({ ...s, support: matrix(s) })),
});

// ------------------------------------------------------------------ hyperparams.py

const TARGET_MODULES = ["all", "q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"];
export const FIELDS: Record<string, Row> = {
  epochs: { type: "int", min: 1, max: 20, applies: "all", label: "Epochs" },
  learning_rate: { type: "float", min: 1e-7, max: 1e-2, applies: "all", label: "Learning rate" },
  batch_size: { type: "int", min: 1, max: 512, applies: "all", label: "Global batch size" },
  max_seq_length: { type: "int", min: 128, max: 131072, applies: "all", label: "Max sequence length" },
  warmup_ratio: { type: "float", min: 0.0, max: 0.5, applies: "all", label: "Warm-up ratio" },
  max_steps: { type: "int", min: 0, max: 1_000_000, applies: "all", label: "Max steps (0: all epochs)" },
  checkpoint_every_steps: { type: "int", min: 10, max: 100_000, applies: "all", label: "Checkpoint every N steps" },
  lora_rank: { type: "int", min: 1, max: 256, applies: ["lora", "qlora"], label: "LoRA rank" },
  lora_alpha: { type: "int", min: 1, max: 512, applies: ["lora", "qlora"], label: "LoRA alpha" },
  lora_dropout: { type: "float", min: 0.0, max: 0.5, applies: ["lora", "qlora"], label: "LoRA dropout" },
  target_modules: { type: "modules", applies: ["lora", "qlora"], label: "Target modules", choices: [...TARGET_MODULES] },
  beta: { type: "float", min: 0.01, max: 1.0, applies: ["dpo"], label: "DPO beta" },
  pref_loss: { type: "choice", choices: ["sigmoid", "orpo", "simpo"], applies: ["dpo"], label: "Preference loss" },
  num_generations: { type: "int", min: 2, max: 64, applies: ["rft"], label: "Generations per prompt" },
  kl_coef: { type: "float", min: 0.0, max: 1.0, applies: ["rft"], label: "KL coefficient (beta)" },
  max_completion_length: { type: "int", min: 16, max: 16384, applies: ["rft"], label: "Max completion tokens" },
  temperature: { type: "float", min: 0.1, max: 2.0, applies: ["rft"], label: "Rollout temperature" },
  teacher_max_tokens: { type: "int", min: 16, max: 16384, applies: ["distillation"], label: "Teacher max tokens" },
  teacher_temperature: { type: "float", min: 0.0, max: 2.0, applies: ["distillation"], label: "Teacher temperature" },
};
export const PRESETS = ["recommended", "quick"];
class HyperparamError extends Error { constructor(public errors: Row[]) { super(errors.map((e) => `${e.field}: ${e.reason}`).join("; ")); } }

const applies = (f: string, o: string, m: string) => { const a = FIELDS[f].applies; return a === "all" || a.includes(o) || a.includes(m); };
export const fieldsFor = (o: string, m: string) => Object.entries(FIELDS).filter(([k]) => applies(k, o, m))
  .map(([k, f]) => ({ key: k, ...Object.fromEntries(Object.entries(f).filter(([x]) => x !== "applies")) }));
const sizeOf = (s: BaseSpec) => (s.params_b <= 3 ? "small" : s.params_b <= 15 ? "medium" : "large");

export function defaults(objective: string, method: string, s: BaseSpec, preset = "recommended"): Row {
  const size = sizeOf(s), full = method === "full";
  let lr = ({ sft: 2e-4, distillation: 2e-4, pretrain: 1e-4, vision_sft: 1e-4, dpo: 5e-6, rft: 1e-5 } as Row)[objective];
  if (full) lr = ({ sft: 1e-5, distillation: 1e-5, pretrain: 2e-5, vision_sft: 1e-5, dpo: 5e-7, rft: 1e-6 } as Row)[objective];
  else if (["dpo", "rft"].includes(objective)) lr *= 10;
  if (size === "large") lr /= 2;
  const hp: Row = {
    epochs: ({ pretrain: 1, dpo: 2, rft: 1 } as Row)[objective] ?? 3,
    learning_rate: Number(lr.toPrecision(3)),
    batch_size: objective !== "rft" ? ({ small: 32, medium: 16, large: 16 } as Row)[size] : 16,
    max_seq_length: objective === "pretrain" ? 4096 : 2048,
    warmup_ratio: objective !== "rft" ? 0.1 : 0.03,
    max_steps: 0,
    checkpoint_every_steps: 100,
  };
  if (["lora", "qlora"].includes(method)) {
    const rank = ({ small: 16, medium: 16, large: 32 } as Row)[size];
    Object.assign(hp, { lora_rank: rank, lora_alpha: rank * 2, lora_dropout: 0.05, target_modules: ["all"] });
  }
  if (objective === "dpo") Object.assign(hp, { beta: 0.1, pref_loss: "sigmoid" });
  if (objective === "rft") Object.assign(hp, { num_generations: 8, kl_coef: 0.04, max_completion_length: 1024, temperature: 1.0 });
  if (objective === "distillation") Object.assign(hp, { teacher_max_tokens: 1024, teacher_temperature: 0.6 });
  if (preset === "quick") Object.assign(hp, { epochs: 1, max_steps: 50, checkpoint_every_steps: 25 });
  return hp;
}

function checkField(field: string, v: any): string | null {
  const f = FIELDS[field], t = f.type;
  if (t === "int") { if (typeof v !== "number" || !Number.isInteger(v)) return "must be a whole number"; }
  else if (t === "float") { if (typeof v !== "number") return "must be a number"; }
  else if (t === "choice") return f.choices.includes(v) ? null : `must be one of ${f.choices.join(", ")}`;
  else if (t === "modules") {
    if (!Array.isArray(v) || !v.length || !v.every((m) => typeof m === "string" && TARGET_MODULES.includes(m))) return `must be a non-empty list of ${TARGET_MODULES.join(", ")}`;
    if (v.includes("all") && v.length > 1) return "`all` cannot be combined with named modules";
    return null;
  }
  if ((t === "int" || t === "float") && !(f.min <= v && v <= f.max)) return `must be from ${g(f.min)} to ${g(f.max)}`;
  return null;
}

export function resolveHp(objective: string, method: string, s: BaseSpec, given: Row | null, preset = "recommended"): Row {
  const errors: Row[] = [];
  given = { ...(given ?? {}) };
  for (const [k, v] of Object.entries(given)) {
    if (!(k in FIELDS)) errors.push({ field: k, reason: "unknown hyperparameter" });
    else if (!applies(k, objective, method)) errors.push({ field: k, reason: `not used by ${OBJECTIVES[objective].name} with ${METHODS[method].name}` });
    else { const p = checkField(k, v); if (p !== null) errors.push({ field: k, reason: p }); }
  }
  const hp: Row = { ...defaults(objective, method, s, preset), ...Object.fromEntries(Object.entries(given).filter(([k]) => k in FIELDS)) };
  if (!errors.length) {
    if (hp.max_seq_length > s.max_seq) errors.push({ field: "max_seq_length", reason: `${s.name} supports at most ${s.max_seq} tokens` });
    if ("lora_alpha" in hp && hp.lora_alpha < Math.floor(hp.lora_rank / 4)) errors.push({ field: "lora_alpha", reason: "should be at least a quarter of lora_rank" });
    if (objective === "rft" && hp.batch_size % hp.num_generations) errors.push({ field: "batch_size", reason: "must be a multiple of num_generations (GRPO groups)" });
  }
  if (errors.length) throw new HyperparamError(errors);
  return hp;
}

// ------------------------------------------------------------------ sizing.py

export const GPU_MEMORY_GB: Row = { H100: 80, H200: 141, B200: 180 };
const GPU_BF16_TFLOPS: Row = Object.fromEntries(Object.keys(GPU_MEMORY_GB).map((g) => [g, GPU_SPECS[g].bf16_dense_tflops]));   // one catalogue
const USABLE = 0.85, MFU = 0.35, MAX_GPUS_PER_NODE = 8, MAX_NODES = 8, STARTUP_HOURS = 1 / 6;
class SizingError extends Error {}

function memoryGb(s: BaseSpec, objective: string, method: string, hp: Row): Row {
  const p = s.params_b;
  let weights = ({ full: 16.0, lora: 2.0, qlora: 0.55 } as Row)[method] * p;
  if (objective === "dpo" && method === "full") weights += 2.0 * p;
  let lora = 0;
  if (["lora", "qlora"].includes(method)) {
    const tm = hp.target_modules ?? ["all"];
    const modules = tm.length === 1 && tm[0] === "all" ? 7 : tm.length;
    lora = (2 * (hp.lora_rank ?? 16) * s.hidden * s.layers * modules / 1e9) * 16;
  }
  const rollout = objective === "rft" ? 2.0 * p + 0.2 * GPU_MEMORY_GB.H100 : 0;
  const micro = ["dpo", "rft"].includes(objective) ? 1 : 2;
  const seq = (hp.max_seq_length ?? 2048) * (objective === "dpo" ? 2 : 1);
  let act = (micro * seq * s.hidden * s.layers * 2 + micro * seq * s.vocab * 4) / 1e9;
  if (s.modality === "vision") act *= 1.15;
  return { weights_and_optimizer: round(weights + lora, 2), rollout_engine: round(rollout, 2), activations: round(act, 2),
    total: round(weights + lora + rollout + act, 2) };
}
const roundGpus = (n: number) => { for (const x of [1, 2, 4, 8]) if (n <= x) return x; return Math.ceil(n / MAX_GPUS_PER_NODE) * MAX_GPUS_PER_NODE; };

function sizingPlan(s: BaseSpec, objective: string, method: string, hp: Row, gpuType: string): Row {
  if (!(gpuType in GPU_MEMORY_GB)) throw new SizingError(`Unknown GPU type ${gpuType}; choose one of ${Object.keys(GPU_MEMORY_GB).join(", ")}`);
  const mem = memoryGb(s, objective, method, hp);
  const usable = GPU_MEMORY_GB[gpuType] * USABLE;
  const fixed = mem.activations + mem.rollout_engine;
  if (fixed >= usable) throw new SizingError(`Activations alone need ${fixed.toFixed(0)} GB per GPU; lower max_seq_length`);
  const need = Math.max(1, Math.ceil(mem.weights_and_optimizer / (usable - fixed)));
  const gpus = roundGpus(need);
  const nodes = gpus > MAX_GPUS_PER_NODE ? Math.max(1, Math.floor(gpus / MAX_GPUS_PER_NODE)) : 1;
  if (nodes > MAX_NODES) throw new SizingError(`${s.name} with ${method} needs ${gpus} ${gpuType} GPUs, more than ${MAX_NODES} nodes of ${MAX_GPUS_PER_NODE}`);
  return { gpu_type: gpuType, gpu_memory_gb: GPU_MEMORY_GB[gpuType], memory_gb: mem, min_gpus: gpus, num_nodes: nodes,
    gpus_per_node: Math.min(gpus, MAX_GPUS_PER_NODE), strategy: gpus > 1 ? "deepspeed_zero3" : "single_gpu",
    precision: method === "qlora" ? "nf4 base, bf16 compute" : "bf16" };
}
function layout(gpus: number): [number, number] {
  if (gpus <= MAX_GPUS_PER_NODE) return [1, gpus];
  if (gpus % MAX_GPUS_PER_NODE) throw new SizingError(`More than ${MAX_GPUS_PER_NODE} GPUs must be whole nodes of ${MAX_GPUS_PER_NODE}`);
  return [gpus / MAX_GPUS_PER_NODE, MAX_GPUS_PER_NODE];
}
function trainingTokens(objective: string, hp: Row, rows: number, avg: number): number {
  let per = avg;
  if (objective === "rft") per = hp.num_generations * (avg + hp.max_completion_length / 2);
  else if (objective === "distillation") per = avg + hp.teacher_max_tokens / 2;
  per = Math.min(per, hp.max_seq_length * (objective === "dpo" ? 2 : 1) * (hp.num_generations ?? 1));
  let total = rows * per * hp.epochs;
  if (hp.max_steps) total = Math.min(total, hp.max_steps * hp.batch_size * per);
  return Math.trunc(total);
}
function totalSteps(objective: string, hp: Row, rows: number): number {
  const per = objective === "rft" ? Math.floor(hp.batch_size / hp.num_generations) : hp.batch_size;
  const steps = Math.ceil(Math.max(rows, 1) / Math.max(per, 1)) * hp.epochs;
  return hp.max_steps ? Math.min(steps, hp.max_steps) : steps;
}
function tpsPerGpu(s: BaseSpec, objective: string, method: string, gpuType: string): number {
  let tps = GPU_BF16_TFLOPS[gpuType] * 1e12 * MFU / ((method === "full" ? 6 : 4) * s.params_b * 1e9);
  if (method === "qlora") tps *= 0.7;
  if (objective === "dpo") tps /= 1.5;
  if (objective === "rft") tps /= 3.0;
  return tps;
}
function gpuHours(s: BaseSpec, objective: string, method: string, gpuType: string, gpus: number, tokens: number): number {
  const tps = tpsPerGpu(s, objective, method, gpuType) * gpus * (gpus > 8 ? 0.9 : 1.0);
  return round((tokens / tps / 3600) * gpus + STARTUP_HOURS * gpus, 4);
}

// ------------------------------------------------------------------ reward.py

const GRADERS = ["exact_match", "regex", "json_schema", "numeric", "llm_judge", "container"];
const DIGEST = /^[a-z0-9][a-z0-9.\-/:_]*@sha256:[0-9a-f]{64}$/;
const SCHEMA_TYPES = ["object", "array", "string", "number", "integer", "boolean", "null"];
class RewardError extends Error {}

function validateReward(spec: any, judges: string[]): Row {
  if (!spec || typeof spec !== "object" || !Array.isArray(spec.graders) || !spec.graders.length) throw new RewardError("reward needs a non-empty `graders` list");
  if (spec.graders.length > 8) throw new RewardError("at most 8 graders");
  const out = spec.graders.map((gr: any, i: number) => {
    const at = `graders[${i}]`;
    if (!gr || typeof gr !== "object" || !GRADERS.includes(gr.type)) throw new RewardError(`${at}: type must be one of ${GRADERS.join(", ")}`);
    const w = gr.weight ?? 1.0;
    if (typeof w !== "number" || !(w > 0 && w <= 10)) throw new RewardError(`${at}: weight must be more than 0 and at most 10`);
    const t = gr.type;
    const n: Row = { type: t, weight: w, name: String(gr.name || t).slice(0, 40) };
    if (t === "exact_match") Object.assign(n, { case_sensitive: !!(gr.case_sensitive ?? false), strip: !!(gr.strip ?? true) });
    else if (t === "regex") {
      if (typeof gr.pattern !== "string" || !(gr.pattern.length > 0 && gr.pattern.length <= 500)) throw new RewardError(`${at}: pattern must be 1 to 500 characters`);
      try { new RegExp(gr.pattern); } catch (e) { throw new RewardError(`${at}: pattern does not compile: ${(e as Error).message}`); }
      n.pattern = gr.pattern;
    } else if (t === "json_schema") {
      const sc = gr.schema;
      if (!sc || typeof sc !== "object" || Array.isArray(sc) || JSON.stringify(sc).length > 20_000) throw new RewardError(`${at}: schema must be a JSON Schema object under 20 kB`);
      if ("type" in sc && !(typeof sc.type === "string" ? SCHEMA_TYPES.includes(sc.type) : Array.isArray(sc.type) && sc.type.every((x: any) => SCHEMA_TYPES.includes(x))))
        throw new RewardError(`${at}: not a valid JSON Schema: ${JSON.stringify(sc.type)} is not valid under any of the given schemas`);
      n.schema = sc;
    } else if (t === "numeric") {
      const tol = gr.tolerance ?? 0.0;
      if (typeof tol !== "number" || tol < 0) throw new RewardError(`${at}: tolerance must be a number of 0 or more`);
      Object.assign(n, { tolerance: tol, relative: !!(gr.relative ?? false) });
    } else if (t === "llm_judge") {
      if (!judges.includes(gr.model)) throw new RewardError(`${at}: model must be a serverless chat model (${[...judges].sort().join(", ")})`);
      if (typeof gr.rubric !== "string" || !(gr.rubric.length >= 10 && gr.rubric.length <= 4000)) throw new RewardError(`${at}: rubric must be 10 to 4000 characters`);
      Object.assign(n, { model: gr.model, rubric: gr.rubric });
    } else if (t === "container") {
      if (typeof gr.image !== "string" || !DIGEST.test(gr.image)) throw new RewardError(`${at}: image must be pinned by digest (registry/name@sha256:<64 hex>)`);
      const to = gr.timeout_seconds ?? 30;
      if (typeof to !== "number" || !Number.isInteger(to) || !(to >= 1 && to <= 600)) throw new RewardError(`${at}: timeout_seconds must be 1 to 600`);
      Object.assign(n, { image: gr.image, timeout_seconds: to });
    }
    return n;
  });
  return { graders: out, aggregate: "weighted_mean" };
}

// ------------------------------------------------------------------ cost.py (priced by the billing adapter's rate card)

const money = (x: number) => Math.round((x + Number.EPSILON) * 100) / 100;
function estimateCost(orgId: string, gpuType: string, hours: number, tokens: number, teacher: [number, number] | null): Row {
  const sku = `gpu.${gpuType}.training`;
  const price = A.priceFor(orgId, sku);
  const gpuAmount = (hours * 3600) / price.units_per_pricing_unit * price.unit_price;
  const lines: Row[] = [{ sku, quantity: round(hours, 2), pricing_unit: price.pricing_unit, unit_price: price.unit_price, amount: money(gpuAmount),
    contract: price.organisation_id !== null }];
  let total = gpuAmount;
  if (teacher) for (const [meter, qty] of [["input_tokens", teacher[0]], ["output_tokens", teacher[1]]] as [string, number][]) {
    const p = A.priceFor(orgId, `serverless.${meter}`);
    const amount = qty / p.units_per_pricing_unit * p.unit_price;
    total += amount;
    lines.push({ sku: p.sku, quantity: qty, pricing_unit: p.pricing_unit, unit_price: p.unit_price, amount: money(amount), contract: p.organisation_id !== null });
  }
  return { currency: price.currency, gpu_hours: round(hours, 2), training_tokens: tokens, lines, total: money(total),
    per_million_training_tokens: tokens ? Math.round(gpuAmount / (tokens / 1e6) * 10000) / 10000 : 0, source: "billing rate card" };
}
export function actualCost(orgId: string, gpuType: string, gpuSeconds: number): Row {
  const price = A.priceFor(orgId, `gpu.${gpuType}.training`);
  return { currency: price.currency, gpu_hours: round(gpuSeconds / 3600, 2), amount: money(gpuSeconds / price.units_per_pricing_unit * price.unit_price) };
}

// ------------------------------------------------------------------ trainer.py (Kubeflow Trainer v2 TrainJob manifests)

const TRAINING_RUNTIME = "torch-distributed", IMAGE_LLAMAFACTORY = "registry.aicloud.example/trainers/llamafactory:0.9.3",
  IMAGE_TRL = "registry.aicloud.example/trainers/trl-grpo:0.24", S3_SECRET = "training-s3", HF_SECRET = "hf-token", GATEWAY_SECRET = "aicloud-gateway-key";
const STAGE: Row = { sft: "sft", distillation: "sft", vision_sft: "sft", dpo: "dpo", pretrain: "pt" };
const jobName = (s: Row) => "ft-" + s.job_id.replace(/-/g, "").slice(0, 16);
const micro = (s: Row) => (["dpo", "rft", "vision_sft"].includes(s.objective) ? 1 : 2);
const modelPath = (s: Row) => (/^(s3:\/\/|mlflow|runs:|models:)/.test(s.base_model) ? "/workspace/base" : s.base_model);
const allMods = (hp: Row) => { const m = hp.target_modules ?? ["all"]; return m.length === 1 && m[0] === "all"; };

function llamafactoryConfig(s: Row): Row {
  const hp = s.hyperparams;
  const cfg: Row = { model_name_or_path: modelPath(s), trust_remote_code: false, stage: STAGE[s.objective], do_train: true,
    finetuning_type: s.method === "full" ? "full" : "lora" };
  if (s.method === "qlora") Object.assign(cfg, { quantization_bit: 4, quantization_method: "bnb", quantization_type: "nf4", double_quantization: true });
  if (["lora", "qlora"].includes(s.method))
    Object.assign(cfg, { lora_rank: hp.lora_rank, lora_alpha: hp.lora_alpha, lora_dropout: hp.lora_dropout, lora_target: allMods(hp) ? "all" : hp.target_modules.join(",") });
  if (s.objective === "dpo") Object.assign(cfg, { pref_beta: hp.beta, pref_loss: hp.pref_loss });
  if (s.objective === "vision_sft") Object.assign(cfg, { freeze_vision_tower: true, image_max_pixels: 1003520 });
  Object.assign(cfg, { dataset_dir: "/workspace/data", dataset: "train", template: s.template, cutoff_len: hp.max_seq_length, preprocessing_num_workers: 16,
    dataloader_num_workers: 4, output_dir: "/workspace/output", logging_steps: Math.max(1, Math.floor(hp.checkpoint_every_steps / 10)),
    save_steps: hp.checkpoint_every_steps, plot_loss: false, overwrite_output_dir: true, save_only_model: false, report_to: "none",
    per_device_train_batch_size: micro(s), gradient_accumulation_steps: Math.max(1, Math.floor(hp.batch_size / (micro(s) * Math.max(s.gpu_count, 1)))),
    learning_rate: hp.learning_rate, num_train_epochs: hp.epochs, lr_scheduler_type: "cosine", warmup_ratio: hp.warmup_ratio, bf16: true, ddp_timeout: 180000000 });
  if (hp.max_steps) cfg.max_steps = hp.max_steps;
  if (s.gpu_count > 1) cfg.deepspeed = "/opt/llamafactory/examples/deepspeed/ds_z3_config.json";
  if (s.validation_uri) cfg.eval_dataset = "validation";
  else if (s.validation_split) cfg.val_size = s.validation_split;
  if (s.validation_uri || s.validation_split) Object.assign(cfg, { per_device_eval_batch_size: 1, eval_strategy: "steps", eval_steps: hp.checkpoint_every_steps });
  cfg.resume_from_checkpoint = s.resume_from ? "/workspace/resume" : null;
  return cfg;
}
const sharegpt = (columns: Row, extra: Row = {}) => ({ formatting: "sharegpt", columns, ...extra,
  tags: { role_tag: "role", content_tag: "content", user_tag: "user", assistant_tag: "assistant", system_tag: "system" } });
function datasetInfo(s: Row): Row {
  const entry = s.objective === "pretrain" ? { columns: { prompt: "text" } }
    : s.objective === "dpo" ? sharegpt({ messages: "messages", chosen: "chosen", rejected: "rejected" }, { ranking: true })
      : s.objective === "vision_sft" ? sharegpt({ messages: "messages", images: "images" }) : sharegpt({ messages: "messages" });
  const out: Row = { train: { file_name: "train.jsonl", ...entry } };
  if (s.validation_uri) out.validation = { file_name: "validation.jsonl", ...entry };
  return out;
}
function trlGrpoConfig(s: Row): Row {
  const hp = s.hyperparams;
  const cfg: Row = { model_name_or_path: modelPath(s), trust_remote_code: false, torch_dtype: "bfloat16", dataset_name: "/workspace/data/train.jsonl",
    output_dir: "/workspace/output", learning_rate: hp.learning_rate, num_train_epochs: hp.epochs, lr_scheduler_type: "cosine", warmup_ratio: hp.warmup_ratio,
    per_device_train_batch_size: hp.num_generations, gradient_accumulation_steps: Math.max(1, Math.floor(hp.batch_size / (hp.num_generations * Math.max(s.gpu_count, 1)))),
    num_generations: hp.num_generations, beta: hp.kl_coef, max_completion_length: hp.max_completion_length, temperature: hp.temperature, use_vllm: true,
    vllm_mode: "colocate", bf16: true, gradient_checkpointing: true, logging_steps: 1, save_steps: hp.checkpoint_every_steps, save_only_model: false,
    report_to: "none", reward_weights: (s.reward?.graders ?? []).map((x: Row) => x.weight) };
  if (hp.max_steps) cfg.max_steps = hp.max_steps;
  if (s.method === "lora") Object.assign(cfg, { use_peft: true, lora_r: hp.lora_rank, lora_alpha: hp.lora_alpha, lora_dropout: hp.lora_dropout,
    lora_target_modules: allMods(hp) ? "all-linear" : hp.target_modules });
  if (s.gpu_count > 1) cfg.deepspeed = "/opt/trl/deepspeed/zero3.json";
  if (s.validation_uri) Object.assign(cfg, { eval_strategy: "steps", eval_steps: hp.checkpoint_every_steps });
  cfg.resume_from_checkpoint = s.resume_from ? "/workspace/resume" : null;
  return cfg;
}
function bundle(s: Row): Row {
  const framework = s.objective === "rft" ? "trl-grpo" : "llamafactory";
  const out: Row = { job_id: s.job_id, framework, objective: s.objective, method: s.method, base_model: s.base_model,
    dataset: { kind: s.dataset_kind, train_uri: s.dataset_uri, validation_uri: s.validation_uri, validation_split: s.validation_split },
    output_uri: s.output_uri, run_dir: s.run_dir, resume_from: s.resume_from, merge_adapter: s.method === "qlora",
    trainer: framework === "trl-grpo" ? trlGrpoConfig(s) : llamafactoryConfig(s) };
  if (framework === "llamafactory") out.dataset_info = datasetInfo(s);
  if (s.reward) {
    out.reward = s.reward;
    if (s.reward.graders.some((x: Row) => x.type === "container")) out.reward_service = `http://${jobName(s)}-grader.${s.namespace}.svc:8080/grade`;
  }
  if (s.objective === "distillation") out.teacher = { model: s.teacher_model, max_tokens: s.hyperparams.teacher_max_tokens,
    temperature: s.hyperparams.teacher_temperature, gateway_url: A.GATEWAY_URL, api: "/v1/batches" };
  return out;
}
const secretEnv = (name: string, secret: string, key: string, optional = false) =>
  ({ name, valueFrom: { secretKeyRef: optional ? { name: secret, key, optional: true } : { name: secret, key } } });
function trainjob(s: Row, configUri: string): Row {
  const gpn = s.num_nodes === 1 ? Math.min(s.gpu_count, MAX_GPUS_PER_NODE) : Math.floor(s.gpu_count / s.num_nodes);
  const env: Row[] = [{ name: "FORCE_TORCHRUN", value: "1" }, { name: "NCCL_DEBUG", value: "WARN" }, { name: "S3_ENDPOINT_URL", value: "" },
    secretEnv("AWS_ACCESS_KEY_ID", S3_SECRET, "AWS_ACCESS_KEY_ID"), secretEnv("AWS_SECRET_ACCESS_KEY", S3_SECRET, "AWS_SECRET_ACCESS_KEY"),
    secretEnv("HF_TOKEN", HF_SECRET, "HF_TOKEN", true)];
  if (s.objective === "distillation" || (s.reward?.graders ?? []).some((x: Row) => x.type === "llm_judge")) env.push(secretEnv("AICLOUD_API_KEY", GATEWAY_SECRET, "API_KEY"));
  const n = Math.max(gpn, 1);
  const res = { "nvidia.com/gpu": gpn, cpu: 12 * n, memory: `${120 * n}Gi` };
  return { apiVersion: "trainer.kubeflow.org/v1alpha1", kind: "TrainJob",
    metadata: { name: jobName(s), namespace: s.namespace, labels: { "app.kubernetes.io/managed-by": "console", "console/job-id": s.job_id,
      "kueue.x-k8s.io/queue-name": s.queue, "kueue.x-k8s.io/priority-class": "normal" } },
    spec: { suspend: true, runtimeRef: { apiGroup: "trainer.kubeflow.org", kind: "ClusterTrainingRuntime", name: TRAINING_RUNTIME },
      trainer: { image: s.objective === "rft" ? IMAGE_TRL : IMAGE_LLAMAFACTORY, command: ["aicloud-train"], args: ["--config-uri", configUri],
        numNodes: s.num_nodes, resourcesPerNode: { limits: { ...res }, requests: { ...res } }, env } } };
}
function graderManifests(s: Row): Row[] {
  const gs = (s.reward?.graders ?? []).filter((x: Row) => x.type === "container");
  if (!gs.length) return [];
  const name = `${jobName(s)}-grader`, ns = s.namespace, g0 = gs[0];
  const labels = { "app.kubernetes.io/managed-by": "console", "console/job-id": s.job_id, "console/role": "grader" };
  const sel = { "console/job-id": s.job_id, "console/role": "grader" };
  return [
    { apiVersion: "apps/v1", kind: "Deployment", metadata: { name, namespace: ns, labels }, spec: { replicas: 1, selector: { matchLabels: sel },
      template: { metadata: { labels }, spec: { automountServiceAccountToken: false, containers: [{ name: "grader", image: g0.image, ports: [{ containerPort: 8080 }],
        env: [{ name: "GRADER_TIMEOUT_SECONDS", value: String(g0.timeout_seconds) }], resources: { limits: { cpu: "2", memory: "4Gi" } },
        securityContext: { runAsNonRoot: true, allowPrivilegeEscalation: false, readOnlyRootFilesystem: true } }] } } } },
    { apiVersion: "v1", kind: "Service", metadata: { name, namespace: ns, labels }, spec: { selector: sel, ports: [{ port: 8080, targetPort: 8080 }] } },
    { apiVersion: "networking.k8s.io/v1", kind: "NetworkPolicy", metadata: { name, namespace: ns, labels }, spec: { podSelector: { matchLabels: sel },
      policyTypes: ["Ingress", "Egress"], egress: [], ingress: [{ from: [{ podSelector: { matchLabels: { "console/job-id": s.job_id } } }] }] } },
  ];
}
function render(s: Row): Row {
  const b = bundle(s);
  const m = [...graderManifests(s), trainjob(s, `${s.run_dir}/config.json`)];
  return { config: b, manifests: m, manifests_yaml: toYaml(m) };
}

// ------------------------------------------------------------------ weights.py (bring your own weights)

const PICKLE_EXTENSIONS = [".bin", ".pt", ".pth", ".pkl", ".pickle", ".ckpt", ".joblib", ".npy", ".npz", ".h5", ".msgpack"];
const SIDE_FILES = [".json", ".txt", ".model", ".md", ".jinja", ".tiktoken", ".py.txt"];
const SIDE_NAMES = ["LICENSE", "LICENSE.txt", "NOTICE", ".gitattributes", "README.md"];
const DTYPE_BYTES: Row = { F64: 8, F32: 4, F16: 2, BF16: 2, I64: 8, I32: 4, I16: 2, I8: 1, U8: 1, BOOL: 1, F8_E4M3: 1, F8_E5M2: 1, U16: 2, U32: 4, U64: 8,
  F4: 1, F6_E2M3: 1, F6_E3M2: 1, E8M0: 1 };
const looksLikePickle = (d: Uint8Array) => (d.length >= 2 && d[0] === 0x80 && d[1] >= 2 && d[1] <= 5) || (d[0] === 0x50 && d[1] === 0x4b && d[2] === 3 && d[3] === 4);

function safetensorsHeader(d: Uint8Array): [Row | null, string | null, number] {
  if (d.length < 8) return [null, "shorter than the 8-byte header length", 0];
  let n = 0;
  for (let i = 7; i >= 0; i--) n = n * 256 + d[i];
  if (n > 100 * 1024 * 1024 || 8 + n > d.length) return [null, "header length is past the end of the file", 0];
  let header: any;
  try { header = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(d.subarray(8, 8 + n))); } catch { return [null, "header is not JSON", 0]; }
  if (!header || typeof header !== "object" || Array.isArray(header)) return [null, "header is not a JSON object", 0];
  const body = d.length - 8 - n;
  let params = 0;
  for (const [name, t] of Object.entries<any>(header)) {
    if (name === "__metadata__") continue;
    if (!t || typeof t !== "object" || !(t.dtype in DTYPE_BYTES) || !Array.isArray(t.shape) || !Array.isArray(t.data_offsets) || t.data_offsets.length !== 2)
      return [null, `tensor ${name.slice(0, 60)} has no valid dtype, shape and data_offsets`, 0];
    const [a, b] = t.data_offsets;
    const count = t.shape.reduce((x: number, y: number) => x * y, 1);
    if (!(Number.isInteger(a) && Number.isInteger(b) && 0 <= a && a <= b && b <= body)) return [null, `tensor ${name.slice(0, 60)} is outside the file`, 0];
    if (!["F4", "F6_E2M3", "F6_E3M2"].includes(t.dtype) && b - a !== count * DTYPE_BYTES[t.dtype]) return [null, `tensor ${name.slice(0, 60)} size does not match its shape`, 0];
    params += count;
  }
  return [header, null, params];
}
function typeProblem(path: string): string | null {
  const name = path.split("/").pop()!, low = name.toLowerCase();
  if (PICKLE_EXTENSIONS.some((e) => low.endsWith(e))) return "pickle-based weights are refused; convert to safetensors";
  if (low.endsWith(".safetensors") || SIDE_FILES.some((e) => low.endsWith(e)) || SIDE_NAMES.includes(name)) return null;
  return "file type not allowed";
}
const fmtInt = (n: number) => n.toLocaleString("en-US");

export function inspectWeights(files: Row[], kind: string, licence: string | null, maxRank: number): Row {
  const checks: Row[] = [], outFiles: Row[] = [];
  const check = (name: string, passed: boolean, detail: string) => checks.push({ check: name, passed, detail });
  const isST = (p: string) => p.toLowerCase().endsWith(".safetensors");
  const typeProblems = files.map((f) => [f.path, typeProblem(f.path)]).filter(([, p]) => p).map(([path, p]) => `${path}: ${p}`);
  const contentPickles = files.filter((f) => f.data && isST(f.path) && looksLikePickle(f.data)).map((f) => f.path);
  const weights = files.filter((f) => isST(f.path));
  if (!weights.length && !typeProblems.length) typeProblems.push("no .safetensors file");
  const problems = [...typeProblems, ...contentPickles.map((p) => `${p}: pickle content under a .safetensors name`)];
  check("file_types", !problems.length, problems.length ? problems.slice(0, 5).join("; ") : `${weights.length} safetensors file(s), ${files.length - weights.length} side file(s)`);

  const missing = files.filter((f) => !f.data).map((f) => f.path);
  const mismatched: string[] = [], unpinned: string[] = [];
  for (const f of files) {
    const digest = f.data ? sha256(f.data) : null;
    outFiles.push({ path: f.path, size: f.data ? f.data.length : null, sha256: digest, pinned: !!f.pinned });
    if (digest === null) continue;
    for (const want of [f.pinned, f.hub_sha256]) if (want && want.toLowerCase() !== digest) { mismatched.push(f.path); break; }
    if (!f.pinned && !f.hub_sha256) unpinned.push(f.path);
  }
  const shaOk = !missing.length && !mismatched.length && !unpinned.some(isST);
  const detail = missing.length ? "missing: " + missing.slice(0, 5).join(", ") : mismatched.length ? "hash mismatch: " + mismatched.slice(0, 5).join(", ")
    : !shaOk ? "weights without a pinned hash: " + unpinned.filter(isST).slice(0, 5).join(", ")
      : `${files.length} file(s) hashed` + (unpinned.length ? `; ${unpinned.length} side file(s) recorded unpinned` : "");
  check("sha256", shaOk, detail);

  let params = 0;
  const headerProblems: string[] = [];
  for (const f of weights) {
    if (!f.data || contentPickles.includes(f.path)) continue;
    const [, problem, n] = safetensorsHeader(f.data);
    if (problem) headerProblems.push(`${f.path}: ${problem}`);
    params += n;
  }
  check("safetensors_header", !headerProblems.length && weights.length > 0,
    headerProblems.length ? headerProblems.slice(0, 3).join("; ") : `${fmtInt(params)} parameters in ${weights.length} file(s)`);

  const readJson = (name: string): Row | null => {
    const f = files.find((x) => x.path.split("/").pop() === name && x.data);
    try { return f ? JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(f.data)) : null; } catch { return null; }
  };
  let architecture: string | null = null, baseModel: string | null = null, specOut: Row | null = null;
  if (kind === "full") {
    const cfg = readJson("config.json");
    const archs = cfg?.architectures ?? [];
    architecture = archs.length && typeof archs[0] === "string" ? archs[0] : null;
    check("config", cfg !== null, cfg !== null ? "config.json read" : "config.json is missing or not JSON");
    const ok = architecture !== null && SUPPORTED_ARCHITECTURES.includes(architecture);
    check("architecture", ok, ok ? `${architecture} is supported` : `${architecture || "no architecture"} is not one of ${[...SUPPORTED_ARCHITECTURES].sort().join(", ")}`);
    if (cfg && ok) {
      const tc = cfg.text_config ?? {};
      specOut = { name: "", hf_id: "", architecture, params_b: round(params / 1e9, 3) || 0.001, hidden: Number(cfg.hidden_size || tc.hidden_size || 4096),
        layers: Number(cfg.num_hidden_layers || tc.num_hidden_layers || 32), vocab: Number(cfg.vocab_size || tc.vocab_size || 32000),
        modality: architecture!.includes("VL") || "vision_config" in cfg ? "vision" : "text", moe: "num_local_experts" in cfg || "num_experts" in cfg,
        template: TEMPLATES[architecture!] ?? "default", max_seq: Number(cfg.max_position_embeddings || 32768) };
    }
  } else {
    const cfg = readJson("adapter_config.json");
    check("config", cfg !== null, cfg !== null ? "adapter_config.json read" : "adapter_config.json is missing or not JSON");
    if (cfg !== null) {
      baseModel = cfg.base_model_name_or_path ?? null;
      const base = byHfId(baseModel);
      const peftOk = cfg.peft_type === "LORA", rank = cfg.r, rankOk = Number.isInteger(rank) && rank >= 1 && rank <= maxRank;
      const why = peftOk ? [] : ["peft_type must be LORA"];
      if (!base) why.push(`base model '${baseModel}' is not a catalogue base`);
      if (!rankOk) why.push(`rank ${rank} is more than the serving limit ${maxRank}`);
      architecture = base ? base.architecture : null;
      check("architecture", peftOk && !!base && rankOk, peftOk && base && rankOk ? `LoRA rank ${rank} on ${base.name}` : why.join("; "));
    } else check("architecture", false, "no adapter_config.json");
  }
  check("licence", !!(licence && licence.trim()), licence ? `licence ${licence}` : "a licence is required");
  return { passed: checks.every((c) => c.passed), checks, files: outFiles, architecture, params_b: round(params / 1e9, 3), base_model: baseModel, spec: specOut };
}

// A small valid safetensors file (zeros): the demo's imported adapter.
export function buildSafetensors(tensors: Record<string, [string, number[]]>): Uint8Array {
  const header: Row = {};
  let offset = 0;
  for (const [name, [dtype, shape]] of Object.entries(tensors)) {
    const size = shape.reduce((a, b) => a * b, 1) * DTYPE_BYTES[dtype];
    header[name] = { dtype, shape, data_offsets: [offset, offset + size] };
    offset += size;
  }
  let raw = JSON.stringify(header);
  raw += " ".repeat((8 - (raw.length % 8)) % 8);
  const h = utf8(raw);
  const out = new Uint8Array(8 + h.length + offset);
  let n = h.length;
  for (let i = 0; i < 8; i++) { out[i] = n % 256; n = Math.floor(n / 256); }
  out.set(h, 8);
  return out;
}

// ------------------------------------------------------------------ finetuning.py (service)

export const DEFAULT_JUDGE = "llama-3.3-70b-instruct";
const DEFAULT_AVG_TOKENS = 256, SVC = "models";

function fail(code: string, message: string, status = 422, errors: Row[] | null = null): never {
  const error: Row = { code, message };
  if (errors !== null) error.errors = errors;
  throw new HttpError(status, { error });
}
export const chatModels = () => Object.entries(publishedServerless()).filter(([, m]) => m.type === "chat").map(([n]) => n);

function specFor(project: Row, model: Row): BaseSpec | null {
  if (model.source === "catalogue" && model.name in BASE_MODELS) return BASE_MODELS[model.name];
  const imp = find("wl_weights_imports", (w) => w.organisation_id === project.organisation_id && w.model_id === model.id && w.status === "imported");
  if (imp && imp.spec) return { ...imp.spec, name: model.name, hf_id: imp.uri };
  return byHfId(model.base_model) ?? null;
}
function baseOf(project: Row, versionId: string): [Row, Row, BaseSpec] {
  const version = Sv.getVersion(project, versionId);
  if (!version) fail("not_found", "Base model version not found", 404);
  if (version.kind !== "full") fail("invalid_request", "Fine-tune from a full model, not from a LoRA adapter");
  const model = byId("models", version.model_id)!;
  const s = specFor(project, model);
  if (!s) fail("unsupported_base_model", `${model.name} has no architecture the trainer supports; import it with its config.json`);
  return [version, model, s];
}
function datasetOf(project: Row, id: string, kind: string, what: string): Row {
  const d = find("datasets", (x) => x.id === id && x.organisation_id === project.organisation_id && x.project_id === project.id);
  if (!d) fail("not_found", `${what} not found`, 404);
  if (d.status !== "ready") fail("dataset_not_ready", `${what} is ${d.status}`, 409);
  const have = FORMAT_KIND[d.format] ?? "chat";
  if (have !== kind) fail("wrong_dataset_kind", `${what} holds ${have} data; this method needs a ${kind} dataset`);
  return d;
}

export function plan(project: Row, body: Row, storedReward: Row | null = null): Row {
  const [version, model, s] = baseOf(project, body.base_model_version_id);
  const why = support(s, body.objective, body.method);
  if (why) fail("method_not_supported", `${OBJECTIVES[body.objective].name} with ${METHODS[body.method].name} on ${model.name}: ${why}`);
  let hp: Row;
  try { hp = resolveHp(body.objective, body.method, s, body.hyperparams, body.preset); } catch (e) {
    if (e instanceof HyperparamError) fail("invalid_hyperparameters", e.message, 422, e.errors);
    throw e;
  }
  const kind = OBJECTIVES[body.objective].dataset_format;
  const dataset = datasetOf(project, body.dataset_id, kind, "Dataset");
  let validation: Row | null = null;
  if (body.validation_dataset_id) {
    if (body.validation_split) fail("invalid_request", "Give validation_dataset_id or validation_split, not both");
    validation = datasetOf(project, body.validation_dataset_id, kind, "Validation dataset");
  }
  const chat = chatModels();
  let reward: Row | null = null;
  if (body.objective === "rft") {
    if (storedReward) reward = storedReward;
    else {
      try { reward = validateReward(body.reward, chat); } catch (e) { if (e instanceof RewardError) fail("invalid_reward", e.message); throw e; }
      const shape = dataset.validation?.shape ?? {};
      if (reward!.graders.some((x: Row) => ["exact_match", "numeric"].includes(x.type)) && shape.without_reference)
        fail("reference_missing", `${shape.without_reference} row(s) have no \`reference\`, which exact-match and numeric graders compare against`);
    }
  } else if (body.reward != null) fail("invalid_request", "reward is only for reinforcement fine-tuning (objective rft)");
  let teacher: string | null = null;
  if (body.objective === "distillation") {
    if (!chat.includes(body.teacher_model)) fail("invalid_teacher", `teacher_model must be a serverless chat model (${[...chat].sort().join(", ")})`);
    const t = BASE_MODELS[body.teacher_model];
    if (t && t.params_b <= s.params_b) fail("invalid_teacher", `the teacher (${g(t.params_b)}B) must be larger than the student (${g(s.params_b)}B)`);
    teacher = body.teacher_model;
  } else if (body.teacher_model) fail("invalid_request", "teacher_model is only for distillation");
  const hasValidation = !!(validation || body.validation_split);
  let judge: string | null = body.judge_model ?? null;
  if (judge !== null && !chat.includes(judge)) fail("invalid_judge", `judge_model must be a serverless chat model (${[...chat].sort().join(", ")})`);
  if (judge === null && hasValidation && body.objective !== "pretrain" && chat.includes(DEFAULT_JUDGE)) judge = DEFAULT_JUDGE;
  if (judge && !hasValidation) fail("invalid_request", "The judge compares answers on validation prompts: give a validation dataset or split");
  if (body.min_win_rate != null && !judge) fail("invalid_request", "min_win_rate needs a judge_model and validation prompts");
  let sz: Row, gpus: number, nodes: number, gpn: number;
  try {
    sz = sizingPlan(s, body.objective, body.method, hp, body.gpu_type);
    gpus = body.gpu_count || sz.min_gpus;
    if (gpus < sz.min_gpus) fail("insufficient_gpus", `${model.name} with ${METHODS[body.method].name} needs at least ${sz.min_gpus} ${body.gpu_type} GPUs (${sz.memory_gb.total.toFixed(0)} GB)`);
    [nodes, gpn] = layout(gpus);
  } catch (e) { if (e instanceof SizingError) fail("sizing_failed", e.message); throw e; }
  const rows = Math.trunc((dataset.rows ?? 0) * (1 - body.validation_split));
  const avg = Number(dataset.validation?.avg_row_tokens || DEFAULT_AVG_TOKENS);
  const tokens = trainingTokens(body.objective, hp, rows, avg);
  const steps = totalSteps(body.objective, hp, rows);
  const hours = gpuHours(s, body.objective, body.method, body.gpu_type, gpus, tokens);
  const teacherTokens: [number, number] | null = teacher ? [Math.trunc(rows * avg), Math.trunc(rows * hp.teacher_max_tokens / 2)] : null;
  const estimate = estimateCost(project.organisation_id, body.gpu_type, hours, tokens, teacherTokens);
  estimate.hours = round(hours / gpus, 2);
  // Wall seconds of optimizer work alone at the sizing MFU (the estimate less its start-up allowance).
  estimate.compute_seconds = round(Math.max(hours / gpus - STARTUP_HOURS, 0) * 3600, 1);
  return { version, model, spec: s, hyperparams: hp, dataset, validation, reward, teacher, judge,
    sizing: { ...sz, gpu_count: gpus, num_nodes: nodes, gpus_per_node: gpn }, rows, total_steps: steps, estimate };
}
export const planOut = (p: Row, body: Row) => ({ objective: body.objective, method: body.method, preset: body.preset,
  base_model: { name: p.model.name, params_b: p.spec.params_b, architecture: p.spec.architecture }, hyperparams: p.hyperparams, sizing: p.sizing,
  train_rows: p.rows, total_steps: p.total_steps, judge_model: p.judge, teacher_model: p.teacher, estimate: p.estimate });

function namespaceOf(project: Row): string {
  const pc = find("project_clusters", (x) => x.project_id === project.id);
  return pc?.namespace || `p-${project.id.replace(/-/g, "").slice(0, 12)}`;
}

export function launch(project: Row, u: Row, body: Row, resume: Row | null = null, storedReward: Row | null = null): Row {
  const p = plan(project, body, storedReward);
  const sz = p.sizing;
  const state: Row = {};
  const prepare = (job: Row) => {
    const runDir = job.output_uri.slice(0, job.output_uri.lastIndexOf("/"));
    let reward = p.reward;
    if (reward && !storedReward) {
      reward = { ...reward, graders: reward.graders.map((x: Row, i: number) => {
        if (x.type !== "llm_judge" || !("rubric" in x)) return x;
        const uri = `${runDir}/reward/rubric-${i}.txt`, data = utf8(x.rubric);
        A.storagePut(uri, data);
        const { rubric: _r, ...rest } = x;
        void _r;
        return { ...rest, rubric_uri: uri, rubric_sha256: sha256(data) };
      }) };
    }
    Object.assign(state, { run_dir: runDir, reward });
    return { objective: body.objective, dataset_kind: OBJECTIVES[body.objective].dataset_format, validation_uri: p.validation ? p.validation.uri : null,
      validation_split: body.validation_split, reward, teacher_model: p.teacher, num_nodes: sz.num_nodes, resume_from: resume ? resume.uri : null,
      resume_step: resume ? resume.step : 0, total_steps: Math.max(p.total_steps, resume ? resume.step + 1 : 0), namespace: namespaceOf(project),
      queue: "default", template: p.spec.template, run_dir: runDir, params_b: p.spec.params_b,
      training_tokens: Math.trunc(p.estimate.training_tokens || 0), training_seconds: Number(p.estimate.compute_seconds || 0), seed: runKey(job) };
  };
  let job: Row;
  try {
    job = Sv.trainSubmit(project, u, { dataset_id: p.dataset.id, base_model_version_id: p.version.id, output_model_name: body.output_model_name,
      method: body.method, gpu_type: body.gpu_type, gpu_count: sz.gpu_count }, p.hyperparams, prepare);
  } catch (e) { Sv.raise(e); throw e; }
  const ft = insert("wl_fine_tunes", { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, training_job_id: job.id, method: body.method,
    eval_suite: body.eval_suite, max_regression: body.max_regression, evaluation_id: null, endpoint_id: null, created_at: stamp(), created_by: u.email });
  insert("wl_fine_tune_specs", { id: uuid(), fine_tune_id: ft.id, organisation_id: project.organisation_id, project_id: project.id, objective: body.objective,
    method: body.method, preset: body.preset, hyperparams: p.hyperparams, validation_dataset_id: p.validation ? p.validation.id : null,
    validation_split: body.validation_split, reward: state.reward, teacher_model: p.teacher, judge_model: p.judge, min_win_rate: body.min_win_rate,
    sizing: sz, estimate: p.estimate, total_steps: p.total_steps, run_dir: state.run_dir, resumed_from_checkpoint_id: resume ? resume.id : null,
    metrics_synced: false });
  return ft;
}

export const specRow = (ft: Row) => find("wl_fine_tune_specs", (s) => s.fine_tune_id === ft.id && s.organisation_id === ft.organisation_id);

// ---- monitoring

export function sync(ft: Row, job: Row) {
  if (!job.external_id) return;
  const mine = where("wl_training_metrics", (m) => m.fine_tune_id === ft.id && m.organisation_id === ft.organisation_id);
  const have = mine.reduce((n, m) => Math.max(n, m.step), -1);
  for (const point of A.trainMetrics(job.external_id)) {
    if (point.step <= have) continue;
    const values = Object.fromEntries(Object.entries(point).filter(([k, v]) => k !== "step" && typeof v === "number"));
    insert("wl_training_metrics", { id: uuid(), organisation_id: ft.organisation_id, project_id: ft.project_id, fine_tune_id: ft.id, step: point.step, values });
  }
  const steps = new Set(where("wl_checkpoints", (c) => c.fine_tune_id === ft.id && c.organisation_id === ft.organisation_id).map((c) => c.step));
  for (const c of A.trainCheckpoints(job.external_id)) {
    if (steps.has(c.step)) continue;
    insert("wl_checkpoints", { id: uuid(), organisation_id: ft.organisation_id, project_id: ft.project_id, fine_tune_id: ft.id, step: c.step,
      eval_loss: c.eval_loss ?? null, uri: c.uri, size_bytes: c.size_bytes || 0, model_version_id: null, created_at: stamp() });
    steps.add(c.step);
  }
}
const metricRows = (ft: Row) => where("wl_training_metrics", (m) => m.fine_tune_id === ft.id && m.organisation_id === ft.organisation_id).sort((a, b) => a.step - b.step);
export function series(ft: Row): Row {
  const out: Row = {};
  for (const r of metricRows(ft)) for (const [k, v] of Object.entries(r.values)) (out[k] ??= []).push([r.step, v]);
  return out;
}
export function latest(ft: Row): Row | null { const rows = metricRows(ft); const r = rows[rows.length - 1]; return r ? { step: r.step, ...r.values } : null; }
export const checkpointsOf = (ft: Row) => where("wl_checkpoints", (c) => c.fine_tune_id === ft.id && c.organisation_id === ft.organisation_id).sort((a, b) => a.step - b.step);
export function heldOutLoss(ft: Row): number | null {
  const c = checkpointsOf(ft).filter((x) => x.eval_loss != null);
  return c.length ? c[c.length - 1].eval_loss : null;
}

// ---- LLM-as-judge (scores only)

export const latestJudge = (ft: Row) => where("wl_judge_runs", (j) => j.fine_tune_id === ft.id && j.organisation_id === ft.organisation_id)
  .sort((a, b) => b.created_at - a.created_at)[0];
export function startJudge(ft: Row, version: Row, judgeModel: string, actor: string): Row {
  const job = byId("training_jobs", ft.training_job_id)!;
  const s = specRow(ft);
  const baseV = byId("model_versions", job.base_model_version_id)!, baseM = byId("models", baseV.model_id)!, candM = byId("models", version.model_id)!;
  const prompts = s?.validation_dataset_id ? byId("datasets", s.validation_dataset_id)!.uri : byId("datasets", job.dataset_id)!.uri;
  const run = insert("wl_judge_runs", { id: uuid(), organisation_id: ft.organisation_id, project_id: ft.project_id, fine_tune_id: ft.id, model_version_id: version.id,
    judge_model: judgeModel, status: "queued", message: null, results: null, external_id: null, created_at: stamp(), finished_at: null, created_by: actor });
  run.external_id = A.judgeSubmit({ organisation_id: ft.organisation_id, project_id: ft.project_id, judge_id: run.id,
    candidate: { artifact_uri: version.artifact_uri, kind: version.kind, base_model: candM.base_model },
    baseline: { artifact_uri: baseV.artifact_uri, kind: baseV.kind, base_model: baseM.base_model }, prompts_uri: prompts, judge_model: judgeModel, max_prompts: 200 });
  P.auditAs(ft.organisation_id, actor, "fine_tune.judge", ft.id, { judge_run_id: run.id, judge_model: judgeModel });
  return run;
}
export function reconcileJudge(run: Row) {
  if (!["queued", "running"].includes(run.status)) return;
  const st = A.judgeStatus(run.external_id);
  run.status = st.state; run.message = st.message;
  if (st.state === "succeeded") {
    run.results = Object.fromEntries(Object.entries(st.results).filter(([k, v]) => ["number", "boolean"].includes(typeof v) || k === "judge_model"));
    run.finished_at = stamp();
  } else if (st.state === "failed") run.finished_at = stamp();
}
export const judgeOut = (run: Row | undefined) => (run ? { id: run.id, judge_model: run.judge_model, status: run.status, message: run.message,
  results: run.results, created_at: iso(run.created_at), finished_at: iso(run.finished_at) } : null);
const checkpointOut = (c: Row) => ({ id: c.id, fine_tune_id: c.fine_tune_id, step: c.step, eval_loss: c.eval_loss, uri: c.uri, size_bytes: c.size_bytes,
  model_version_id: c.model_version_id, created_at: iso(c.created_at) });
export const specOut = (s: Row | undefined) => (s ? { objective: s.objective, method: s.method, preset: s.preset, hyperparams: s.hyperparams,
  validation_dataset_id: s.validation_dataset_id, validation_split: s.validation_split, reward: s.reward, teacher_model: s.teacher_model,
  judge_model: s.judge_model, min_win_rate: s.min_win_rate, sizing: s.sizing, estimate: s.estimate, total_steps: s.total_steps,
  resumed_from_checkpoint_id: s.resumed_from_checkpoint_id } : null);

// ------------------------------------------------------------------ request bodies (products/workloads/schemas.py)

const NAMEPAT = "^[a-z0-9][a-z0-9._-]*$";
const ftFields = {
  base_model_version_id: str(), dataset_id: str(), output_model_name: str({ min: 2, max: 64, pattern: NAMEPAT }),
  objective: def(str({ pattern: "^(sft|dpo|rft|distillation|pretrain|vision_sft)$" }), "sft"),
  method: def(str({ pattern: "^(lora|qlora|full)$" }), "lora"), preset: def(str({ pattern: "^(recommended|quick)$" }), "recommended"),
  hyperparams: { s: dict(undefined, { max: 40 }), factory: () => ({}) }, gpu_type: def(str({ pattern: "^(H100|H200|B200)$" }), "H200"),
  gpu_count: opt(int({ ge: 1, le: 64 })), validation_dataset_id: opt(str()), validation_split: def(num({ ge: 0, le: 0.3 }), 0.0),
  reward: opt(dict()), teacher_model: opt(str({ max: 100 })), judge_model: opt(str({ max: 100 })), min_win_rate: opt(num({ ge: 0, le: 1 })),
  eval_suite: def(str({ pattern: "^(general|reasoning|truthfulness)$" }), "general"), max_regression: opt(num({ ge: 0, le: 0.5 })),
};
export const FineTuneIn = obj(ftFields, { forbid: true });
const EstimateIn = obj({ ...ftFields, output_model_name: def(str({ min: 2, max: 64, pattern: NAMEPAT }), "estimate") }, { forbid: true });
const ResumeIn = obj({ checkpoint_id: str(), gpu_count: opt(int({ ge: 1, le: 64 })) });
const JudgeIn = obj({ judge_model: str({ min: 2, max: 100 }) });
const CheckpointDeployIn = obj({ endpoint_id: opt(str()), adapter_name: opt(str({ min: 2, max: 40, pattern: "^[a-z0-9][a-z0-9-]*$" })), new_endpoint: opt(NewEndpointIn) });
const WeightsFileIn = obj({ path: str({ min: 1, max: 300, pattern: "^[A-Za-z0-9][A-Za-z0-9._/-]*$" }), sha256: opt(str({ pattern: "^[0-9a-f]{64}$" })) });
const WeightsUploadIn = obj({ name: str({ min: 2, max: 64, pattern: NAMEPAT }), files: list(str(), { min: 1, max: 200 }) });
const WeightsImportIn = obj({ name: str({ min: 2, max: 64, pattern: NAMEPAT }), source: str({ pattern: "^(s3|hf)$" }), uri: str({ min: 6, max: 500 }),
  revision: opt(str({ pattern: "^[0-9a-f]{40}$" })), kind: def(str({ pattern: "^(full|lora)$" }), "full"), licence_id: str({ min: 1, max: 100 }),
  files: { s: list(WeightsFileIn, { max: 200 }), factory: () => [] }, description: opt(str({ max: 300 })) }, { forbid: true });

// ---- training measures (products/workloads/finetuning.py measures, app/finetuning/measures.py)

export function measuresOf(ft: Row): Row {
  const job = byId("training_jobs", ft.training_job_id)!;
  const s = specRow(ft);
  const project = byId("projects", ft.project_id)!;
  const baseModel = byId("models", byId("model_versions", job.base_model_version_id)!.model_id)!;
  const base = specFor(project, baseModel);
  const resume = s && s.resumed_from_checkpoint_id ? byId("wl_checkpoints", s.resumed_from_checkpoint_id) : undefined;
  const points = metricRows(ft).map((m) => ({ step: m.step, ...m.values }));
  const now = mclock();
  let submitted: number | null = null, started: number | null = null, finished: number | null = null;
  if (job.external_id) {
    submitted = A.trainSubmittedAt(job.external_id);
    const st = A.trainStatus(job.external_id);
    started = st.started_at; finished = st.finished_at;
  }
  const running = job.status === "running";
  const tel = M.telemetryFor((a, b, at) => trainingTelemetry(job.id, job.gpu_type, job.gpu_count, a, b, at, runKey(job)), job.gpu_type, started,
    finished !== null ? finished : now, running);
  const hp = (s ? s.hyperparams : job.hyperparams) ?? {};
  const objective = s ? s.objective : "sft";
  return { fine_tune_id: ft.id, objective, method: ft.method, ...M.compute({ objective, method: ft.method, params_b: base ? base.params_b : 0.0,
    gpu_type: job.gpu_type, gpus: job.gpu_count, state: job.status, points, first_step: resume ? resume.step : 0, total_steps: s ? s.total_steps : 0,
    checkpoint_every: hp.checkpoint_every_steps ?? null, submitted, started, finished, now, telemetry: tel,
    cost_now: actualCost(ft.organisation_id, job.gpu_type, job.gpu_seconds), estimate: s ? s.estimate : null }) };
}

// ------------------------------------------------------------------ finetune_routes.py

const pid = (r: Req) => r.q("project_id");
function loadFt(project: Row, id: string): Row {
  const ft = find("wl_fine_tunes", (x) => x.id === id && x.organisation_id === project.organisation_id && x.project_id === project.id);
  if (!ft) deny("not_found", "Fine-tune not found", 404);
  return ft;
}
function loadCheckpoint(ft: Row, id: string): Row {
  const c = find("wl_checkpoints", (x) => x.id === id && x.fine_tune_id === ft.id && x.organisation_id === ft.organisation_id);
  if (!c) deny("not_found", "Checkpoint not found", 404);
  return c;
}
function registerCheckpoint(project: Row, u: Row, ft: Row, c: Row): Row {
  if (c.model_version_id) return byId("model_versions", c.model_version_id)!;
  const job = byId("training_jobs", ft.training_job_id)!;
  const model = byId("models", job.model_id)!;
  const version = Sv.registerVersion(model, u.email, { artifact_uri: c.uri, kind: METHODS[ft.method]?.result_kind ?? "lora", dataset_id: job.dataset_id });
  c.model_version_id = version.id;
  P.audit(u, "model_version.register", version.id, { model_id: model.id, version: version.version, stage: "candidate", fine_tune_id: ft.id, checkpoint_step: c.step });
  try { Sv.evalSubmit(project, u.email, version, byId("model_versions", job.base_model_version_id), ft.eval_suite, ft.max_regression ?? null); } catch (e) {
    if (!(e instanceof Sv.LifecycleError)) throw e;
    P.audit(u, "evaluation.not_started", version.id, { reason: e.code });
  }
  return version;
}
const weightsOut = (w: Row) => ({ id: w.id, project_id: w.project_id, name: w.name, source: w.source, uri: w.uri, revision: w.revision, kind: w.kind,
  licence_id: w.licence_id, status: w.status, checks: w.checks, files: w.files, architecture: w.architecture, params_b: w.params_b, base_model: w.base_model,
  model_id: w.model_id, model_version_id: w.model_version_id, created_at: iso(w.created_at), created_by: w.created_by });

export function importWeights(project: Row, u: Row, body: Row): Row {
  if (find("models", (m) => m.organisation_id === project.organisation_id && m.project_id === project.id && m.name === body.name))
    deny("already_exists", "A model with this name exists in the project", 409);
  const pins: Row = Object.fromEntries(body.files.map((f: Row) => [f.path, f.sha256]));
  let files: Row[];
  if (body.source === "s3") {
    const prefix = projectPrefix(project);
    if (!body.uri.startsWith(prefix) || body.uri.includes("..")) deny("uri_outside_project", `Import only from under ${prefix}`, 422);
    if (!body.files.length) deny("invalid_request", "List the files to import, each .safetensors file with its sha256", 422);
    const base = body.uri.endsWith("/") ? body.uri : body.uri + "/";
    files = body.files.filter((f: Row) => !f.path.includes("..")).map((f: Row) => ({ path: f.path, data: A.storageBytes(base + f.path), pinned: f.sha256, hub_sha256: null }));
  } else {
    if (!body.uri.startsWith("hf://") || body.uri.split("/").length - 1 !== 3) deny("invalid_request", "A Hugging Face source is hf://<owner>/<repo>", 422);
    if (!body.revision) deny("invalid_request", "Pin a Hugging Face import to a 40-character commit (revision)", 422);
    const repo = body.uri.slice(5);
    const listed = A.hubList(repo, body.revision);
    if (!listed) deny("source_unavailable", `${repo}@${body.revision.slice(0, 12)} not found on the Hub`, 502);
    files = listed.map((f) => ({ path: f.path, data: A.hubRead(repo, body.revision, f.path), pinned: pins[f.path] ?? null, hub_sha256: f.sha256 }));
  }
  const report = inspectWeights(files, body.kind, body.licence_id, A.VLLM_MAX_LORA_RANK);
  const w = insert("wl_weights_imports", { id: uuid(), organisation_id: project.organisation_id, project_id: project.id, name: body.name, source: body.source,
    uri: body.uri, revision: body.revision, kind: body.kind, licence_id: body.licence_id, status: report.passed ? "imported" : "refused", checks: report.checks,
    files: report.files, architecture: report.architecture, params_b: report.params_b, base_model: report.base_model, spec: report.spec, model_id: null,
    model_version_id: null, created_at: stamp(), created_by: u.email });
  if (report.passed) {
    const baseHf = body.kind === "lora" ? byHfId(report.base_model)!.hf_id : null;
    const model = Sv.createModel(project, u, { name: body.name, source: "uploaded", base_model: baseHf, description: body.description || `Imported from ${body.uri}` });
    const version = Sv.registerVersion(model, u.email, { artifact_uri: body.revision ? `${body.uri}@${body.revision}` : body.uri, kind: body.kind });
    insert("inf_model_provenance", { model_id: model.id, organisation_id: project.organisation_id, project_id: project.id, licence_id: body.licence_id,
      source_repo: body.uri, revision: body.revision, sha256: report.files.find((f: Row) => f.path.endsWith(".safetensors"))?.sha256 ?? null,
      model_card: { architecture: report.architecture, parameters_b: report.params_b, files: report.files.length }, recorded_by: u.email, recorded_at: stamp() });
    w.model_id = model.id; w.model_version_id = version.id;
  }
  P.audit(u, "weights.import", w.id, { after: { name: w.name, source: w.source, status: w.status, failed: w.checks.filter((c: Row) => !c.passed).map((c: Row) => c.check) } });
  return weightsOut(w);
}

export function register(R: Router) {
  const B = "/v1/workloads";
  R.get(`${B}/fine-tuning/methods`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    P.require(u, p0, "read", SVC);
    const chat = [...chatModels()].sort();
    return { ...catalogue(), dataset_kinds: [...KINDS], presets: [...PRESETS], judge_models: chat, teacher_models: chat, default_judge: DEFAULT_JUDGE,
      gpu_types: Object.keys(GPU_MEMORY_GB) };
  });
  R.get(`${B}/fine-tuning/hyperparameters`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const vid = r.q("base_model_version_id");
    const objective = r.q("objective", str({ pattern: "^(sft|dpo|rft|distillation|pretrain|vision_sft)$" }));
    const method = r.q("method", str({ pattern: "^(lora|qlora|full)$" })); r.check();
    const project = P.require(u, p0, "read", SVC);
    const [, model, s] = baseOf(project, vid);
    return { base_model: model.name, objective, method, supported: support(s, objective, method) === null, reason: support(s, objective, method),
      support: matrix(s), fields: fieldsFor(objective, method), presets: Object.fromEntries(PRESETS.map((p) => [p, defaults(objective, method, s, p)])) };
  });
  R.post(`${B}/fine-tunes/estimate`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(EstimateIn); r.check();
    const project = P.require(u, p0, "read", SVC);
    return planOut(plan(project, body), body);
  });
  R.get(`${B}/fine-tunes/{fine_tune_id}/metrics`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    const ft = loadFt(project, r.params.fine_tune_id);
    ftAdvance(ft);
    const s = specRow(ft), sr = series(ft);
    return { fine_tune_id: ft.id, objective: s ? s.objective : "sft", total_steps: s ? s.total_steps : 0, keys: Object.keys(sr).sort(), series: sr };
  });
  R.get(`${B}/fine-tunes/{fine_tune_id}/measures`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    const ft = loadFt(project, r.params.fine_tune_id);
    ftAdvance(ft);
    return measuresOf(ft);
  });
  R.get(`${B}/fine-tuning/compare`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const limit = r.q("limit", int({ ge: 1, le: 50 }), 20); r.check();
    const project = P.require(u, p0, "read", SVC);
    const rows = where("wl_fine_tunes", (f) => f.organisation_id === u.organisation_id && f.project_id === project.id)
      .sort((a, b) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : a.id < b.id ? -1 : 1)).slice(0, limit);
    const items = rows.map((ft) => {
      ftAdvance(ft);
      const m = measuresOf(ft), o: Row = ftOut(ft);
      const judge = (o.evaluation.judge ?? {}).results ?? {};
      return { id: ft.id, output_model_name: o.output_model_name, objective: o.objective, method: o.method, base_model: o.base_model, status: o.status,
        gpu_type: m.gpu.type, gpu_count: m.gpu.count, created_at: o.created_at, steps: m.throughput.steps, total_steps: m.throughput.total_steps,
        trained_tokens: m.throughput.trained_tokens, tokens_per_second_per_gpu: m.throughput.tokens_per_second_per_gpu, step_time_s: m.throughput.step_time_s,
        mfu: m.mfu.value, goodput: m.goodput.value, sm_active: m.telemetry.sm_active ?? null, memory_used: m.telemetry.memory_used ?? null,
        cost_so_far: m.cost.so_far, currency: m.cost.currency, cost_per_million_training_tokens: m.cost.per_million_training_tokens,
        held_out_loss: o.evaluation.held_out_loss, judge_win_rate: judge.win_rate ?? null, insights: m.insights.map((i: Row) => i.code) };
    });
    return { items, measures: ["tokens_per_second_per_gpu", "step_time_s", "mfu", "goodput", "cost_so_far", "cost_per_million_training_tokens",
      "held_out_loss", "judge_win_rate"] };
  });
  R.get(`${B}/fine-tunes/{fine_tune_id}/checkpoints`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    const ft = loadFt(project, r.params.fine_tune_id);
    ftAdvance(ft);
    return { items: checkpointsOf(ft).map(checkpointOut) };
  });
  R.post(`${B}/fine-tunes/{fine_tune_id}/checkpoints/{checkpoint_id}/register`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "create", SVC);
    const ft = loadFt(project, r.params.fine_tune_id);
    const c = loadCheckpoint(ft, r.params.checkpoint_id);
    const version = registerCheckpoint(project, u, ft, c);
    return { checkpoint: checkpointOut(c), model_version: wlVersionOut(version) };
  }, 201);
  R.post(`${B}/fine-tunes/{fine_tune_id}/checkpoints/{checkpoint_id}/deploy`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(CheckpointDeployIn); r.check();
    const project = P.require(u, p0, "create", SVC);
    P.require(u, p0, "create", "inference");
    const ft = loadFt(project, r.params.fine_tune_id);
    const c = loadCheckpoint(ft, r.params.checkpoint_id);
    const version = registerCheckpoint(project, u, ft, c);
    (r as any).commit?.();
    const ev = Sv.latestEvaluation(version);
    if (ev) Sv.evalReconcile(ev);
    const settings = Sv.settingsFor(project);
    if (version.stage === "candidate" && ev && ev.gate_passed) {
      Sv.approve(version, settings);
      P.audit(u, "model_version.stage", version.id, { before: "candidate", after: "approved", checkpoint_id: c.id });
    }
    if (version.stage === "candidate" && settings.require_eval_gate) {
      (r as any).commit?.();
      deny("not_promotable", "The checkpoint's evaluation has not passed its gate yet; deploy it once it has", 409);
    }
    if (version.kind === "lora") {
      if (!body.endpoint_id) deny("invalid_request", "A LoRA checkpoint loads onto a running deployment of its base: give endpoint_id", 422);
      const out = loadAdapterFor(u, p0, { endpoint_id: body.endpoint_id, model_version_id: version.id, name: body.adapter_name || `ft-${ft.id.slice(0, 6)}-s${c.step}` });
      return { mode: "lora_hot_load", adapter: out, model_version_id: version.id, checkpoint_id: c.id };
    }
    if ((body.endpoint_id == null) === (body.new_endpoint == null)) deny("invalid_request", "Give endpoint_id or new_endpoint", 422);
    let endpoint: Row | undefined;
    try {
      if (body.endpoint_id) {
        endpoint = find("endpoints", (e) => e.id === body.endpoint_id && e.organisation_id === project.organisation_id && e.project_id === project.id && e.status !== "deleted");
        if (!endpoint) deny("not_found", "Endpoint not found", 404);
      } else {
        const ne = body.new_endpoint;
        endpoint = Sv.createEndpoint(project, u, { name: ne.name, type: "dedicated", gpu_type: ne.gpu_type, gpus_per_replica: ne.gpus_per_replica,
          min_replicas: ne.min_replicas, max_replicas: ne.max_replicas, engine: "vllm", routing: null });
      }
      Sv.deploy(endpoint!, version, byId("models", version.model_id)!, settings, "replace", null, u.email);
    } catch (e) { Sv.raise(e); }
    P.audit(u, "fine_tune.checkpoint.deploy", c.id, { model_version_id: version.id, endpoint_id: endpoint!.id });
    return { mode: "dedicated", endpoint: { id: endpoint!.id, name: endpoint!.name, status: endpoint!.status, model: endpoint!.model_name },
      model_version_id: version.id, checkpoint_id: c.id };
  });
  R.post(`${B}/fine-tunes/{fine_tune_id}/cancel`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "create", SVC);
    const ft = loadFt(project, r.params.fine_tune_id);
    const job = byId("training_jobs", ft.training_job_id)!;
    try { Sv.trainCancel(job); } catch (e) { Sv.raise(e); }
    ftAdvance(ft);
    P.audit(u, "fine_tune.cancel", ft.id, { training_job_id: job.id });
    return ftOut(ft);
  });
  R.post(`${B}/fine-tunes/{fine_tune_id}/resume`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(ResumeIn); r.check();
    const project = P.require(u, p0, "create", SVC);
    const ft = loadFt(project, r.params.fine_tune_id);
    ftAdvance(ft);
    const job = byId("training_jobs", ft.training_job_id)!;
    if (!["failed", "cancelled"].includes(job.status)) deny("not_resumable", `The training job is ${job.status}; resume a failed or cancelled one`, 409);
    const c = loadCheckpoint(ft, body.checkpoint_id);
    const s = specRow(ft);
    if (!s) deny("not_resumable", "This fine-tune predates checkpoints", 409);
    const model = byId("models", job.model_id)!;
    const req = { base_model_version_id: job.base_model_version_id, dataset_id: job.dataset_id, output_model_name: model.name, objective: s.objective,
      method: s.method, preset: s.preset, hyperparams: s.hyperparams, gpu_type: job.gpu_type, gpu_count: body.gpu_count || job.gpu_count,
      validation_dataset_id: s.validation_dataset_id, validation_split: s.validation_split, reward: null, teacher_model: s.teacher_model,
      judge_model: s.judge_model, min_win_rate: s.min_win_rate, eval_suite: ft.eval_suite, max_regression: ft.max_regression };
    const neu = launch(project, u, req, c, s.reward);
    P.audit(u, "fine_tune.resume", neu.id, { from_fine_tune_id: ft.id, checkpoint_id: c.id, step: c.step });
    return ftOut(neu);
  }, 201);
  R.get(`${B}/fine-tunes/{fine_tune_id}/logs`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const tail = r.q("tail", int({ ge: 1, le: 5000 }), 500); r.check();
    const project = P.require(u, p0, "read", SVC);
    const ft = loadFt(project, r.params.fine_tune_id);
    const job = byId("training_jobs", ft.training_job_id)!;
    const lines = job.external_id ? A.trainLogs(job.external_id) : [];
    return { fine_tune_id: ft.id, status: job.status, lines: lines.slice(-tail) };
  });
  R.get(`${B}/fine-tunes/{fine_tune_id}/manifest`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    const ft = loadFt(project, r.params.fine_tune_id);
    const job = byId("training_jobs", ft.training_job_id)!;
    const out = render(A.training().jobs[job.external_id].spec);
    return { fine_tune_id: ft.id, framework: out.config.framework, config: out.config, manifests: out.manifests, manifests_yaml: out.manifests_yaml };
  });
  R.post(`${B}/fine-tunes/{fine_tune_id}/judge`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(JudgeIn); r.check();
    const project = P.require(u, p0, "create", SVC);
    const ft = loadFt(project, r.params.fine_tune_id);
    ftAdvance(ft);
    if (!chatModels().includes(body.judge_model)) deny("invalid_judge", "judge_model must be a serverless chat model", 422);
    const job = byId("training_jobs", ft.training_job_id)!;
    if (job.model_version_id == null) deny("not_trained", "The fine-tune has no trained version yet", 409);
    return judgeOut(startJudge(ft, byId("model_versions", job.model_version_id)!, body.judge_model, u.email));
  }, 201);
  R.post(`${B}/weights-imports/uploads`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(WeightsUploadIn); r.check();
    const project = P.require(u, p0, "create", SVC);
    const prefix = `${projectPrefix(project)}weights/${body.name}/`;
    const uploads = body.files.map((path: string) => {
      if (path.includes("..") || path.startsWith("/") || !path.trim()) deny("invalid_request", `Bad file path '${path}'`, 422);
      const t = A.uploadUrl(prefix + path);
      return { path, uri: t.uri, url: t.url, method: "PUT", expires_at: t.expires_at };
    });
    return { uri: prefix, uploads };
  }, 201);
  R.post(`${B}/weights-imports`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const body = r.body(WeightsImportIn); r.check();
    const project = P.require(u, p0, "create", SVC);
    return importWeights(project, u, body);
  }, 201);
  R.get(`${B}/weights-imports`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); const l = r.q("limit", int({ ge: 1, le: MAX_LIMIT }), 50); const cu = r.q("cursor", str(), null); r.check();
    const project = P.require(u, p0, "read", SVC);
    return page(where("wl_weights_imports", (w) => w.organisation_id === u.organisation_id && w.project_id === project.id)
      .sort((a, b) => b.created_at - a.created_at || (a.id < b.id ? -1 : 1)), l, cu, weightsOut);
  });
  R.get(`${B}/weights-imports/{import_id}`, (r) => {
    const u = P.currentUser(r); const p0 = pid(r); r.check();
    const project = P.require(u, p0, "read", SVC);
    const w = find("wl_weights_imports", (x) => x.id === r.params.import_id && x.organisation_id === project.organisation_id && x.project_id === project.id);
    if (!w) deny("not_found", "Weights import not found", 404);
    return weightsOut(w);
  });
}

// products/workloads reconcile: moves active fine-tunes forward (status, metrics and checkpoints, evaluation, judge).
export function reconcile() {
  for (const ft of where("wl_fine_tunes", () => true)) {
    const job = byId("training_jobs", ft.training_job_id), s = specRow(ft);
    if (job && s && (["queued", "running"].includes(job.status) || !s.metrics_synced)) ftAdvance(ft);
  }
}
