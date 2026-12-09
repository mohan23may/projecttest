// Shapes for the deployment wizard, the NVIDIA NIM catalogue and the AI gateway (docs/REDESIGN.md sections 3 to 5).
import { ApiError } from "./api";

export type NimGpu = { gpu_type: string; count: number; precision: string; engine: string };
export type NimItem = { id: string; publisher: string; name: string; task: string; image: string; tag?: string; description: string;
  params_b?: number | null; active_params_b?: number | null; engine?: string; profiles_source?: string;
  gpus: NimGpu[]; context_length: number | null; licence: string; tiers: string[] };
export type NimCatalogue = { items: NimItem[]; tasks?: { key: string; count: number }[] };

export type Tier = "serverless" | "dedicated" | "shared" | "bare_metal";
export type SourceKind = "nim" | "model_version" | "hf";
export type PlanRequest = { source: { kind: SourceKind; id: string }; tier: Tier;
  load: { requests_per_minute: number; prompt_tokens: number; output_tokens: number }; gpu_type?: string; precision?: string;
  speculative?: Speculative | null };
// Speculative decoding on a dedicated vLLM deployment (chart engine.speculative; vLLM --speculative-config).
export type SpeculativeMethod = "ngram" | "eagle3" | "mtp";
export type Speculative = { method: SpeculativeMethod; num_speculative_tokens?: number; draft_model?: string | null };
export const SPECULATIVE_METHODS: { key: SpeculativeMethod; label: string; draft: "none" | "required" | "optional" }[] = [
  { key: "ngram", label: "N-gram lookup (no draft model)", draft: "none" },
  { key: "eagle3", label: "EAGLE-3 draft head", draft: "required" },
  { key: "mtp", label: "Multi-token prediction (model's own layers)", draft: "optional" },
];
// One rendered object. role: gitops (the Argo CD Application and its chart values: what production applies), chart (preview
// of what the vllm-endpoint chart renders from those values), pool (the llm-d pool's own objects), apply (other tiers).
export type Manifest = { kind: string; name: string; yaml: string; role?: "gitops" | "chart" | "pool" | "apply" };
// The chart-based serving definition of a vLLM dedicated or shared deployment (docs/SERVING.md).
export type Serving = { chart: string; chart_version: string; chart_repository: string; vllm_version: string; image: string;
  release: string; namespace: string; pool: string | null; values: Record<string, unknown> };
export type Plan = { tier: string; engine: string; gpu_type: string | null; gpu_count: number; tensor_parallel: number; replicas: number;
  pipeline_parallel?: number; nodes_per_replica?: number; gpus_per_replica?: number;
  monthly_cost: string | number | null; currency: string; notes: string[]; manifests: Manifest[]; serving?: Serving | null;
  precision?: string; price_basis?: string; throughput_tokens_per_second?: number;
  speculative?: { method: SpeculativeMethod; num_speculative_tokens: number; draft_model: string | null } | null;
  source?: { kind: string; id: string; name: string; task?: string; engine?: string } };
export type Deployment = { id: string; name: string; tier: string; status: string; source: { kind: string; id: string; name?: string } & Record<string, unknown>;
  plan: Plan | null; endpoint_id: string | null; allocation_id: string | null; model?: string | null;
  manifests: Manifest[]; serving?: Serving | null; created_by: string; created_at: string | null };
export const costOf = (p: Pick<Plan, "monthly_cost"> | null | undefined) =>
  p?.monthly_cost === null || p?.monthly_cost === undefined || p.monthly_cost === "" ? null : Number(p.monthly_cost);

export type Guardrails = {
  input: { jailbreak: boolean; content_safety: boolean; topic_control: { enabled: boolean; allowed_topics: string[] }; pii_masking: boolean };
  output: { content_safety: boolean; pii_masking: boolean };
};
export type GuardrailTest = { allowed: boolean; fired: { rail: string; stage: string; detail: string }[]; masked_text: string | null };

export const TIERS: { key: Tier; title: string; icon: "sparkles" | "gpu" | "cluster" | "server"; description: string;
  runs_on: string; engine: string; isolation: string; billing: string }[] = [
  { key: "serverless", title: "Serverless", icon: "sparkles", description: "Call a shared pool run by the platform. Nothing to size or operate.",
    runs_on: "Shared platform pool", engine: "NIM or vLLM pool", isolation: "Shared, per-key limits", billing: "Per token" },
  { key: "dedicated", title: "Dedicated", icon: "gpu", description: "GPUs reserved for this project in the shared cluster, with LoRA and tensor parallelism.",
    runs_on: "Reserved GPUs, shared cluster", engine: "vLLM or a NIM container", isolation: "Single tenant per replica", billing: "Per GPU-hour" },
  { key: "shared", title: "Shared fleet (llm-d)", icon: "cluster", description: "Several models and teams on your own cluster, behind a KV-cache-aware gateway.",
    runs_on: "Your project's cluster", engine: "vLLM + llm-d gateway", isolation: "Multi-tenant in the org", billing: "Per GPU-hour of the pool" },
  { key: "bare_metal", title: "Self-managed on bare metal", icon: "server", description: "Whole servers from Compute. We render the manifests; you run them.",
    runs_on: "Your bare-metal servers", engine: "Your choice", isolation: "Whole servers", billing: "Per node-hour" },
];

export const notBuilt = (e: unknown) => e instanceof ApiError && [404, 405, 501].includes(e.status);
